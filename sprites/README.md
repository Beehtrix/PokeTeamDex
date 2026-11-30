# Sprite Service

Self-hosted Pokémon sprites and artwork for PokeTeamDex (#244). Design and task list: [`docs/investigation/244-backend-sprite-url-consolidation.md`](../docs/investigation/244-backend-sprite-url-consolidation.md).

Status: serves files (#353) and imports the git sources (#354). The Showdown importer (#355), the index (#356), the lookup API and preferences (#357), and the admin UI (#359) come later.

---

## Structure

| Path | Purpose |
|------|---------|
| `app/main.py` | `create_app()`: `GET /health`, `/files/*` static files (CORS + immutable cache headers) |
| `app/config.py` | `Settings`: `DATA_DIR`, `PUBLIC_BASE_URL`, `file_url()` |
| `app/importers/sources.py` | The git sources, their refs and folder rules; `sources.toml` overrides |
| `app/importers/git_import.py` | Sparse, shallow, blob-less clone per source → publish a revision |
| `app/importers/revisions.py` | Revision folders, manifests, diffs, hard-linking, prune (shared with #355) |
| `app/importers/__main__.py` | CLI: `import`, `status`, `prune` |
| `tests/` | pytest suite (`python -m pytest`) |
| `Dockerfile` | Image `ghcr.io/kwasiasante/poketeamdex-sprites`; build context is the repo root |

## Endpoints

| Route | Description |
|-------|-------------|
| `GET /health` | `{"status": "ok", "files_dir": true}` |
| `GET/HEAD /files/<path>` | File at `<DATA_DIR>/files/<path>`. Hits get `Cache-Control: public, max-age=31536000, immutable`; every response (including 404) gets `Access-Control-Allow-Origin: *` for the web build. |

File paths include the source revision (`files/<source>/<revision>/…`, from #354), so a URL never changes meaning and can be cached forever.

## Data layout

| Path under `DATA_DIR` | Contents |
|---|---|
| `files/<source>/<revision>/<original path>` | Published images, served at `/files/...`. `<revision>` is the first 12 characters of the upstream commit SHA. |
| `imports/<source>.json` | Current and previous revision: commit, import time, file count, size |
| `imports/<source>/<revision>.json` | Manifest: path → sha256, size (used for diffs and hard-linking) |
| `git/<source>/` | The source's sparse clone, kept so later imports download only changes |
| `sources.toml` | Optional overrides (below) |

## Importers

```bash
python -m app.importers import --all            # or: import pokeapi koenig
python -m app.importers import pokeapi --force  # rebuild even if up to date
python -m app.importers status
python -m app.importers import --all --no-prune # keep old revisions this time
python -m app.importers prune [--dry-run]       # keep current + previous revision only
```

| Source | Repo | Ref | Imported folders |
|---|---|---|---|
| `pokeapi` | PokeAPI/sprites | `master` | `sprites/pokemon/` minus unused 3D renders (Let's Go; Gen 8 BDSP/Legends Arceus/Sword-Shield; Gen 9 Champions/Legends Z-A; their `icons/` are kept) and `other/showdown/` (#355 mirrors Showdown itself). No `back/` folders anywhere (unused). About 5.4 GB, 52k files. |
| `pokesprite` | msikma/pokesprite | `c5aaa61` (pinned) | `pokemon-gen7x/`, `pokemon-gen8/` |
| `bamq` | bamq/pokemon-sprites | `c1958e7` (pinned) | `pokemon/` |
| `koenig` | koenigderluegner/pokemon-sprites | `main` | `apps/pokemon-sprite/sprites/` (26,576 icons) |

The two pins match `scripts/build_icon_map.py`, so self-hosted icons match `shared/pokesprite_icons.json`.

How an import works:
- **Resolve:** a branch ref is resolved with `git ls-remote`. If that commit is already the current revision and the folder rules are unchanged, the import does nothing.
- **Fetch:** `git fetch --depth 1 --filter=blob:none` plus non-cone sparse checkout, so no history and no files outside the selected folders are downloaded.
- **Publish:** files are copied into `files/<source>/.staging-<revision>/`, then renamed to the final name when complete. Files unchanged since the current revision are hard-linked to it instead of copied.
- **Report:** the old current revision becomes previous, and the import prints added/removed/changed counts with sample paths.
- **Prune:** after an import that changed something, revisions other than current and previous are deleted, and `git gc` drops the old commits' objects from the clone. `prune` runs the same cleanup by hand; it refuses while an import of the source is running.
- **Failure:** a failed import leaves the current revision untouched. Only one import per source runs at a time (`flock`).

Folder rules: each rule is a repo-relative folder (ending in `/`) or file, and the longest matching rule decides. That lets an excluded folder keep a re-included subfolder.

### `sources.toml`

Optional overrides, read from `<DATA_DIR>/sources.toml`, so the server can change sources without an image rebuild:

```toml
[pokeapi]
ref = "c0542f7c51215d9672439012838c99f520596cbd"   # pin instead of tracking master
exclude_extra = ["sprites/pokemon/other/dream-world/"]

[koenig]
enabled = false   # skipped by `import --all`
```

Keys: `ref`, `repo`, `enabled`, `include` / `exclude` (replace the defaults), `include_extra` / `exclude_extra` (add to them). Unknown sources or keys are an error.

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
