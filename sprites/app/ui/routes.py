"""Admin web UI (#359, design doc §4.5): server-rendered pages (Jinja2 +
HTMX) under /admin.

The pages only read. Every change (pins, preferences, imports) is a call
from the page's script to the admin API (/v1/admin), so the UI can't do
anything the API can't.

    GET  /admin                          → the Pokémon browser
    GET  /admin/login, POST /admin/login sign in with a PokeTeamDex account in ADMIN_EMAILS
    POST /admin/logout
    GET  /admin/pokemon?q=               search Pokémon and forms
    GET  /admin/pokemon/{key}?gen=&species=
                                         every file per SpriteUrlsFull field; click one to pin it
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.config import Settings
from app.index.db import connect, index_path
from app.lookup import prefs as prefs_mod
from app.lookup.chooser import Asset, Chooser, Choice, IndexOutdated
from app.lookup.prefs import FIELDS, SLOTS
from app.ui.session import SignInError, current_admin, sign_in

UI_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=UI_DIR / "templates")

router = APIRouter(prefix="/admin", include_in_schema=False)

SEARCH_LIMIT = 60
GENS = tuple(range(1, 10))
SLOT_LABELS = {"artwork": "Official artwork", "home": "HOME", "battle_front": "Battle sprite", "icon": "Icon"}
# Asset kinds shown under each slot: a candidate's `kind` can pick
# Dream World art for the artwork fields.
SLOT_KINDS = {"artwork": ("artwork", "dream_world"), "home": ("home",),
              "battle_front": ("battle_front",), "icon": ("icon",)}
# Small pixel art is scaled up without blurring.
PIXEL_SLOTS = {"battle_front", "icon"}


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _csp(settings: Settings) -> str:
    img = "'self' data:"
    if settings.public_base_url:
        origin = urlparse(settings.public_base_url)
        img += f" {origin.scheme}://{origin.netloc}"
    return (f"default-src 'self'; img-src {img}; script-src 'self'; style-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def render(request: Request, name: str, status: int = 200, **context) -> HTMLResponse:
    response = templates.TemplateResponse(request, name, {"admin": current_admin(request), **context},
                                          status_code=status)
    response.headers["Content-Security-Policy"] = _csp(_settings(request))
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _login_redirect(request: Request) -> Response:
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    if request.headers.get("HX-Request"):
        # An expired session in the middle of a page: send the whole page there.
        return Response(status_code=204, headers={"HX-Redirect": f"/admin/login?next={quote(target)}"})
    return RedirectResponse(f"/admin/login?next={quote(target)}", status_code=303)


def _safe_next(target: str | None) -> str:
    # Only paths in this UI, never another host.
    if target and target.startswith("/admin") and not target.startswith("//"):
        return target
    return "/admin/pokemon"


# ── sign-in ──────────────────────────────────────────────────────────────────


@router.get("")
def home(request: Request) -> Response:
    return RedirectResponse("/admin/pokemon", status_code=303)


@router.get("/login")
def login_page(request: Request, next: str | None = None) -> Response:
    if current_admin(request):
        return RedirectResponse(_safe_next(next), status_code=303)
    settings = _settings(request)
    disabled = None
    if not settings.admin_email_set:
        disabled = "Sign-in is disabled: set ADMIN_EMAILS."
    elif not settings.backend_url:
        disabled = "Sign-in is unavailable: BACKEND_URL is not set."
    return render(request, "login.html", next=_safe_next(next), error=disabled, disabled=bool(disabled))


@router.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...),
          next: str = Form(default="/admin/pokemon")) -> Response:
    try:
        account = sign_in(_settings(request), email.strip(), password,
                          transport=getattr(request.app.state, "auth_transport", None))
    except SignInError as exc:
        return render(request, "login.html", status=401, next=_safe_next(next), error=str(exc),
                      email=email, disabled=False)
    response = RedirectResponse(_safe_next(next), status_code=303)
    request.app.state.sessions.set_cookie(response, account)
    return response


@router.post("/logout")
def logout(request: Request) -> Response:
    response = RedirectResponse("/admin/login", status_code=303)
    request.app.state.sessions.clear_cookie(response)
    return response


# ── Pokémon browser ──────────────────────────────────────────────────────────


class _NoIndex(Exception):
    pass


def _open(settings: Settings):
    path = index_path(settings.data_dir)
    if not path.is_file():
        raise _NoIndex()
    conn = connect(path)
    prefs_mod.ensure_seeded(conn)
    return conn


def _no_index(request: Request) -> HTMLResponse:
    return render(request, "message.html", status=503, title="No sprite index yet",
                  message="Import the sources and build the index first: python -m app.index build")


def _search(conn, q: str) -> list[str]:
    q = q.strip().lower().replace(" ", "-")
    if not q:
        return []
    rows = conn.execute(
        "SELECT key FROM pokemon_key WHERE key LIKE ? ESCAPE '\\'"
        " ORDER BY (key = ?) DESC, (key LIKE ? ESCAPE '\\') DESC, species_id, is_pokemon DESC, key LIMIT ?",
        (f"%{_like(q)}%", q, f"{_like(q)}%", SEARCH_LIMIT)).fetchall()
    return [r[0] for r in rows]


def _like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _results(request: Request, conn, q: str) -> list[dict]:
    chooser = Chooser(conn, prefs_mod.load(conn))
    settings = _settings(request)
    out = []
    for key in _search(conn, q):
        try:
            icon = chooser.choose(key, None)["icon"]
        except IndexOutdated:
            icon = None
        out.append({"key": key, "icon": settings.file_url(icon.asset.file) if icon else None})
    return out


@router.get("/pokemon")
def pokemon_index(request: Request, q: str = "") -> Response:
    if not current_admin(request):
        return _login_redirect(request)
    try:
        conn = _open(_settings(request))
    except _NoIndex:
        return _no_index(request)
    try:
        results = _results(request, conn, q)
    finally:
        conn.close()
    name = "_results.html" if request.headers.get("HX-Request") else "pokemon_index.html"
    return render(request, name, q=q, results=results)


@dataclass
class Thumb:
    asset: Asset
    url: str
    label: str
    chosen: bool
    pinned: bool
    from_species: str | None = None


@dataclass
class Group:
    source: str
    thumbs: list[Thumb] = field(default_factory=list)

    @property
    def has_chosen(self) -> bool:
        return any(t.chosen for t in self.thumbs)


@dataclass
class Row:
    field: str
    variant: str
    choice: Choice | None
    url: str | None
    pin: prefs_mod.Pin | None
    groups: list[Group]

    @property
    def count(self) -> int:
        return sum(len(g.thumbs) for g in self.groups)


def _thumb_label(a: Asset) -> str:
    parts = [p for p in (a.game, a.style) if p]
    if a.gen and not a.game:
        parts.insert(0, f"gen {a.gen}")
    if a.kind == "dream_world":
        parts.insert(0, "dream world")
    if a.bonus:
        parts.append("bonus")
    return " · ".join(parts) or "default"


def _variant(name: str) -> str:
    _, shiny, female = FIELDS[name]
    return " ".join(w for w, on in (("female", female), ("shiny", shiny)) if on) or "regular"


def browser_rows(chooser: Chooser, settings: Settings, key: str, gen: int | None,
                 with_species: bool) -> dict[str, list[Row]]:
    """Per slot, one row per field: the chosen file, its pin, and every file
    that could fill it, grouped by source."""
    choices = chooser.choose(key, gen)
    pool = [(a, None) for a in chooser.assets(key)]
    if with_species:
        own = {a.id for a, _ in pool}
        pool += [(a, base) for base in chooser._species_default(key)
                 for a in chooser.assets(base) if a.id not in own]
    out: dict[str, list[Row]] = {}
    for name, (slot, shiny, female) in FIELDS.items():
        choice = choices[name]
        pin = chooser.prefs.pin(key, name, gen)
        groups: dict[str, Group] = {}
        for a, base in pool:
            if a.kind not in SLOT_KINDS[slot] or a.shiny != shiny or a.female != female:
                continue
            if slot == "battle_front" and gen and a.gen not in (gen, None):
                continue  # a gen's view shows that gen's battle sprites
            chosen = choice is not None and choice.asset.id == a.id
            groups.setdefault(a.source, Group(a.source)).thumbs.append(Thumb(
                asset=a, url=settings.file_url(a.file), label=_thumb_label(a), chosen=chosen,
                pinned=chosen and choice.why == "pin", from_species=base))
        for g in groups.values():
            g.thumbs.sort(key=lambda t: (not t.chosen, t.from_species is not None, t.asset.gen or 0,
                                         t.asset.game or "", t.asset.style, t.asset.path))
        out.setdefault(slot, []).append(Row(
            field=name, variant=_variant(name), choice=choice,
            url=settings.file_url(choice.asset.file) if choice else None, pin=pin,
            groups=sorted(groups.values(), key=lambda g: (not g.has_chosen, g.source))))
    return out


@router.get("/pokemon/{key}")
def pokemon_page(request: Request, key: str,
                 gen: int | None = Query(default=None, ge=1, le=9),
                 species: bool = False) -> Response:
    if not current_admin(request):
        return _login_redirect(request)
    settings = _settings(request)
    try:
        conn = _open(settings)
    except _NoIndex:
        return _no_index(request)
    try:
        chooser = Chooser(conn, prefs_mod.load(conn))
        if not chooser.is_key(key):
            return render(request, "message.html", status=404, title="Not found",
                          message=f"{key!r} is not a PokéAPI Pokémon or form name.")
        try:
            rows = browser_rows(chooser, settings, key, gen, species)
        except IndexOutdated as exc:
            return render(request, "message.html", status=503, title="Index outdated", message=str(exc))
        bases = chooser._species_default(key)
        pins = sorted(chooser.prefs.pins.get(key, []), key=lambda p: (list(FIELDS).index(p.field), p.gen))
    finally:
        conn.close()
    name = "_panel.html" if request.headers.get("HX-Request") else "pokemon.html"
    return render(request, name, key=key, gen=gen, gens=GENS, species=species, bases=bases, rows=rows,
                  pins=pins, slot_labels=SLOT_LABELS, slots=SLOTS, pixel_slots=PIXEL_SLOTS)
