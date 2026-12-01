"""Sprite service client and the resolver's overlay (#358). No network: the
sprite service is an httpx.MockTransport, the database a mock session."""

import logging
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.schemas.pokemon_resolved import (
    FormData,
    PokemonResolvedResponse,
    SpriteUrlsFull,
    VarietyData,
)
from app.services.pokemon_resolver import PokemonResolverService
from app.services.sprite_service import MAX_BATCH, RETRY_AFTER, SpriteServiceClient

SELF = "https://sprites.example.test/files"


def _urls(key: str) -> dict:
    """What the sprite service returns for a key: every field filled except
    the female ones (null = no file chosen)."""
    out = {f: None for f in SpriteUrlsFull.model_fields}
    out.update(official_artwork=f"{SELF}/pokeapi/r/{key}-art.png", home=f"{SELF}/pokeapi/r/{key}-home.png",
               game_front=f"{SELF}/showdown/d/{key}.png", icon=f"{SELF}/pokesprite/r/{key}.png")
    return out


class FakeService:
    """The sprite service's POST /v1/resolve; `known` keys get URLs."""

    def __init__(self, known=("charizard", "charizard-mega-x", "charizard-mega-y", "unown-b")):
        self.known = set(known)
        self.calls: list[dict] = []
        self.status = 200
        self.error: Exception | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.error:
            raise self.error
        body = __import__("json").loads(request.content)
        self.calls.append(body)
        if self.status != 200:
            return httpx.Response(self.status, json={"detail": "no sprite index yet"})
        return httpx.Response(200, json={
            "gen": body["gen"],
            "results": {k: (_urls(k) if k in self.known else None) for k in body["keys"]},
        })


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def fake() -> FakeService:
    return FakeService()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def client(fake, clock) -> SpriteServiceClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    return SpriteServiceClient("http://sprites:8010/", client=http, clock=clock)


# ── client ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_disabled_client_makes_no_request(fake):
    off = SpriteServiceClient("", client=httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
    assert not off.enabled
    assert await off.resolve(["charizard"], 9) is None
    assert fake.calls == []


@pytest.mark.asyncio
async def test_resolve_maps_keys(client, fake):
    got = await client.resolve(["charizard", "nope", "charizard", ""], None)
    assert fake.calls == [{"keys": ["charizard", "nope"], "gen": None}]  # deduped, blanks dropped
    assert got["charizard"].home == f"{SELF}/pokeapi/r/charizard-home.png"
    assert got["charizard"].home_female is None
    assert got["nope"] is None


@pytest.mark.asyncio
async def test_resolve_batches_at_the_service_limit(client, fake):
    keys = [f"k{i}" for i in range(MAX_BATCH + 3)]
    await client.resolve(keys, 5)
    assert [len(c["keys"]) for c in fake.calls] == [MAX_BATCH, 3]


@pytest.mark.parametrize("failure", ["503", "connect", "timeout", "garbage"])
@pytest.mark.asyncio
async def test_failure_returns_none_and_waits_before_retrying(client, fake, clock, failure, caplog):
    caplog.set_level(logging.INFO, logger="app.services.sprite_service")
    if failure == "503":
        fake.status = 503
    elif failure == "connect":
        fake.error = httpx.ConnectError("connection refused")
    elif failure == "timeout":
        fake.error = httpx.ReadTimeout("timed out")
    else:
        fake.handler = lambda request: httpx.Response(200, text="<html>")  # type: ignore[method-assign]
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))

    assert await client.resolve(["charizard"], 9) is None
    assert "unavailable" in caplog.text

    # Within the wait, no request at all.
    fake.status, fake.error = 200, None
    fake.calls.clear()
    clock.now += RETRY_AFTER - 1
    assert await client.resolve(["charizard"], 9) is None
    assert fake.calls == []

    # After it, the service is tried again.
    if failure == "garbage":
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(FakeService().handler))
    clock.now += 2
    got = await client.resolve(["charizard"], 9)
    assert got is not None and got["charizard"] is not None
    assert "is back" in caplog.text


# ── resolver overlay ────────────────────────────────────────────────────────

UP = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon"


