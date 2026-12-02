"""Admin web UI tests (#359): sign-in through the backend, the session
cookie, the Pokémon browser pages, and pinning through the admin API with a
UI session."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.index.db import connect, index_path
from app.lookup import prefs as prefs_mod
from app.main import create_app
from app.ui import session as session_mod
from app.ui.session import COOKIE, Sessions, SignInError, sign_in
from tests.test_lookup import P, RULES_YAML, build_index

ADMIN = "Ash@Example.test"
PASSWORD = "pikachu"
UI = {"X-Admin-UI": "1"}


def backend(request: httpx.Request) -> httpx.Response:
    """The backend's /auth/login and /auth/me, with two accounts."""
    if request.url.path == "/auth/login":
        creds = json.loads(request.content)
        accounts = {"ash@example.test": PASSWORD, "gary@example.test": "eevee"}
        if accounts.get(creds["email"].lower()) != creds["password"]:
            return httpx.Response(401, json={"detail": "Invalid credentials"})
        return httpx.Response(200, json={"access_token": "jwt-" + creds["email"].lower()})
    if request.url.path == "/auth/me":
        token = request.headers["authorization"].removeprefix("Bearer jwt-")
        return httpx.Response(200, json={"id": 1, "email": token})
    return httpx.Response(404)


def add_dex(conn) -> None:
    """Species, Pokémon IDs, types and dex numbers for the list's filters.
    X/Y's sub-dexes are made up to test the merge: Xerneas is in both."""
    conn.executemany("INSERT INTO species VALUES (?, ?, ?)", [
        (487, "giratina", 4), (422, "shellos", 4), (592, "frillish", 5), (201, "unown", 2), (716, "xerneas", 6)])
    for key, pid in {"giratina-altered": 487, "giratina-origin": 10007, "shellos": 422, "shellos-west": 422,
                     "shellos-east": 422, "frillish": 592, "frillish-male": 592, "frillish-female": 592,
                     "unown": 201, "unown-a": 201, "unown-b": 201, "xerneas": 716, "xerneas-active": 716,
                     "xerneas-neutral": 716}.items():
        conn.execute("UPDATE pokemon_key SET pokemon_id = ? WHERE key = ?", (pid, key))
    conn.execute("UPDATE pokemon_key SET form_id = 10100 WHERE key = 'unown-b'")
    conn.executemany("INSERT INTO pokemon_type VALUES (?, ?, ?)", [
        (487, 1, "ghost"), (487, 2, "dragon"), (10007, 1, "ghost"), (10007, 2, "dragon"), (422, 1, "water"),
        (592, 1, "water"), (592, 2, "ghost"), (201, 1, "psychic"), (716, 1, "fairy")])
    conn.execute("INSERT INTO form_type VALUES (10100, 1, 'dark')")  # made up: a form's own type
    conn.executemany("INSERT INTO dex_number VALUES (?, ?, ?)", [
        ("original-sinnoh", 487, 210), ("original-sinnoh", 422, 84),
        ("kalos-central", 422, 1), ("kalos-central", 716, 2), ("kalos-coastal", 592, 1), ("kalos-coastal", 716, 5)])


@pytest.fixture
def settings(tmp_path) -> Settings:
    build_index(tmp_path)
    conn = connect(index_path(tmp_path))
    prefs_mod.save(conn, prefs_mod.from_yaml(RULES_YAML))
    add_dex(conn)
    conn.close()
    return Settings(data_dir=tmp_path, public_base_url="https://sprites.example.test",
                    backend_url="http://api:8000", admin_emails=f" {ADMIN}, misty@example.test ",
                    session_secret="test-session-key")


@pytest.fixture
def flushes() -> list:
    return []


def _client(settings, flushes) -> TestClient:
    app = create_app(settings)
    app.state.auth_transport = httpx.MockTransport(backend)
    app.state.flush_cache = lambda ids: flushes.append(ids) or "ok (test)"
    # https, so the Secure session cookie is sent back.
    return TestClient(app, base_url="https://testserver", follow_redirects=False)


