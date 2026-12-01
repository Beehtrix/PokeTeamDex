"""Client for the self-hosted sprite service (#244, #358).

``POST {SPRITE_SERVICE_URL}/v1/resolve`` takes PokéAPI Pokémon/form names and
a gen and returns the chosen file per ``SpriteUrlsFull`` field, as public URLs
under the service's ``/files``. The resolver overlays those on every
``/resolved``, ``/varieties`` and ``/forms`` response (not on the cached
data), so:

- preference changes and re-imports show up on the next request, with no
  cache flush;
- if the service is down or not configured, the response keeps the URLs the
  resolver built itself (upstream GitHub / Showdown), which the app has
  always used. After a failure the client waits ``RETRY_AFTER`` seconds before
  trying again, so an outage costs one timeout, not one per request.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

import httpx

from app.schemas.pokemon_resolved import SpriteUrlsFull

logger = logging.getLogger(__name__)

MAX_BATCH = 500  # the sprite service's limit per request
RETRY_AFTER = 30.0  # seconds to skip the service after a failure


class SpriteServiceClient:
    def __init__(
        self,
        base_url: str,
        timeout: float = 2.0,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=timeout)
        self._clock = clock
        self._down_until = 0.0
        self._down = False

    @property
    def enabled(self) -> bool:
        return bool(self.base_url)

    async def resolve(self, keys: list[str], gen: int | None) -> dict[str, SpriteUrlsFull | None] | None:
        """Key → its sprite URLs (None for a name the service doesn't know),
        or None when the service is off, cooling down after a failure, or
        fails now: the caller then keeps its own URLs."""
        keys = list(dict.fromkeys(k for k in keys if k))
        if not self.enabled or not keys or self._clock() < self._down_until:
            return None
        results: dict[str, SpriteUrlsFull | None] = {}
        try:
            for start in range(0, len(keys), MAX_BATCH):
                resp = await self._client.post(
                    f"{self.base_url}/v1/resolve",
                    json={"keys": keys[start:start + MAX_BATCH], "gen": gen},
                )
                resp.raise_for_status()
                for key, urls in resp.json()["results"].items():
                    results[key] = SpriteUrlsFull(**urls) if urls else None
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            # 503 (no index yet), connection refused (container stopped),
            # timeout, or a response we can't read.
            self._down_until = self._clock() + RETRY_AFTER
            if not self._down:
                logger.warning(
                    "sprite service %s unavailable (%s: %s); using upstream sprite URLs, "
                    "retrying in %.0fs", self.base_url, type(exc).__name__, exc, RETRY_AFTER)
            self._down = True
            return None
        if self._down:
            logger.info("sprite service %s is back; using self-hosted sprite URLs", self.base_url)
            self._down = False
        return results
