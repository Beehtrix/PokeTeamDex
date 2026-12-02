"""Admin API (#357, design doc §4.3): edit preferences, export/import them as
YAML, start imports and read the unmatched list. Every route needs the
``X-Admin-Secret`` header to equal ``ADMIN_SECRET`` (with no secret set
they answer 403), or a signed-in admin UI session (#359).

    GET    /v1/admin/preferences                          the preferences (YAML structure, as JSON)
    GET    /v1/admin/preferences/export                   as YAML
    PUT    /v1/admin/preferences/export                   replace them all with a YAML body
    POST   /v1/admin/preferences/reset                    replace them with the image's preferences.yaml
    PUT    /v1/admin/preferences/rules/{target}/{scope}   a global candidate list (JSON list body)
    DELETE /v1/admin/preferences/rules/{target}/{scope}
    PUT    /v1/admin/pokemon/{key}/rules/{target}/{scope} one Pokémon's own list
    DELETE /v1/admin/pokemon/{key}/rules/{target}/{scope}
    PUT    /v1/admin/pokemon/{key}/pins/{field}?gen=      pin a file ({"source", "path", "note"})
    DELETE /v1/admin/pokemon/{key}/pins/{field}?gen=
    GET    /v1/admin/unmatched?source=&known=             files with no PokéAPI name
    POST   /v1/admin/import/{source}?force=               start an import (a source name or "all")
    GET    /v1/admin/import                               the running or last import

A preference change flushes the backend's cache: only the Pokémon's rows
for a per-Pokémon change, everything for a global one. Each response says
how the flush went (``cache_flush``); a failed flush doesn't undo the change.
"""

from __future__ import annotations

import hmac
import sqlite3
from collections.abc import Iterator

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from app.admin.backend import pokemon_ids
from app.config import Settings
from app.importers.run import resolve_names
from app.index.build import unmatched_rows
from app.index.db import connect, index_path
from app.lookup import prefs as prefs_mod
from app.lookup.prefs import FIELDS, SCOPES, TARGETS, PreferenceError, Preferences
from app.ui.session import UI_HEADER, current_admin


def require_admin(request: Request, x_admin_secret: str = Header(default="")) -> None:
    """``X-Admin-Secret`` (scripts), or a signed-in admin UI session (#359).
    A session only counts with the UI's own header, so another site can't
    use the cookie to change anything."""
    settings = request.app.state.settings
    if request.headers.get(UI_HEADER) == "1" and current_admin(request):
        return
    if not settings.admin_secret:
        raise HTTPException(403, "admin endpoints are disabled: set ADMIN_SECRET")
    if not hmac.compare_digest(x_admin_secret.encode(), settings.admin_secret.encode()):
        raise HTTPException(401, "invalid X-Admin-Secret")


router = APIRouter(prefix="/v1/admin", tags=["admin"], dependencies=[Depends(require_admin)])


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def index_conn(request: Request) -> Iterator[sqlite3.Connection]:
    path = index_path(_settings(request).data_dir)
    if not path.is_file():
        raise HTTPException(503, "no sprite index yet: import sources and build it (python -m app.index build)")
    conn = connect(path)
    try:
        prefs_mod.ensure_seeded(conn)
        yield conn
    finally:
        conn.close()


def _flush(request: Request, ids: list[int] | None) -> str:
    return request.app.state.flush_cache(ids)


def _check_target(target: str, scope: str) -> None:
    if target not in TARGETS:
        raise HTTPException(404, f"unknown target {target!r}: a slot or a SpriteUrlsFull field")
    if scope not in SCOPES:
        raise HTTPException(404, f"unknown scope {scope!r}: any, none or 1-9")


def _check_key(conn: sqlite3.Connection, key: str) -> None:
    if conn.execute("SELECT 1 FROM pokemon_key WHERE key = ?", (key,)).fetchone() is None:
        raise HTTPException(404, f"{key!r} is not a PokéAPI Pokémon or form name")


