from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # extra="ignore": .env is shared with docker compose, which reads the
    # sprite service's SPRITES_* settings from it; they aren't the API's.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str
    secret_key: str
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 43200  # 30 days

    # Set to true in local .env for Swagger UI; always false in production
    debug: bool = False

    # Update notification
    app_version: str = "1.0.0"
    notify_update_secret: str = ""
    firebase_service_account_json: str = "{}"

    # Structured logging — Loki push endpoint (Docker internal default)
    loki_url: str = "http://loki:3100"

    # Public scheme + host the API is reached at, e.g. https://poketeamdex.duckdns.org.
    # Used for the absolute navigation URLs in /pokemon responses (moves_url,
    # varieties_url, resolved_url, …). Behind a TLS-terminating reverse proxy
    # the request itself arrives as plain http, so set this in production.
    # Empty = derive from the incoming request (fine for local dev).
    public_base_url: str = ""

    # Self-hosted sprite service (#244, #358), e.g. http://sprites:8010 inside
    # the compose network. When set, /resolved, /varieties and /forms take
    # their SpriteUrlsFull from it on every response. Empty, or the service
    # unreachable → the resolver's own upstream URLs (logged).
    sprite_service_url: str = ""
    sprite_service_timeout: float = 2.0


settings = Settings()
