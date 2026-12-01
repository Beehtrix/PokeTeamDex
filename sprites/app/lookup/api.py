"""Lookup API (#357, design doc §4.3). Read-only and public: it only returns
URLs of files that /files already serves.

    GET  /v1/pokemon/{key}/assets          every indexed file for a Pokémon/form
    GET  /v1/pokemon/{key}/resolved?gen=   the chosen file per SpriteUrlsFull field
    POST /v1/resolve                       the same for many keys at once

``key`` is a PokéAPI Pokémon or form name (``giratina-origin``,
``shellos-east``). The backend (#358) uses ``POST /v1/resolve`` for
``/varieties`` and ``/forms``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.config import Settings
from app.index.db import connect, index_path
from app.lookup import prefs as prefs_mod
from app.lookup.chooser import Chooser, IndexOutdated, sprite_urls

router = APIRouter(prefix="/v1", tags=["lookup"])

MAX_BATCH = 500


class SpriteUrls(BaseModel):
    """Same fields as the backend's SpriteUrlsFull."""

    official_artwork: str | None = None
    official_artwork_shiny: str | None = None
    official_artwork_female: str | None = None
    official_artwork_female_shiny: str | None = None
    home: str | None = None
    home_shiny: str | None = None
    home_female: str | None = None
    home_female_shiny: str | None = None
    game_front: str | None = None
    game_front_shiny: str | None = None
    game_front_female: str | None = None
    game_front_female_shiny: str | None = None
    icon: str | None = None
    icon_shiny: str | None = None
    icon_female: str | None = None
    icon_female_shiny: str | None = None


class Resolved(BaseModel):
    key: str
    gen: int | None
    sprite_urls: SpriteUrls
    # Field → the rule that chose it ("pin", "battle_front.5[0]", …); only
    # with ?explain=true.
    why: dict[str, str] | None = None


class ResolveRequest(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=MAX_BATCH)
    gen: int | None = Field(default=None, ge=1, le=9)


class ResolveResponse(BaseModel):
    gen: int | None
    # Key → its sprite URLs; null for a name that isn't a Pokémon or form.
    results: dict[str, SpriteUrls | None]


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def get_chooser(request: Request) -> Iterator[Chooser]:
    settings = _settings(request)
    path = index_path(settings.data_dir)
    if not path.is_file():
        raise HTTPException(503, "no sprite index yet: import sources and build it (python -m app.index build)")
    conn = connect(path)
    try:
        prefs_mod.ensure_seeded(conn)
        yield Chooser(conn, prefs_mod.load(conn))
    except sqlite3.Error as exc:
        raise HTTPException(503, f"sprite index unavailable: {exc}") from None
    finally:
        conn.close()


def _resolve(chooser: Chooser, settings: Settings, key: str, gen: int | None, explain: bool) -> Resolved:
    try:
        choices = chooser.choose(key, gen)
    except IndexOutdated as exc:
        raise HTTPException(503, str(exc)) from None
    return Resolved(key=key, gen=gen, sprite_urls=SpriteUrls(**sprite_urls(choices, settings)),
                    why={f: c.why for f, c in choices.items() if c} if explain else None)


def _known(chooser: Chooser, key: str) -> None:
    if not chooser.is_key(key):
        raise HTTPException(404, f"{key!r} is not a PokéAPI Pokémon or form name")


@router.get("/pokemon/{key}/assets", summary="Every indexed file for a Pokémon/form")
def assets(key: str, request: Request, chooser: Chooser = Depends(get_chooser)) -> dict:
    """Grouped by source, then kind. Includes bonus art and files that no
    rule would choose; used by the admin UI and for debugging."""
    _known(chooser, key)
    settings = _settings(request)
    grouped: dict[str, dict[str, list[dict]]] = {}
    for a in chooser.assets(key):
        grouped.setdefault(a.source, {}).setdefault(a.kind, []).append(a.to_json(settings))
    return {"key": key, "count": sum(len(v) for s in grouped.values() for v in s.values()),
            "sources": grouped}


@router.get("/pokemon/{key}/resolved", response_model=Resolved, response_model_exclude_none=False,
            summary="The chosen file per SpriteUrlsFull field")
def resolved(key: str, request: Request,
             gen: int | None = Query(default=None, ge=1, le=9, description="Omit for the Pokédex (no gen)."),
             explain: bool = Query(default=False, description="Also return the rule behind each choice."),
             chooser: Chooser = Depends(get_chooser)) -> Resolved:
    _known(chooser, key)
    return _resolve(chooser, _settings(request), key, gen, explain)


@router.post("/resolve", response_model=ResolveResponse, summary="Chosen files for many Pokémon/forms")
def resolve_many(body: ResolveRequest, request: Request,
                 chooser: Chooser = Depends(get_chooser)) -> ResolveResponse:
    settings = _settings(request)
    results: dict[str, SpriteUrls | None] = {}
    for key in dict.fromkeys(body.keys):
        results[key] = (_resolve(chooser, settings, key, body.gen, False).sprite_urls
                        if chooser.is_key(key) else None)
    return ResolveResponse(gen=body.gen, results=results)
