from app.config import Settings
from app.main import IMMUTABLE_CACHE, create_app

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _put(settings: Settings, rel: str, data: bytes = PNG) -> None:
    path = settings.files_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


# ── /health ──────────────────────────────────────────────────────────────────

def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "files_dir": True}


def test_creates_files_dir_on_fresh_volume(tmp_path):
    settings = Settings(data_dir=tmp_path / "fresh")
    create_app(settings)
    assert settings.files_dir.is_dir()


# ── /files ───────────────────────────────────────────────────────────────────

def test_serves_file_with_cors_and_immutable_cache(client, settings):
    _put(settings, "pokeapi/abc123/sprites/pokemon/25.png")
    r = client.get("/files/pokeapi/abc123/sprites/pokemon/25.png")
    assert r.status_code == 200
    assert r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["access-control-allow-origin"] == "*"
    assert r.headers["cache-control"] == IMMUTABLE_CACHE


def test_head_request(client, settings):
    _put(settings, "a/b.png")
    r = client.head("/files/a/b.png")
    assert r.status_code == 200
    assert r.headers["cache-control"] == IMMUTABLE_CACHE


def test_conditional_request_returns_304_with_cache_headers(client, settings):
    _put(settings, "a/b.png")
    etag = client.get("/files/a/b.png").headers["etag"]
    r = client.get("/files/a/b.png", headers={"if-none-match": etag})
    assert r.status_code == 304
    assert r.headers["cache-control"] == IMMUTABLE_CACHE


def test_missing_file_is_404_and_not_cached_forever(client):
    r = client.get("/files/nope/missing.png")
    assert r.status_code == 404
    assert r.headers.get("cache-control") != IMMUTABLE_CACHE
    # Still CORS-readable so the web build sees a clean 404, not a CORS error.
    assert r.headers["access-control-allow-origin"] == "*"


def test_path_traversal_is_blocked(client, settings):
    (settings.data_dir / "secret.txt").write_text("nope")
    for path in ("/files/../secret.txt", "/files/%2e%2e/secret.txt"):
        r = client.get(path)
        assert r.status_code == 404, path
        assert "nope" not in r.text


# ── public URLs ──────────────────────────────────────────────────────────────

def test_file_url_uses_public_base_url():
    s = Settings(data_dir="/data", public_base_url="https://sprites.example.test/")
    assert s.file_url("/pokesprite/c5aa/regular/pikachu.png") == (
        "https://sprites.example.test/files/pokesprite/c5aa/regular/pikachu.png"
    )


def test_file_url_is_relative_when_unset():
    s = Settings(data_dir="/data", public_base_url="")
    assert s.file_url("a/b.png") == "/files/a/b.png"
