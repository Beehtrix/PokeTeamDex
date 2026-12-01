"""Optional Discord notifications for imports: started, finished, and each
error, sent to ``DISCORD_WEBHOOK_URL`` (unset = no notifications).

A notification never fails an import: problems come back as a warning
string for the import's log, and the webhook URL (a secret) never appears
in it.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import httpx

from app.config import Settings

TIMEOUT = 10.0
MAX_RATE_LIMIT_WAIT = 5.0

BLUE, GREEN, ORANGE, RED = 0x3498DB, 0x2ECC71, 0xE67E22, 0xE74C3C

# Discord's embed limits.
TITLE_MAX, DESCRIPTION_MAX, FIELD_MAX = 256, 4096, 1024


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def code_block(text: str, limit: int = 1500) -> str:
    """``text`` as a Discord code block (backticks inside it can't close it)."""
    return f"```\n{_clip(text.replace('```', 'ʼʼʼ'), limit)}\n```"


class Notifier:
    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None):
        self.url = settings.discord_webhook_url
        self.transport = transport

    @property
    def enabled(self) -> bool:
        return bool(self.url)

    def send(self, title: str, description: str = "", *, color: int = BLUE,
             fields: dict[str, str] | None = None) -> str | None:
        """Post one embed. Returns None when sent or disabled, else a warning."""
        if not self.enabled:
            return None
        embed = {
            "title": _clip(title, TITLE_MAX),
            "color": color,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "fields": [{"name": _clip(k, 256), "value": _clip(v or "—", FIELD_MAX), "inline": len(v) < 40}
                       for k, v in (fields or {}).items()][:25],
        }
        if description:
            embed["description"] = _clip(description, DESCRIPTION_MAX)
        payload = {"username": "PokeTeamDex sprites", "embeds": [embed],
                   "allowed_mentions": {"parse": []}}  # never ping anyone
        try:
            with httpx.Client(timeout=TIMEOUT, transport=self.transport) as client:
                resp = client.post(self.url, json=payload)
                if resp.status_code == 429:  # rate limited: wait once, as asked
                    wait = float(_json(resp).get("retry_after", 1.0))
                    time.sleep(min(max(wait, 0.0), MAX_RATE_LIMIT_WAIT))
                    resp = client.post(self.url, json=payload)
        except httpx.HTTPError as exc:
            return f"warning: Discord notification failed: {exc.__class__.__name__}: " + \
                str(exc).replace(self.url, "<webhook>")
        if resp.status_code >= 300:
            return f"warning: Discord notification failed: HTTP {resp.status_code}"
        return None


def _json(resp: httpx.Response) -> dict:
    try:
        body = resp.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}
