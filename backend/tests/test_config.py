"""Settings read the .env that docker compose shares with the sprite service."""

from app.core.config import Settings


def test_sprite_service_keys_in_env_are_ignored(tmp_path, monkeypatch):
    # Environment variables beat .env; read these two from the file.
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "DATABASE_URL=postgresql+asyncpg://u:p@db/x\n"
        "SECRET_KEY=k\n"
        "SPRITES_ADMIN_SECRET=s\n"
        "SPRITES_ADMIN_EMAILS=a@example.com\n"
        "SPRITES_DISCORD_WEBHOOK_URL=https://discord.example/hook\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=env)
    assert settings.secret_key == "k"
    assert not hasattr(settings, "sprites_admin_secret")