@pytest.fixture
def client(settings, flushes) -> TestClient:
    return _client(settings, flushes)


@pytest.fixture
def signed_in(client) -> TestClient:
    r = client.post("/admin/login", data={"email": "ash@example.test", "password": PASSWORD})
    assert r.status_code == 303
    return client


# ── session cookie ───────────────────────────────────────────────────────────


def test_session_round_trip_and_rejections(settings):
    s = Sessions(settings)
    cookie = s.issue("ash@example.test", now=1000)
    assert s.email(cookie, now=1001) == "ash@example.test"
    assert s.email(cookie, now=1000 + session_mod.MAX_AGE + 1) is None  # expired
    body, sig = cookie.rsplit(".", 1)
    assert s.email(body + "." + "0" * len(sig), now=1001) is None  # forged
    assert s.email("junk", now=1001) is None and s.email(None) is None
    # Another key (a restart without SESSION_SECRET) signs everyone out.
    assert Sessions(settings.model_copy(update={"session_secret": "other"})).email(cookie, now=1001) is None
    # Removing the email from ADMIN_EMAILS signs it out.
    s2 = Sessions(settings.model_copy(update={"admin_emails": "misty@example.test"}))
    assert s2.email(cookie, now=1001) is None


def test_sign_in_checks_the_backend_and_the_allowlist(settings):
    t = httpx.MockTransport(backend)
    assert sign_in(settings, "ash@example.test", PASSWORD, transport=t) == "ash@example.test"
    with pytest.raises(SignInError, match="Wrong email or password"):
        sign_in(settings, "ash@example.test", "nope", transport=t)
    with pytest.raises(SignInError, match="isn't an admin"):
        sign_in(settings, "gary@example.test", "eevee", transport=t)
    with pytest.raises(SignInError, match="ADMIN_EMAILS"):
        sign_in(settings.model_copy(update={"admin_emails": ""}), "ash@example.test", PASSWORD, transport=t)

    def down(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(SignInError, match="Can't reach the API"):
        sign_in(settings, "ash@example.test", PASSWORD, transport=httpx.MockTransport(down))
    with pytest.raises(SignInError, match="HTTP 500"):
        sign_in(settings, "ash@example.test", PASSWORD, transport=httpx.MockTransport(lambda r: httpx.Response(500)))


# ── sign-in pages ────────────────────────────────────────────────────────────


def test_pages_need_a_session(client):
    r = client.get("/admin/pokemon/xerneas?gen=6")
    assert r.status_code == 303 and r.headers["location"] == "/admin/login?next=/admin/pokemon/xerneas%3Fgen%3D6"
    r = client.get("/admin/pokemon", headers={"HX-Request": "true"})
    assert r.status_code == 204 and r.headers["HX-Redirect"].startswith("/admin/login")
    assert client.get("/admin").headers["location"] == "/admin/pokemon"


def test_login_sets_a_cookie_and_follows_next(client):
    page = client.get("/admin/login?next=/admin/pokemon/unown")
    assert page.status_code == 200 and 'value="/admin/pokemon/unown"' in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    r = client.post("/admin/login", data={"email": "ASH@example.test", "password": PASSWORD,
                                          "next": "/admin/pokemon/unown"})
    assert r.status_code == 303 and r.headers["location"] == "/admin/pokemon/unown"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(COOKIE) and "HttpOnly" in cookie and "SameSite=strict" in cookie and "Secure" in cookie
    assert client.get("/admin/pokemon").status_code == 200
    out = client.post("/admin/logout")
    assert out.headers["location"] == "/admin/login"
    assert client.get("/admin/pokemon").status_code == 303


@pytest.mark.parametrize("target", ["//evil.example/x", "https://evil.example/", "/v1/admin/import"])
def test_login_never_redirects_elsewhere(client, target):
    r = client.post("/admin/login", data={"email": "ash@example.test", "password": PASSWORD, "next": target})
    assert r.headers["location"] == "/admin/pokemon"


def test_failed_logins_show_why(client):
    r = client.post("/admin/login", data={"email": "ash@example.test", "password": "wrong"})
    assert r.status_code == 401 and "Wrong email or password" in r.text and COOKIE not in r.headers.get("set-cookie", "")
    r = client.post("/admin/login", data={"email": "gary@example.test", "password": "eevee"})
    assert r.status_code == 401 and "an admin of the sprite service" in r.text


def test_login_page_says_when_sign_in_is_disabled(settings, flushes):
    c = _client(settings.model_copy(update={"admin_emails": ""}), flushes)
    page = c.get("/admin/login")
    assert "Sign-in is disabled: set ADMIN_EMAILS." in page.text and "disabled" in page.text


# ── Pokémon browser ──────────────────────────────────────────────────────────


def test_pokemon_page_shows_choices_and_candidates(signed_in):
    r = signed_in.get("/admin/pokemon/giratina-origin?gen=5")
    assert r.status_code == 200
    html = r.text
    # Gen 5's battle sprite: the animated Black/White one, chosen by its rule.
    assert "battle_front.5[0]" in html
    assert P + "versions/generation-v/black-white/animated/10007.gif" in html
    # A gen view only offers that gen's battle sprites (and gen-less ones).
    assert 'data-path="gen5/giratina-origin.png"' in html and 'data-path="dex/giratina-origin.png"' in html
    other = signed_in.get("/admin/pokemon/giratina-origin?gen=8").text
    assert 'data-path="gen5/giratina-origin.png"' not in other
    # Bonus art can be pinned, so it's listed, labelled.
    assert "Giratina-Origin-Bonus-Anime.png" in html and "bonus" in html


def test_species_files_on_request(signed_in):
    without = signed_in.get("/admin/pokemon/unown-b").text
    assert "other/home/201.png" not in without and "Also show unown’s files" in without
    with_species = signed_in.get("/admin/pokemon/unown-b?species=true").text
    assert 'data-path="' + P + 'other/home/201.png"' in with_species


def test_pokemon_page_fragment_and_unknown_key(signed_in):
    frag = signed_in.get("/admin/pokemon/xerneas", headers={"HX-Request": "true"})
    assert frag.text.lstrip().startswith("<section id=\"panel\"")
    assert "Pins" in frag.text and "716-active" in frag.text
    assert signed_in.get("/admin/pokemon/missingno").status_code == 404


def test_no_index_yet(tmp_path, flushes):
    s = Settings(data_dir=tmp_path, backend_url="http://api:8000", admin_emails=ADMIN, session_secret="k")
    c = _client(s, flushes)
    c.post("/admin/login", data={"email": "ash@example.test", "password": PASSWORD})
    r = c.get("/admin/pokemon")
    assert r.status_code == 503 and "No sprite index yet" in r.text


# ── pinning through the admin API ────────────────────────────────────────────


def test_a_ui_session_can_pin_through_the_admin_api(signed_in, flushes):
    path = "/v1/admin/pokemon/giratina-origin/pins/home"
    body = {"source": "showdown", "path": "dex/giratina-origin.png", "note": "test"}
    # No ADMIN_SECRET is set: the session alone is enough, with the UI header.
    r = signed_in.put(path, json={**body, "path": P + "other/home/10007.png", "source": "pokeapi"}, headers=UI)
    assert r.status_code == 200 and r.json()["cache_flush"] == "ok (test)"
    page = signed_in.get("/admin/pokemon/giratina-origin").text
    assert "pinned" in page and 'data-field="home" data-gen="0"' in page
    assert signed_in.delete(path, headers=UI).status_code == 200
    assert len(flushes) == 2


def test_a_session_without_the_ui_header_changes_nothing(signed_in):
    """A cross-site form or fetch carries the cookie but can't add the header."""
    r = signed_in.put("/v1/admin/pokemon/xerneas/pins/home",
                      json={"source": "pokeapi", "path": P + "other/home/716.png"})
    assert r.status_code == 403


def test_the_header_alone_is_not_a_session(client):
    r = client.put("/v1/admin/pokemon/xerneas/pins/home", headers=UI,
                   json={"source": "pokeapi", "path": P + "other/home/716.png"})
    assert r.status_code == 403


# ── the Pokémon list ─────────────────────────────────────────────────────────


def _keys(html: str) -> list[str]:
    import re
    return re.findall(r'<a href="/admin/pokemon/([a-z0-9-]+)">\s*<img', html)


def test_list_shows_every_species_in_dex_order(signed_in):
    r = signed_in.get("/admin/pokemon")
    assert r.status_code == 200
    assert _keys(r.text) == ["unown", "shellos", "giratina-altered", "frillish", "xerneas"]
    assert "#0201" in r.text and 't-ghost">ghost' in r.text
    with_forms = _keys(signed_in.get("/admin/pokemon?forms=true").text)
    assert with_forms[:3] == ["unown", "unown-a", "unown-b"] and "giratina-origin" in with_forms


def test_list_filters_and_sorts(signed_in):
    assert _keys(signed_in.get("/admin/pokemon?gen=4").text) == ["shellos", "giratina-altered"]
    assert _keys(signed_in.get("/admin/pokemon?type=ghost").text) == ["giratina-altered", "frillish"]
    assert _keys(signed_in.get("/admin/pokemon?sort=name").text) == [
        "frillish", "giratina-altered", "shellos", "unown", "xerneas"]
    # A form's own types beat its Pokémon's.
    assert _keys(signed_in.get("/admin/pokemon?type=dark&forms=true").text) == ["unown-b"]


def test_game_filter_uses_the_regional_dex(signed_in):
    sinnoh = signed_in.get("/admin/pokemon?gen=4&game=dp").text
    assert _keys(sinnoh) == ["shellos", "giratina-altered"] and ">084<" in sinnoh
    # X/Y: sub-dexes merged in order; a game's dex ignores the gen filter.
    assert _keys(signed_in.get("/admin/pokemon?gen=6&game=xy").text) == ["shellos", "xerneas", "frillish"]
    # A game needs its gen, as in the app.
    assert len(_keys(signed_in.get("/admin/pokemon?game=xy").text)) == 5


def test_search_lists_forms_and_matches_numbers(signed_in):
    r = signed_in.get("/admin/pokemon?q=giratina", headers={"HX-Request": "true"})
    assert r.status_code == 200 and "<html" not in r.text
    assert _keys(r.text) == ["giratina-altered", "giratina-origin"]
    assert _keys(signed_in.get("/admin/pokemon?q=shellos east").text) == ["shellos-east"]
    assert _keys(signed_in.get("/admin/pokemon?q=%23716").text)[0] == "xerneas"
    assert "Nothing matches" in signed_in.get("/admin/pokemon?q=zzz_%").text


def test_list_without_dex_data_says_how_to_get_it(signed_in, settings):
    conn = connect(index_path(settings.data_dir))
    conn.execute("DELETE FROM pokemon_type")
    conn.close()
    r = signed_in.get("/admin/pokemon")
    assert "python -m app.importers import pokeapi-data" in r.text and len(_keys(r.text)) == 5


def test_icon_redirects_lazily(signed_in, client):
    r = signed_in.get("/admin/pokemon/giratina-origin/icon")
    assert r.status_code == 302 and r.headers["location"].endswith("pokemon-gen8/regular/giratina-origin.png")
    assert signed_in.get("/admin/pokemon/unown-b/icon").headers["location"] == "/admin/static/no-icon.svg"
    signed_in.post("/admin/logout")
    assert client.get("/admin/pokemon/giratina-origin/icon").status_code == 401


# ── Pokémon page: forms bar and contents ─────────────────────────────────────


def test_forms_bar_links_every_form_of_the_species(signed_in):
    html = signed_in.get("/admin/pokemon/xerneas-active?gen=6").text
    forms = html[html.index('<nav class="forms"'):html.index("</nav>", html.index('<nav class="forms"'))]
    assert forms.index('/admin/pokemon/xerneas?gen=6"') < forms.index("/admin/pokemon/xerneas-active?gen=6")
    assert 'href="/admin/pokemon/xerneas-active?gen=6" aria-current="page"' in forms
    assert "xerneas-neutral" in forms


def test_contents_link_every_field(signed_in):
    html = signed_in.get("/admin/pokemon/giratina-origin").text
    toc = html[html.index('<nav class="toc"'):]
    for anchor in ("#forms", "#s-icon", "#f-icon_female_shiny", "#f-game_front"):
        assert f'href="{anchor}"' in toc
    assert 'id="f-icon_female_shiny"' in html and 'id="s-battle_front"' in html


# ── Pins page ────────────────────────────────────────────────────────────────


def test_pins_page_lists_every_pin(signed_in):
    r = signed_in.get("/admin/pins")
    assert r.status_code == 200
    assert '<a href="/admin/pokemon/xerneas">xerneas</a>' in r.text and "716-active" in r.text
    assert 'data-key="xerneas" data-field="home"' in r.text
    signed_in.put("/v1/admin/pokemon/shellos-east/pins/icon", headers=UI,
                  json={"source": "pokesprite", "path": "pokemon-gen8/regular/shellos-east.png", "note": "n"})
    frag = signed_in.get("/admin/pins", headers={"HX-Request": "true"}).text
    assert frag.lstrip().startswith('<section id="panel" data-reload="/admin/pins"')
    assert "shellos-east" in frag and 'href="/admin/pokemon/shellos-east#f-icon"' in frag


def _form_fields(html: str) -> dict[str, str]:
    """What a browser submits for the filter form: every field, "All" as ""."""
    import re
    form = html[html.index('<form class="filters"'):html.index("</form>", html.index('<form class="filters"'))]
    fields = {"q": re.search(r'name="q" value="([^"]*)"', form).group(1)}
    for name, body in re.findall(r'<select name="(\w+)"[^>]*>(.*?)</select>', form, re.S):
        chosen = re.search(r'<option value="([^"]*)" selected>', body)
        fields[name] = chosen.group(1) if chosen else ""
    if re.search(r'name="forms" value="true"[^>]*checked', form):
        fields["forms"] = "true"
    return fields


def test_filter_form_round_trips_like_a_browser(signed_in):
    """Gen 1 → Gen 2 → All, then a search with every filter on All: each
    step submits the whole form, so "All" arrives as an empty value."""
    page = signed_in.get("/admin/pokemon").text
    for gen, expected in (("4", 2), ("6", 1), ("", 5)):
        fields = {**_form_fields(page), "gen": gen}
        r = signed_in.get("/admin/pokemon", params=fields)
        assert r.status_code == 200, (fields, r.text[:200])
        assert len(_keys(r.text)) == expected
        page = r.text
    assert _form_fields(page) == {"q": "", "gen": "", "type": "", "sort": "dex"}
    # The search box's htmx request includes the whole form too.
    r = signed_in.get("/admin/pokemon", params={**_form_fields(page), "q": "xern"}, headers={"HX-Request": "true"})
    assert r.status_code == 200 and _keys(r.text) == ["xerneas", "xerneas-active", "xerneas-neutral"]
    # A hand-typed bad value is ignored, not an error page.
    assert signed_in.get("/admin/pokemon?gen=12&sort=nope").status_code == 200