def _candidates(body: object, where: str):
    try:
        return prefs_mod.parse_candidates(body, where)
    except PreferenceError as exc:
        raise HTTPException(422, str(exc)) from None


def _save(conn: sqlite3.Connection, prefs: Preferences) -> None:
    prefs_mod.save(conn, prefs)


def _pokemon_flush(request: Request, conn: sqlite3.Connection, key: str) -> str:
    return _flush(request, pokemon_ids(conn, key))


# ── preferences ──────────────────────────────────────────────────────────────


@router.get("/preferences", summary="The stored preferences")
def get_preferences(conn: sqlite3.Connection = Depends(index_conn)) -> dict:
    return prefs_mod.to_doc(prefs_mod.load(conn))


@router.get("/preferences/export", response_class=PlainTextResponse, summary="The preferences as YAML")
def export_preferences(conn: sqlite3.Connection = Depends(index_conn)) -> PlainTextResponse:
    return PlainTextResponse(prefs_mod.to_yaml(prefs_mod.load(conn)), media_type="application/yaml")


@router.put("/preferences/export", summary="Replace every preference with a YAML document")
async def import_preferences(request: Request, conn: sqlite3.Connection = Depends(index_conn)) -> dict:
    text = (await request.body()).decode("utf-8", errors="replace")
    try:
        prefs = prefs_mod.from_yaml(text)
    except PreferenceError as exc:
        raise HTTPException(422, str(exc)) from None
    _save(conn, prefs)
    return {"ok": True, "cache_flush": _flush(request, None)}


@router.post("/preferences/reset", summary="Replace every preference with the image's preferences.yaml")
def reset_preferences(request: Request, conn: sqlite3.Connection = Depends(index_conn)) -> dict:
    _save(conn, prefs_mod.from_yaml(prefs_mod.DEFAULT_YAML.read_text(encoding="utf-8")))
    return {"ok": True, "cache_flush": _flush(request, None)}


@router.put("/preferences/rules/{target}/{scope}", summary="Set a global candidate list")
def put_rule(target: str, scope: str, request: Request, body: list = Body(...),
             conn: sqlite3.Connection = Depends(index_conn)) -> dict:
    _check_target(target, scope)
    prefs = prefs_mod.load(conn)
    prefs.rules.setdefault(target, {})[scope] = _candidates(body, f"{target}.{scope}")
    _save(conn, prefs)
    return {"ok": True, "cache_flush": _flush(request, None)}


@router.delete("/preferences/rules/{target}/{scope}", summary="Remove a global candidate list")
def delete_rule(target: str, scope: str, request: Request,
                conn: sqlite3.Connection = Depends(index_conn)) -> dict:
    _check_target(target, scope)
    prefs = prefs_mod.load(conn)
    if scope not in prefs.rules.get(target, {}):
        raise HTTPException(404, f"no global rule {target}.{scope}")
    del prefs.rules[target][scope]
    if not prefs.rules[target]:
        del prefs.rules[target]
    _save(conn, prefs)
    return {"ok": True, "cache_flush": _flush(request, None)}


@router.put("/pokemon/{key}/rules/{target}/{scope}", summary="Set one Pokémon's own candidate list")
def put_pokemon_rule(key: str, target: str, scope: str, request: Request, body: list = Body(...),
                     conn: sqlite3.Connection = Depends(index_conn)) -> dict:
    _check_key(conn, key)
    _check_target(target, scope)
    prefs = prefs_mod.load(conn)
    prefs.pokemon_rules.setdefault(key, {}).setdefault(target, {})[scope] = _candidates(
        body, f"{key}: {target}.{scope}")
    _save(conn, prefs)
    return {"ok": True, "cache_flush": _pokemon_flush(request, conn, key)}


