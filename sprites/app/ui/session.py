"""Admin UI sign-in (#359): your PokeTeamDex account, if its email is in
``ADMIN_EMAILS``.

The service checks the email and password with the backend's
``POST /auth/login`` and reads the account's email from ``GET /auth/me``.
It keeps neither the password nor the backend's token: a signed session
cookie holds only the email and an expiry, and every request checks the
email against ``ADMIN_EMAILS`` again, so removing an email signs it out.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

import httpx
from fastapi import Request, Response

from app.config import Settings

COOKIE = "sprites_admin"
MAX_AGE = 7 * 24 * 3600
TIMEOUT = 10.0
# Requests from the UI's own scripts carry this header. A page on another
# site can't add it without a CORS preflight, which this service never
# grants, so a cookie alone can't change anything (CSRF).
UI_HEADER = "X-Admin-UI"


class SignInError(Exception):
    """A sign-in that failed; the message is shown on the login page."""


class Sessions:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._key = (settings.session_secret or secrets.token_hex(32)).encode()

    def _sign(self, body: str) -> str:
        return hmac.new(self._key, body.encode(), hashlib.sha256).hexdigest()

    def issue(self, email: str, now: float | None = None) -> str:
        payload = json.dumps({"e": email, "x": int((now or time.time()) + MAX_AGE)}, separators=(",", ":"))
        body = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
        return f"{body}.{self._sign(body)}"

    def email(self, cookie: str | None, now: float | None = None) -> str | None:
        """The signed-in admin's email, or None (no cookie, forged, expired,
        or no longer in ADMIN_EMAILS)."""
        if not cookie or "." not in cookie:
            return None
        body, sig = cookie.rsplit(".", 1)
        if not hmac.compare_digest(sig, self._sign(body)):
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            email, expires = str(data["e"]), int(data["x"])
        except (ValueError, KeyError, TypeError):
            return None
        if expires < (now or time.time()) or email.lower() not in self.settings.admin_email_set:
            return None
        return email

    def set_cookie(self, response: Response, email: str) -> None:
        response.set_cookie(COOKIE, self.issue(email), max_age=MAX_AGE, httponly=True, samesite="strict",
                            secure=self.settings.public_base_url.startswith("https://"), path="/")

    @staticmethod
    def clear_cookie(response: Response) -> None:
        response.delete_cookie(COOKIE, path="/")


def current_admin(request: Request) -> str | None:
    return request.app.state.sessions.email(request.cookies.get(COOKIE))


def sign_in(settings: Settings, email: str, password: str, *,
            transport: httpx.BaseTransport | None = None) -> str:
    """Check the account with the backend; returns its email or raises
    SignInError."""
    if not settings.admin_email_set:
        raise SignInError("Sign-in is disabled: set ADMIN_EMAILS.")
    if not settings.backend_url:
        raise SignInError("Sign-in is unavailable: BACKEND_URL is not set.")
    base = settings.backend_url.rstrip("/")
    try:
        with httpx.Client(timeout=TIMEOUT, transport=transport) as client:
            resp = client.post(f"{base}/auth/login", json={"email": email, "password": password})
            if resp.status_code in (401, 422):
                raise SignInError("Wrong email or password.")
            if resp.status_code != 200:
                raise SignInError(f"The API answered HTTP {resp.status_code}; try again later.")
            token = resp.json().get("access_token", "")
            me = client.get(f"{base}/auth/me", headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise SignInError(f"Can't reach the API ({exc.__class__.__name__}); try again later.") from None
    if me.status_code != 200:
        raise SignInError(f"The API answered HTTP {me.status_code}; try again later.")
    account = str(me.json().get("email", ""))
    if account.lower() not in settings.admin_email_set:
        raise SignInError("This account isn't an admin of the sprite service.")
    return account
