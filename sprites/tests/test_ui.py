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


@pytest.fixture
def settings(tmp_path) -> Settings:
    build_index(tmp_path)
    conn = connect(index_path(tmp_path))
    prefs_mod.save(conn, prefs_mod.from_yaml(RULES_YAML))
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


def test_search(signed_in):
    r = signed_in.get("/admin/pokemon?q=giratina", headers={"HX-Request": "true"})
    assert r.status_code == 200 and "<html" not in r.text
    assert r.text.index("giratina-altered") < r.text.index("giratina-origin")
    assert "pokemon-gen8/regular/giratina-origin.png" in r.text  # the resolved icon
    full = signed_in.get("/admin/pokemon?q=shellos east")
    assert "<html" in full.text and 'href="/admin/pokemon/shellos-east"' in full.text
    assert "No Pokémon or form name" in signed_in.get("/admin/pokemon?q=zzz_%").text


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
