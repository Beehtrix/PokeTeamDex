# Sprite Service

Self-hosted Pokémon sprites and artwork for PokeTeamDex (#244). Design and task list: [`docs/investigation/244-backend-sprite-url-consolidation.md`](../docs/investigation/244-backend-sprite-url-consolidation.md).

Status: serves files (#353), imports the git sources (#354) and Pokémon Showdown (#355), indexes every image by PokéAPI name (#356), and chooses a file per `SpriteUrlsFull` field from configurable preferences, served by the lookup API (#357). The admin API (#357) edits preferences and starts imports; the admin UI (#359) at `/admin` browses every Pokémon's files and pins them (its preferences, unmatched and imports pages come in later PRs).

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
| `app/index/names.py` | PokéAPI's Pokémon, form and species names, loaded from the `pokeapi-data` CSVs |
| `app/index/dex.py` | Generations, types and regional dex numbers for the admin UI's list filters, plus the game → regional dex table (same games as the app's Pokédex filter) |
| `app/index/resolve.py` | `Resolver`: a source's own name (`mrmime`, `garchomp-megaz`, `indeedee-f`) → PokéAPI keys |
| `app/index/matchers.py` | One matcher per source: folder layout → kind/gen/game/style/shiny/female, file name → keys; alias and known-extra tables |
| `app/index/imagesize.py` | Width/height from PNG, GIF, WebP and SVG headers |
| `app/index/db.py` | SQLite schema of `index.sqlite` |
| `app/index/build.py` | Index build, coverage and unmatched queries |
| `app/index/__main__.py` | CLI: `build`, `unmatched`, `coverage`, `show` |
| `app/lookup/prefs.py` | Preferences: rules per slot/field and gen, per-Pokémon rules and pins; YAML and database load/save |
| `app/lookup/chooser.py` | `Chooser`: pins, then rules, applied to one key's indexed files → one file per `SpriteUrlsFull` field |
| `app/lookup/api.py` | Lookup API: `/v1/pokemon/{key}/assets`, `/v1/pokemon/{key}/resolved`, `POST /v1/resolve` |
| `app/lookup/snapshot.py` | Compares the chooser with the backend's sprite URLs before #358 |
| `app/lookup/__main__.py` | CLI: `resolve`, `prefs export/load`, `snapshot` |
| `preferences.yaml` | The preferences, seeded from the backend's behaviour; loaded into an empty database |
| `app/admin/api.py` | Admin API (`/v1/admin`, needs `ADMIN_SECRET`): preference edits, YAML export/import, imports, unmatched list |
| `app/admin/jobs.py` | One background import at a time, with its log and result |
| `app/admin/backend.py` | Flushes the backend's `/resolved` cache after a change |
| `app/importers/run.py` | Runs imports + one index rebuild; shared by the CLI and the admin API. Sends the Discord notifications. |
| `app/notify.py` | Posts import notifications to `DISCORD_WEBHOOK_URL` (optional) |
| `app/ui/routes.py` | Admin web UI (`/admin`, #359): sign-in, the Pokémon list, the Pokémon page and the Pins page. Pages only read; changes go through the admin API |
| `app/ui/listing.py` | The Pokémon list's filters and sorts (generation, game, type; dex number or name), and a species' forms |
| `app/ui/session.py` | UI sign-in through the backend's `/auth/login` + `ADMIN_EMAILS`, and the signed session cookie |
| `app/ui/templates/` | Jinja2 pages and the htmx fragments they reload |
| `app/ui/static/` | `admin.js` (calls the admin API), `admin.css`, and a vendored `htmx.min.js` (2.0.11; no CDN) |
| `tests/` | pytest suite (`python -m pytest`); `tests/fixtures/` holds a trimmed real Showdown listing, a trimmed copy of PokéAPI's CSVs and `resolved_snapshot.json` (the backend's sprite URLs, from `scripts/capture_sprite_snapshot.py`) |
| `Dockerfile` | Image `ghcr.io/kwasiasante/poketeamdex-sprites`; build context is the repo root |

## Endpoints

| Route | Description |
|-------|-------------|
| `GET /health` | `{"status": "ok", "files_dir": true}` |
| `GET/HEAD /files/<path>` | File at `<DATA_DIR>/files/<path>`. Hits get `Cache-Control: public, max-age=31536000, immutable`; every response (including 404) gets `Access-Control-Allow-Origin: *` for the web build. |
| `GET /v1/pokemon/{key}/resolved?gen=&explain=` | The chosen file per `SpriteUrlsFull` field (same 16 field names as the backend). `gen` omitted = no gen (the Pokédex). `explain=true` adds the rule behind each choice. 404 for an unknown key. |
| `POST /v1/resolve` | `{"keys": [...], "gen": 5}` → `{"results": {key: sprite_urls or null}}`, up to 500 keys; the backend's call for `/varieties` and `/forms` (#358) |
| `GET /v1/pokemon/{key}/assets` | Every indexed file for the key, grouped by source and kind, bonus art included |

`key` is a PokéAPI Pokémon or form name. The lookup endpoints are public and read-only: they only return URLs of files `/files` already serves. They answer 503 until an index has been built.

### Admin API

Every `/v1/admin` route needs `X-Admin-Secret` equal to `ADMIN_SECRET` (with `ADMIN_SECRET` unset, scripts get 403), or a signed-in admin UI session plus the UI's `X-Admin-UI: 1` header. Another site can't add that header without a CORS preflight, which the service never allows, so the session cookie alone changes nothing.

### Admin UI

`/admin` (#359): server-rendered pages (Jinja2 + htmx), no build step. Sign in with a PokeTeamDex account whose email is in `ADMIN_EMAILS`; the service checks it with the backend's `POST /auth/login` and `GET /auth/me` and keeps neither the password nor the token. The session is an HMAC-signed, `HttpOnly`, `SameSite=Strict` cookie (7 days) holding only the email, re-checked against `ADMIN_EMAILS` on every request. Pages send a strict Content-Security-Policy (scripts and styles from the service only).

| Page | What it does |
|------|--------------|
| `/admin/pokemon?q=&gen=&game=&type=&sort=&forms=` | Every Pokémon in dex order with its icon, number and types, and the app Pokédex's filters: generation, game (its regional dex, in that dex's order; needs a generation, like the app), type, sort by dex number or name. `forms=true` adds form entries; a search (name or number) always includes them |
| `/admin/pokemon/{key}?gen=&species=` | Per `SpriteUrlsFull` field: the chosen file, the rule or pin behind it, and every file that could fill it, grouped by source (a gen's view lists only that gen's battle sprites). A bar links every Pokémon and form of the species, and a contents panel jumps to each field. `species=true` adds the species' default Pokémon's files. Click a file to pin it (every gen, or the gen shown); Unpin removes a pin |
| `/admin/pokemon/{key}/icon` | Redirects to the key's Pokédex icon, so list rows load their icons as they scroll into view |
| `/admin/pins` | Every pin, by Pokémon, with its file, gens and note; Unpin from here too |

Pins go through `PUT`/`DELETE /v1/admin/pokemon/{key}/pins/{field}`, so they flush the backend's cache like any API change.

| Route | Description |
|-------|-------------|
| `GET /v1/admin/preferences` | The stored preferences, in the YAML document's structure |
| `GET` / `PUT /v1/admin/preferences/export` | The preferences as YAML / replace them all with a YAML body (422 and no change if it doesn't parse) |
| `POST /v1/admin/preferences/reset` | Replace them with the image's `preferences.yaml` |
| `PUT` / `DELETE /v1/admin/preferences/rules/{target}/{scope}` | A global candidate list (JSON list body), e.g. `.../rules/icon_shiny/any` |
| `PUT` / `DELETE /v1/admin/pokemon/{key}/rules/{target}/{scope}` | One Pokémon's own list |
| `PUT` / `DELETE /v1/admin/pokemon/{key}/pins/{field}?gen=` | Pin a file (`{"source", "path", "note"}`; it must be in the index), for every gen or one |
| `GET /v1/admin/unmatched?source=&known=` | Files with no PokéAPI name (`known=true`: the expected extras) |
| `POST /v1/admin/import/{source}?force=` | Start an import of one source or `all` in the background (202; 409 while one runs) |
| `GET /v1/admin/import` | The running or last import: status, result, log (last 500 lines) |

Each change flushes the backend's `/resolved` cache (`DELETE /admin/cache/pokemon` with `BACKEND_ADMIN_SECRET`): the key's Pokémon and its species' default Pokémon for a per-Pokémon change, everything for a global change, a YAML import, a reset or an import that changed files. The response's `cache_flush` reports it (`ok (…)`, `skipped: …`, `failed: …`); a failed flush doesn't undo the change.

File paths include the source revision (`files/<source>/<revision>/…`, from #354), so a URL never changes meaning and can be cached forever.

## Data layout

| Path under `DATA_DIR` | Contents |
|---|---|
| `files/<source>/<revision>/<original path>` | Published images, served at `/files/...`. `<revision>` is the first 12 characters of the upstream commit SHA, or for Showdown the import date (`2026-11-30`, then `2026-11-30.2` for a second import that day). |
| `imports/<source>.json` | Current and previous revision: commit, import time, file count, size |
| `imports/<source>/<revision>.json` | Manifest: path → sha256, size (used for diffs and hard-linking) |
| `git/<source>/` | The source's sparse clone, kept so later imports download only changes |
| `mirror/showdown/` | Showdown files as last downloaded, plus `.mirror-state.json` (listed size and date, ETag, Last-Modified per file). Makes imports incremental and resumable. |
| `index.sqlite` | The index (below), rebuilt after imports, and the preferences (never touched by a rebuild); WAL mode |
| `sources.toml` | Optional overrides (below) |

## Importers

```bash
python -m app.importers import --all            # or: import pokeapi showdown
python -m app.importers import pokeapi --force  # rebuild even if up to date
                                                # (showdown: also accepts a folder that shrank >10%)
python -m app.importers status
python -m app.importers import --all --no-prune # keep old revisions this time
python -m app.importers import showdown --no-index  # don't rebuild the index afterwards
python -m app.importers prune [--dry-run]       # keep current + previous revision only
```

With `DISCORD_WEBHOOK_URL` set, every import run (CLI or admin API) posts to Discord when it starts, for each source that fails, when it finishes (green; orange with failures or an index warning) and if it crashes. A notification that can't be sent is logged as a warning and never fails the import.

| Source | Repo | Ref | Imported folders |
|---|---|---|---|
| `pokeapi` | PokeAPI/sprites | `master` | `sprites/pokemon/` minus unused 3D renders (Let's Go; Gen 8 BDSP/Legends Arceus/Sword-Shield; Gen 9 Champions/Legends Z-A; their `icons/` are kept) and `other/showdown/` (#355 mirrors Showdown itself). No `back/` folders anywhere (unused). About 5.4 GB, 52k files. |
| `pokesprite` | msikma/pokesprite | `c5aaa61` (pinned) | `pokemon-gen7x/`, `pokemon-gen8/` |
| `bamq` | bamq/pokemon-sprites | `c1958e7` (pinned) | `pokemon/` |
| `koenig` | koenigderluegner/pokemon-sprites | `main` | `apps/pokemon-sprite/sprites/` (26,576 icons) and `apps/pokemon-sprite/data.json` (species number and category per icon, read by the index) |
| `pokeapi-data` | PokeAPI/pokeapi | `master` | `data/v2/csv/pokemon_species.csv`, `pokemon.csv`, `pokemon_forms.csv` (the names the index matches files to), plus `types.csv`, `pokemon_types.csv`, `pokemon_form_types.csv`, `pokedexes.csv`, `pokemon_dex_numbers.csv` (the admin UI's type and game filters, #359). ~270 KB, no images |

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

## Index

`python -m app.index build` (run automatically after any import that changed something) maps every image in every source's current revision to **PokéAPI keys**: Pokémon names (`giratina-origin`, `indeedee-female`, `garchomp-mega-z`) and form names (`shellos-east`, `unown-b`, `xerneas-active`), from the `pokeapi-data` CSVs. Nothing is guessed: a file that can't be mapped is recorded as unmatched, with the reason and a best guess for review.

```bash
python -m app.index build                  # rebuild (also: after imports)
python -m app.index unmatched              # files with no key; exits 1 if any
python -m app.index unmatched --known      # ...plus expected extras, counted by reason
python -m app.index coverage               # species missing an icon / front / HOME / artwork
python -m app.index show garchomp-mega-z   # every file for one key, with kind, style, size and path
```

| Table | Contents |
|---|---|
| `source` | Indexed revision per source |
| `pokemon_key` | Every PokéAPI Pokémon/form name, its species, whether it's the species' default, and whether it's a Pokémon (`is_pokemon`) or only a form entry |
| `asset` | One row per image: `kind` (`icon`, `battle_front`, `home`, `artwork`, `dream_world`), `gen`, `game`, `style`, `shiny`, `female`, `bonus`, width, height, sha256. URL: `files/<source>/<revision>/<path>` |
| `asset_key` | Asset → key, `match` = `auto` or `manual` |
| `unmatched` | Assets with no key: reason, guess, `known` (expected, e.g. an egg) |
| `species`, `pokemon_type`, `form_type`, `dex_number` | Generation per species, types per Pokémon (and per form where they differ, e.g. Arceus), regional dex numbers: the admin UI's list filters (schema 3, #359). Empty until `pokeapi-data` includes the type and dex CSVs |
| `manual_key` | Hand-made assignments by source + path, kept across rebuilds (admin UI, #359) |
| `pref_rule`, `pref_pin` | Preferences (below), kept across rebuilds |

Schema version 2 (#357) adds `is_pokemon` and the preference tables. An older index is upgraded on open, but `is_pokemon` stays empty until the next build: run `python -m app.index build` once after deploying, or the lookup answers 503 asking for it.

How files are matched:
- **PokeAPI/sprites:** a number is a **Pokémon** ID (`10034` = `charizard-mega-x`) and also stands for that Pokémon's default form (`422` = `shellos` and `shellos-west`). `<number>-<form>` is a species' form (`422-east`, `201-b`, `869-ruby-cream-star-sweet`). Scarlet/Violet icons numbered above the last Pokémon ID use form IDs (`10344` = `sinistea-antique`). The folder gives kind, gen, game and style.
- **Showdown:** names are `toID(species)-toID(forme)` (`mrmime-galar`, `charizard-megax`, `indeedee-f`), compared to PokéAPI names with separators and accents removed. A bare name is Showdown's base forme, which for `maushold`, `minior` and `xerneas` isn't PokéAPI's default (aliases). CAP, Pokéstar and MissingNo. sprites are known extras.
- **PokeSprite / bamq:** slugs are PokéAPI-style; a `female/` folder means the female Pokémon when PokéAPI has one (`indeedee-female`), otherwise a female flag.
- **koenig:** style, shiny and female come from the file name (`Garchomp-Megaz-F-3DS-★`); `data.json` gives the species number (a match for another species is rejected) and marks Bonus, GO and Extra icons, which are indexed under their Pokémon as `bonus` and never as defaults. A Mega-named Switch icon (`Absol-Mega-Switch-LGPE`, `Garchomp-Megaz-Switch-SwSh`) shows the regular Pokémon with its Mega Stone, not the Mega (those games have no Mega icons), so it's a `bonus` of the regular Pokémon; the Mega's own icon is the plain name (`Garchomp-Megaz`, `Meowstic-F-Mega`).
- **Shared rules:** a female mark (`-f`) is the separate female Pokémon/form when PokéAPI has one, otherwise a `female` flag on the plain key (`garchomp-f`); a name that starts exactly one of the species' names completes to it (`pikachu-alola` → `pikachu-alola-cap`); Alcremie's 63 cream × sweet spellings are generated. Spelling differences that don't follow a rule, including typos upstream, are alias tables in `matchers.py`.

Measured on 2026-11-30 (104,388 images): 0 unmatched; 877 known extras (CAP 546, Pokéstar 149, eggs, placeholders, koenig's 3 Gen 10 species that PokéAPI doesn't have yet); every species 1–1025 has an icon, front sprite, HOME render and official artwork. A first build reads every image header (about 100 s on a Docker Desktop bind mount); later builds reuse sizes by sha256 (about 25 s there, mostly SQLite writes through the mount).

## Preferences and lookup

The chooser fills each of the 16 `SpriteUrlsFull` fields from one key's indexed files. A field is a **slot** (`artwork`, `home`, `battle_front`, `icon`) plus shiny and female: `home_female_shiny` is slot `home`, shiny, female.

Per field, in order:
1. **Pin:** an exact file (source + path) for this key and field, for one gen or every gen.
2. **Rules:** an ordered list of candidates. The first one that matches a file wins. Lists are looked up from most to least specific: the key's own rules before the global ones, a field (`icon_shiny`) before its slot (`icon`), the gen's scope (`5`, or `none` when no gen is asked) before `any`.

A candidate filters by `source` and optionally `kind` (default: the slot), `gen`, `game` and `style` (`''` matches an empty value), and can apply only `for: pokemon` (varieties) or `for: forms` (form entries). With `of: species` it searches the files of the species' default Pokémon instead of the key's own: a form that looks like its species (Mimikyu-Totem, Scatterbug's patterns, Minior's meteors) has no icon of its own, and the games use the species' icon. `same_as: non-totem` answers whatever the key's regular counterpart answers for the field, with that key's own rules: a Totem looks like its counterpart (`mimikyu-totem-busted` → `mimikyu-busted`; `marowak-totem` → `marowak-alola`, from `TOTEM_COUNTERPARTS` in `chooser.py` because the name doesn't say), and it does nothing for other keys. `distinct: true` skips a file that is a byte-for-byte copy of one of the species' default Pokémon's files: Sword/Shield reused the base icon for Urshifu-Rapid-Strike and Mimikyu-Busted, so PokéAPI's icons for them show the wrong look, and koenig's real ones are used instead. Instead it can `use` another field's answer (`icon_shiny` falls back to `game_front_shiny`). With `authoritative: true`, a source that has the key but not the wanted shiny/female variant ends the search (only the box icons' female icons are used for the Pokémon they cover, #334).

Bonus art is never chosen. When several files match, the one indexed under the fewest keys wins (`home/716-neutral.png` over `home/716.png`, which also stands for Xerneas itself). For a female Pokémon or form (`indeedee-female`), a file flagged female is its regular look, and its species' female files count too.

`preferences.yaml` is the seed and the reviewable copy: the service loads it into an empty database, and `prefs export` writes the database back out. It's seeded from the backend's sprite URL builders, plus fixes: base Unown's HOME image is `201-a.png`, and base Xerneas's is `716-active.png` (upstream `716.png` is Neutral); both from the investigation.

```bash
python -m app.lookup resolve xerneas --gen 6 --explain   # chosen files and the rule behind each
python -m app.lookup prefs export [FILE]                 # database → YAML
python -m app.lookup prefs load [FILE]                   # YAML → database (default: preferences.yaml)
python -m app.lookup snapshot [-v]                       # compare with the backend's URLs; exits 1 on a difference
```

### Snapshot check (#357 acceptance)

`tests/fixtures/resolved_snapshot.json` holds the backend's sprite URLs for 19 species × every gen and no gen, with their varieties and forms (668 responses, 10,688 fields), captured with `scripts/capture_sprite_snapshot.py`. `snapshot` maps each URL to the indexed file it names and compares it with the chooser. Measured 2026-12-01 against the full index:

| Outcome | Fields | Meaning |
|---|---|---|
| same | 9,326 | Same file; only the host differs |
| pinned | 28 | The Unown and Xerneas fixes |
| broken | 855 | The backend's URL is a 404 today. Mostly Gen 6 (it builds `omegaruby-alphasapphire/`, upstream renamed it `omega-ruby-alpha-sapphire/`, #375), plus versioned sprites guessed for forms that don't have them. The chooser returns the real file or nothing. |
| otherform | 35 | The backend's file is indexed under another form. Mostly box icons the games share (Urshifu-Rapid-Strike uses the base icon; PokéAPI's own icons for it are byte-identical), so the picture doesn't change; the chooser uses the file indexed under the key. Mimikyu-Busted, its Totem and Urshifu-Rapid-Strike change on purpose: koenig's icons for their own look instead of the base form's (`distinct`). Also male forms the box-icon map gives a female icon. |
| filled | 405 | The backend had nothing; the chooser has a file under this exact key (Unown and Vivillon forms' shiny artwork, Pikachu caps' Showdown HOME renders) |
| fallback | 20 | Ogerpon's female fields: the backend copied the regular file there; the chooser leaves them empty and the app falls back to the same regular file |
| deliberate | 19 | Listed in `snapshot.py`: Gen 9 shiny sprites of forms from Scarlet/Violet instead of Showdown, and a koenig icon instead of a battle sprite for Legends Z-A Megas |

Beyond the snapshot, every one of the index's 1,605 keys gets a real icon and shiny icon at gen 9 (none falls back to a battle sprite or nothing): box icons first, then PokéAPI's icon folders, koenig's menu icons (the only shiny icons for forms like Mimikyu-Busted and Urshifu-Rapid-Strike, and the only icons for the Legends Z-A Megas), then the species' box icon.
| differ | 0 | |

`test_real_snapshot` runs the same check in pytest when `SPRITES_SNAPSHOT_DATA_DIR` points at a data folder with a built index.

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `DATA_DIR` | `/data` | Data root inside the container. Images live in `<DATA_DIR>/files`. |
| `PUBLIC_BASE_URL` | empty | Public scheme + host, e.g. `https://sprites.poketeamdex.duckdns.org`. Public file URLs are built from this, never from the request, so they're correct behind any TLS-terminating proxy. Empty = relative `/files/…` URLs. |
| `ADMIN_SECRET` | empty | `X-Admin-Secret` for `/v1/admin`. Empty = admin endpoints disabled (403). Compose: `SPRITES_ADMIN_SECRET`. |
| `BACKEND_URL` | empty | The API whose `/resolved` cache is flushed after a change (compose: `http://api:8000`). Empty = no flush. |
| `BACKEND_ADMIN_SECRET` | empty | The API's `NOTIFY_UPDATE_SECRET`, for that flush. Empty = no flush. |
| `DISCORD_WEBHOOK_URL` | empty | Discord webhook for import notifications (started, finished, errors). Empty = none. Compose: `SPRITES_DISCORD_WEBHOOK_URL`. |
| `ADMIN_EMAILS` | empty | PokeTeamDex accounts allowed into the admin UI, comma-separated (case-insensitive). Sign-in also needs `BACKEND_URL`. Empty = UI disabled. Compose: `SPRITES_ADMIN_EMAILS`. |
| `SESSION_SECRET` | empty | Signs the admin UI's session cookie. Empty = a random key per start, so a restart signs everyone out. Compose: `SPRITES_SESSION_SECRET`. |

## Proxy-agnostic by design

The service serves its own files and builds its own public URLs. A reverse proxy (Caddy, nginx, Traefik, a tunnel, …) only needs to forward the hostname to port `8010`; nothing in the repo depends on which proxy is used. The lookup API is public and read-only; the admin API and UI authenticate in the app (`ADMIN_SECRET`, or a PokeTeamDex account in `ADMIN_EMAILS`), not in the proxy.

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
