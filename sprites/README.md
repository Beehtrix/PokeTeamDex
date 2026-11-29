# Sprite Service

Self-hosted Pokémon sprites and artwork for PokeTeamDex (#244). Design and task list: [`docs/investigation/244-backend-sprite-url-consolidation.md`](../docs/investigation/244-backend-sprite-url-consolidation.md).

Status: **skeleton** (#353). It serves files; importers (#354, #355), the index (#356), the lookup API and preferences (#357), and the admin UI (#359) come later.

---

## Structure

| Path | Purpose |
|------|---------|
| `app/main.py` | `create_app()`: `GET /health`, `/files/*` static files (CORS + immutable cache headers) |
| `app/config.py` | `Settings`: `DATA_DIR`, `PUBLIC_BASE_URL`, `file_url()` |
| `tests/` | pytest suite (`python -m pytest`) |
| `Dockerfile` | Image `ghcr.io/kwasiasante/poketeamdex-sprites`; build context is the repo root |

## Endpoints

| Route | Description |
|-------|-------------|
| `GET /health` | `{"status": "ok", "files_dir": true}` |
| `GET/HEAD /files/<path>` | File at `<DATA_DIR>/files/<path>`. Hits get `Cache-Control: public, max-age=31536000, immutable`; every response (including 404) gets `Access-Control-Allow-Origin: *` for the web build. |

File paths include the source revision (`files/<source>/<revision>/…`, from #354), so a URL never changes meaning and can be cached forever.

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `DATA_DIR` | `/data` | Data root inside the container. Images live in `<DATA_DIR>/files`. |
| `PUBLIC_BASE_URL` | empty | Public scheme + host, e.g. `https://sprites.poketeamdex.duckdns.org`. Public file URLs are built from this, never from the request, so they're correct behind any TLS-terminating proxy. Empty = relative `/files/…` URLs. |

## Proxy-agnostic by design

The service serves its own files and builds its own public URLs. A reverse proxy (Caddy, nginx, Traefik, a tunnel, …) only needs to forward the hostname to port `8010`; nothing in the repo depends on which proxy is used. Admin endpoints (later tasks) authenticate in the app, not in the proxy.

## Local development

```bash
# From backend/: runs the API and the sprite service together
docker compose up sprites          # http://localhost:8010/health

# Or without Docker (any Python 3.12 venv)
cd sprites
pip install -r requirements.txt
DATA_DIR=./data uvicorn app.main:app --port 8010 --reload
python -m pytest -q
```

Production setup: [`backend/SETUP.md` → Sprite service](../backend/SETUP.md#sprite-service).