@router.delete("/pokemon/{key}/rules/{target}/{scope}", summary="Remove one Pokémon's own candidate list")
def delete_pokemon_rule(key: str, target: str, scope: str, request: Request,
                        conn: sqlite3.Connection = Depends(index_conn)) -> dict:
    _check_target(target, scope)
    prefs = prefs_mod.load(conn)
    own = prefs.pokemon_rules.get(key, {})
    if scope not in own.get(target, {}):
        raise HTTPException(404, f"no rule {target}.{scope} for {key!r}")
    del own[target][scope]
    if not own[target]:
        del own[target]
    if not own:
        del prefs.pokemon_rules[key]
    _save(conn, prefs)
    return {"ok": True, "cache_flush": _pokemon_flush(request, conn, key)}


@router.put("/pokemon/{key}/pins/{field}", summary="Pin a file for one Pokémon's field")
def put_pin(key: str, field: str, request: Request, body: dict = Body(...),
            gen: int = Query(default=0, ge=0, le=9, description="0 or omitted: every gen"),
            conn: sqlite3.Connection = Depends(index_conn)) -> dict:
    _check_key(conn, key)
    if field not in FIELDS:
        raise HTTPException(404, f"{field!r} is not a SpriteUrlsFull field")
    try:
        pin = prefs_mod.parse_pin({**body, "field": field, "gen": gen}, f"{key}: {field}")
    except PreferenceError as exc:
        raise HTTPException(422, str(exc)) from None
    if conn.execute("SELECT 1 FROM asset WHERE source_id = ? AND path = ?",
                    (pin.source, pin.path)).fetchone() is None:
        raise HTTPException(422, f"{pin.source}/{pin.path} is not in the index")
    prefs = prefs_mod.load(conn)
    pins = [p for p in prefs.pins.get(key, []) if not (p.field == field and p.gen == gen)]
    prefs.pins[key] = pins + [pin]
    _save(conn, prefs)
    return {"ok": True, "cache_flush": _pokemon_flush(request, conn, key)}


@router.delete("/pokemon/{key}/pins/{field}", summary="Remove a pin")
def delete_pin(key: str, field: str, request: Request,
               gen: int = Query(default=0, ge=0, le=9),
               conn: sqlite3.Connection = Depends(index_conn)) -> dict:
    prefs = prefs_mod.load(conn)
    pins = prefs.pins.get(key, [])
    kept = [p for p in pins if not (p.field == field and p.gen == gen)]
    if len(kept) == len(pins):
        raise HTTPException(404, f"no pin for {key!r} {field}" + (f" at gen {gen}" if gen else ""))
    if kept:
        prefs.pins[key] = kept
    else:
        del prefs.pins[key]
    _save(conn, prefs)
    return {"ok": True, "cache_flush": _pokemon_flush(request, conn, key)}


# ── index ────────────────────────────────────────────────────────────────────


@router.get("/unmatched", summary="Files no PokéAPI name was found for")
def unmatched(source: str | None = None,
              known: bool = Query(default=False, description="true: the expected extras (eggs, CAP, …) instead"),
              conn: sqlite3.Connection = Depends(index_conn)) -> dict:
    rows = unmatched_rows(conn, source=source, known=known)
    return {"count": len(rows), "files": [
        {"source": r["source_id"], "path": r["path"], "reason": r["reason"], "guess": r["guess"]}
        for r in rows]}


# ── imports ──────────────────────────────────────────────────────────────────


@router.post("/import/{source}", status_code=202, summary="Start an import in the background")
def start_import(source: str, request: Request, force: bool = False) -> dict:
    settings = _settings(request)
    try:
        names = resolve_names(settings, None if source == "all" else [source])
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None
    try:
        job = request.app.state.import_jobs.start(names, force=force)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None
    return job.to_json()


@router.get("/import", summary="The running or last import")
def import_status(request: Request) -> dict:
    job = request.app.state.import_jobs.current
    if job is None:
        raise HTTPException(404, "no import has run since the service started")
    return job.to_json()