def _response() -> PokemonResolvedResponse:
    return PokemonResolvedResponse(
        pokemon_id=6, gen=9, name="charizard", types=["Fire", "Flying"], base_stats={},
        abilities=[], height=17, weight=905, species_name="charizard", smogon_analyses=None,
        varieties=[
            VarietyData(name="charizard-mega-x", pokemon_id=10034, is_default=False,
                        resolved_url="/pokemon/10034/resolved",
                        sprite_urls=SpriteUrlsFull(home=f"{UP}/other/home/10034.png")),
            # Slim (not in includes): stays slim.
            VarietyData(name="charizard-mega-y", pokemon_id=10035, is_default=False,
                        resolved_url="/pokemon/10035/resolved"),
        ],
        forms=[
            FormData(name="unown-b", form_id=10001, front_sprite_url=f"{UP}/201-b.png",
                     sprite_urls=SpriteUrlsFull(home=f"{UP}/other/home/201-b.png")),
            FormData(name="unknown-form", form_id=1, front_sprite_url=f"{UP}/x.png"),
        ],
        sprite_urls=SpriteUrlsFull(home=f"{UP}/other/home/6.png", home_female=f"{UP}/broken.png"),
        resolved_at=datetime.now(timezone.utc),
    )


def _service(client: SpriteServiceClient) -> PokemonResolverService:
    svc = PokemonResolverService()
    svc._sprites = client
    svc._resolve_data = AsyncMock(return_value=_response())  # type: ignore[method-assign]
    return svc


@pytest.mark.asyncio
async def test_resolve_overlays_every_sprite_set(client, fake):
    svc = _service(client)
    r = await svc.resolve(6, None, [], MagicMock())

    # One call for all keys, with the request's gen (None = Pokédex), not the
    # cache's 9.
    assert fake.calls == [{"keys": ["charizard", "charizard-mega-x", "charizard-mega-y",
                                    "unown-b", "unknown-form"], "gen": None}]
    assert r.sprite_urls.home == f"{SELF}/pokeapi/r/charizard-home.png"
    assert r.sprite_urls.home_female is None  # the service's "no file" wins
    assert r.varieties[0].sprite_urls.home == f"{SELF}/pokeapi/r/charizard-mega-x-home.png"
    assert r.varieties[1].sprite_urls is None
    assert r.forms[0].sprite_urls.home == f"{SELF}/pokeapi/r/unown-b-home.png"
    assert r.forms[0].front_sprite_url == f"{SELF}/showdown/d/unown-b.png"
    # Unknown to the service: keeps the builder's URL.
    assert r.forms[1].front_sprite_url == f"{UP}/x.png"
    # Non-sprite data untouched.
    assert (r.name, r.types, r.height) == ("charizard", ["Fire", "Flying"], 17)


@pytest.mark.asyncio
async def test_resolve_keeps_upstream_urls_when_the_service_is_down(client, fake):
    fake.error = httpx.ConnectError("connection refused")
    r = await _service(client).resolve(6, 5, [], MagicMock())
    assert r == _response().model_copy(update={"resolved_at": r.resolved_at})
    assert r.sprite_urls.home == f"{UP}/other/home/6.png"


@pytest.mark.asyncio
async def test_resolve_without_a_configured_service_is_unchanged(fake):
    svc = _service(SpriteServiceClient(""))
    r = await svc.resolve(6, 9, [], MagicMock())
    assert r.sprite_urls.home == f"{UP}/other/home/6.png"


def _cached_session(data: dict):
    row = MagicMock()
    row.data = data
    result = MagicMock()
    result.scalar_one_or_none.return_value = row
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    return session


@pytest.mark.asyncio
async def test_varieties_and_forms_from_cache_are_overlaid(client, fake):
    svc = PokemonResolverService()
    svc._sprites = client
    data = _response().model_dump(mode="json")

    v = await svc.resolve_varieties("6", 5, _cached_session(data))
    assert fake.calls[-1] == {"keys": ["charizard-mega-x", "charizard-mega-y"], "gen": 5}
    assert v.varieties[0].sprite_urls.icon == f"{SELF}/pokesprite/r/charizard-mega-x.png"

    f = await svc.resolve_forms("6", 5, _cached_session(data))
    assert fake.calls[-1] == {"keys": ["unown-b", "unknown-form"], "gen": 5}
    assert f.forms[0].sprite_urls.official_artwork == f"{SELF}/pokeapi/r/unown-b-art.png"
    assert f.forms[1].front_sprite_url == f"{UP}/x.png"


@pytest.mark.asyncio
async def test_internal_callers_skip_the_service(client, fake):
    """moves/smogon/flavor text use the data only: no sprite call."""
    svc = _service(client)
    svc._resolve_name_or_id = AsyncMock(return_value=6)  # type: ignore[method-assign]
    await svc.resolve_moves("6", 9, MagicMock())
    assert fake.calls == []
