"""Tests for _base_url — the scheme+host prefix of /pokemon navigation URLs.

Behind a TLS-terminating reverse proxy the request reaches uvicorn as plain
http, so the PUBLIC_BASE_URL setting must win over the request (#353).
"""

from starlette.requests import Request

from app.core.config import settings
from app.routers.pokemon import _base_url


def _request(scheme: str = "http", host: str = "poketeamdex.duckdns.org") -> Request:
    return Request({
        "type": "http",
        "scheme": scheme,
        "server": (host, 80),
        "path": "/pokemon/25/resolved",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", host.encode())],
    })


def test_uses_public_base_url_when_set(monkeypatch):
    monkeypatch.setattr(settings, "public_base_url", "https://poketeamdex.duckdns.org")
    assert _base_url(_request(scheme="http")) == "https://poketeamdex.duckdns.org"


def test_strips_trailing_slash_from_public_base_url(monkeypatch):
    monkeypatch.setattr(settings, "public_base_url", "https://poketeamdex.duckdns.org/")
    assert _base_url(_request()) == "https://poketeamdex.duckdns.org"


def test_falls_back_to_request_when_unset(monkeypatch):
    monkeypatch.setattr(settings, "public_base_url", "")
    assert _base_url(_request(scheme="http", host="localhost:8000")) == "http://localhost:8000"
