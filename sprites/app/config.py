from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # Root of the service's data. Images live under <data_dir>/files and are
    # served at /files/<path>. In Docker this is a bind mount (SPRITES_DATA_DIR
    # on the host), so the data can move drives without touching the image.
    data_dir: Path = Path("/data")

    # Public scheme + host the service is reached at, e.g.
    # https://sprites.poketeamdex.duckdns.org. Every public file URL is built
    # from this, never from the incoming request, so it is correct behind any
    # TLS-terminating reverse proxy. Empty = relative URLs (/files/...).
    public_base_url: str = ""

    # Admin endpoints (/v1/admin, #357) need this in the X-Admin-Secret
    # header. Empty = admin endpoints disabled (403).
    admin_secret: str = ""

    # The backend whose /resolved cache is flushed after a preference change
    # or an import (DELETE /admin/cache/pokemon), and its admin secret
    # (NOTIFY_UPDATE_SECRET). Either empty = no flush (reported as skipped).
    backend_url: str = ""
    backend_admin_secret: str = ""

    # Admin web UI (/admin, #359): who may sign in, with their PokeTeamDex
    # account (checked through BACKEND_URL's /auth/login). Comma-separated
    # emails; empty = nobody, the UI is disabled.
    admin_emails: str = ""
    # Key that signs the UI's session cookie. Empty = a random key per start,
    # so a restart signs everyone out.
    session_secret: str = ""

    @property
    def admin_email_set(self) -> frozenset[str]:
        return frozenset(e.strip().lower() for e in self.admin_emails.split(",") if e.strip())

    # Discord webhook that imports (CLI and admin API) report to: started,
    # finished, and each error. Empty = no notifications.
    discord_webhook_url: str = ""

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"

    def file_url(self, relative_path: str) -> str:
        """Public URL for a file stored at <files_dir>/<relative_path>."""
        return f"{self.public_base_url.rstrip('/')}/files/{relative_path.lstrip('/')}"
