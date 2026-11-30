# Sprite Service

Self-hosted Pokémon sprites and artwork for PokeTeamDex (#244). Design and task list: [`docs/investigation/244-backend-sprite-url-consolidation.md`](../docs/investigation/244-backend-sprite-url-consolidation.md).

Status: serves files (#353) and imports the git sources (#354) and Pokémon Showdown (#355). The index (#356), the lookup API and preferences (#357), and the admin UI (#359) come later.

---

## Structure

| Path | Purpose |
|------|---------|
| `app/main.py` | `create_app()`: `GET /health`, `/files/*` static files (CORS + immutable cache headers) |
| `app/config.py` | `Settings`: `DATA_DIR`, `PUBLIC_BASE_URL`, `file_url()` |
| `app/importers/sources.py` | Every source: git repos, refs and folder rules; Showdown folders; `sources.toml` overrides |
| `app/importers/git_import.py` | Sparse, shallow, blob-less clone per source → publish a revision |
| `app/importers/showdown_import.py` | Showdown folder listings → incremental HTTP mirror → publish a revision |
| `app/importers/revisions.py` | Revision folders, manifests, diffs, hard-linking, prune (shared by all importers) |
| `app/importers/common.py` | Import errors and results, the per-source lock, revision pruning |
| `app/importers/__main__.py` | CLI: `import`, `status`, `prune` |
| `tests/` | pytest suite (`python -m pytest`); `tests/fixtures/` holds a trimmed real Showdown listing |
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
| `files/<source>/<revision>/<original path>` | Published images, served at `/files/...`. `<revision>` is the first 12 characters of the upstream commit SHA, or for Showdown the import date (`2026-11-30`, then `2026-11-30.2` for a second import that day). |
| `imports/<source>.json` | Current and previous revision: commit, import time, file count, size |
| `imports/<source>/<revision>.json` | Manifest: path → sha256, size (used for diffs and hard-linking) |
| `git/<source>/` | The source's sparse clone, kept so later imports download only changes |
| `mirror/showdown/` | Showdown files as last downloaded, plus `.mirror-state.json` (listed size and date, ETag, Last-Modified per file). Makes imports incremental and resumable. |
| `sources.toml` | Optional overrides (below) |

## Importers

```bash
python -m app.importers import --all            # or: import pokeapi showdown
python -m app.importers import pokeapi --force  # rebuild even if up to date
                                                # (showdown: also accepts a folder that shrank >10%)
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

| Source | Upstream | Imported folders |
|---|---|---|
| `showdown` | `https://play.pokemonshowdown.com/sprites` | `gen1`; `gen2`–`gen5` and their `-shiny` folders; `gen6`; `gen5ani`, `ani`, `dex`, `home` and their `-shiny` folders. 18 folders, 19,069 files, about 540 MB (measured 2026-11-30; `ani` and `ani-shiny` are 320 MB of it). Upstream has no `gen1-shiny` or `gen6-shiny`. |

How a git import works:
- **Resolve:** a branch ref is resolved with `git ls-remote`. If that commit is already the current revision and the folder rules are unchanged, the import does nothing.
- **Fetch:** `git fetch --depth 1 --filter=blob:none` plus non-cone sparse checkout, so no history and no files outside the selected folders are downloaded.
- **Publish:** files are copied into `files/<source>/.staging-<revision>/`, then renamed to the final name when complete. Files unchanged since the current revision are hard-linked to it instead of copied.
- **Report:** the old current revision becomes previous, and the import prints added/removed/changed counts with sample paths.
- **Prune:** after an import that changed something, revisions other than current and previous are deleted, and `git gc` drops the old commits' objects from the clone. `prune` runs the same cleanup by hand; it refuses while an import of the source is running.
- **Failure:** a failed import leaves the current revision untouched. Only one import per source runs at a time (`flock`).
- **Windows data folder:** antivirus or a file watcher can lock new files for a while, which blocks the final folder rename. The importer retries for up to 5 minutes and says so; Linux never waits.

How the Showdown import works:
- **List:** each folder's directory listing (`<folder>/?view=dir`) gives every file's name, size and modification time. The sprites root lists dozens of folders we don't use, so the folder list is config, not discovered.
- **Check:** the listing is parsed strictly. A missing file list, a row without a size or date, or a link that doesn't match its file name means the page changed format: the import fails before publishing anything, and the current revision keeps serving. So does an empty folder, a 404 folder, or a folder that lost more than 10% of its files since the current revision (`--force` accepts a real removal).
- **Up to date:** if every listed name, size and date matches the current revision, nothing is downloaded.
- **Download:** only files whose listed size or date changed since they were mirrored, sent with `If-None-Match`/`If-Modified-Since`. Requests are 0.2 s apart on one keep-alive connection; 429 and 5xx responses are retried with backoff, honouring `Retry-After`. Each file must be an image of the listed size (no WebP is requested, since Cloudflare can convert images for clients that accept it). Showdown has Cloudflare Polish on, which serves some images re-optimised and slightly smaller than listed (e.g. `ani-shiny/absol-mega.gif`: 107,443 bytes, listed 104.97 KiB, `cf-polished: ok, orig_size=107492`; palette renumbered, no visible pixel changed). Such a copy is accepted when Cloudflare's reported `orig_size` matches the listing, and `orig_size` is recorded in the mirror state. Fetching the original would mean bypassing Cloudflare's cache, which isn't polite.
- **Resume:** download progress is saved to `mirror/showdown/.mirror-state.json` as it goes, also when an import fails, so the next run fetches only what's left.
- **Publish:** the mirror becomes `files/showdown/<date>/`, with files hard-linked from the mirror (a changed file is written to a new file and renamed, so older revisions keep their bytes). Same report and pruning as the git sources; the mirror itself is never pruned.
- **Skipped names:** a name that differs from another in the same folder only by case (`ani-shiny/unown-L.gif` next to `unown-l.gif`) or that Windows can't store (`types/???.png`) is skipped and reported, so a revision is the same on every filesystem. The import still checks that mirrored + skipped equals the listed count.

Folder rules (git sources): each rule is a repo-relative folder (ending in `/`) or file, and the longest matching rule decides. That lets an excluded folder keep a re-included subfolder.

### `sources.toml`

Optional overrides, read from `<DATA_DIR>/sources.toml`, so the server can change sources without an image rebuild:

```toml
[pokeapi]
ref = "c0542f7c51215d9672439012838c99f520596cbd"   # pin instead of tracking master
exclude_extra = ["sprites/pokemon/other/dream-world/"]

[koenig]
enabled = false   # skipped by `import --all`

[showdown]
folders_extra = ["itemicons", "types"]   # mirror more Showdown folders
request_interval = 0.5                   # seconds between requests
user_agent = "PokeTeamDex-sprite-mirror/1.0 (contact: you@example.com)"
```

Git source keys: `ref`, `repo`, `enabled`, `include` / `exclude` (replace the defaults), `include_extra` / `exclude_extra` (add to them), `exclude_names`. Showdown keys: `base_url`, `enabled`, `folders` (replaces the default list), `folders_extra` (adds to it), `request_interval`, `user_agent`. Unknown sources or keys are an error.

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
