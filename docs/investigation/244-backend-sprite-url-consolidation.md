# Investigation: Backend Sprite URL Consolidation (Self-Hosted Sprite Service)

**Issue:** [#244](https://github.com/KwasiAsante/PokeTeamDex/issues/244)  
**Branch:** `investigation/backend-sprite-url-consolidation`  
**Status:** Investigation complete, ready for implementation

---

## 0. Summary

Today, sprite URLs are **guessed**. The backend (`pokemon_resolver.py`) and its Dart mirror (`sprite_url_builder.dart`) build GitHub raw URLs from ID and suffix patterns. They patch the wrong guesses with suffix remaps, HEAD probes, 404 fallback chains and override maps. Every URL points at upstream `master` branches we don't control. #327 showed what happens when one of them deletes a folder.

**Decision:** build a **self-hosted sprite service** in this repo:

1. **Import** a full local snapshot of every image source: PokeAPI/sprites, Pokémon Showdown, PokeSprite, bamq/pokemon-sprites and koenigderluegner/pokemon-sprites. These go on a dedicated drive on the home server.
2. **Index** every file against one key per Pokémon/form (the PokéAPI name). Files that can't be matched are reported instead of guessed.
3. **Serve** the files from the sprite service itself at `sprites.<domain>`, behind whatever reverse proxy fronts the server (Caddy today).
4. **Choose** with configurable preferences: an ordered source list per scenario, plus per-Pokémon overrides. These are edited in a small admin web UI.
5. **The backend asks the sprite service** for each Pokémon's chosen sprites and returns the same `SpriteUrlsFull` the app already reads. Screens don't change.

The Flutter fallback chain (backend → Hive → PokéAPI rebuilt on the device) stays **as is**. Per-gen battle sprites stay **as is**. Work splits into 9 tasks (§6).

---

## 1. Background

| Date | Event |
|---|---|
| 2026-06 | #201 investigation: unified resolution layer. Tasks A–F shipped; Task E (#246) moved Flutter onto the backend's `/resolved`, `/varieties` and `/forms`. |
| 2026-06 | #244 filed: consolidate sprite URLs into one backend resolver. |
| 2026-10-16 | [PokeAPI/sprites#295](https://github.com/PokeAPI/sprites/pull/295) deletes `generation-viii/icons` and every icon 404s. Fixed in #327 / PR #328. |
| 2026-11 | #231 ships PokeSprite/bamq box icons from pinned SHAs via the generated `shared/pokesprite_icons.json` (#331–#335). |
| 2026-11-28 | #244 issue body updated for the #231/#327 changes. This investigation starts. |

---

## 2. Research Findings

### 2.1 What has already changed

- **Icons:** box icons come first (PokeSprite for Gen 1–8, bamq for Gen 9), then the PokéAPI icon folders scaled to match (`iconSourceOf`, #333), with shiny and female icons (#334).
- **Form ID mapping:** `/varieties` lists variety IDs from the species `varieties`, and `/forms` lists `pokemon-form` entries. The original question 1 is answered by the existing pipeline.
- **Task E coupling (original question 5):** no longer applies, because #201 is closed.

### 2.2 Where sprite URLs are still built

| Code | Callers | State |
|---|---|---|
| Backend `_build_variety_sprite_urls`, `_build_form_sprite_urls`, `_build_pokeapi_sprite_url`, `_build_showdown_sprite_url`, `_build_icon_url`, `_form_home_paths` (HEAD-probed) | `/resolved`, `/varieties`, `/forms` | Live; guesses URLs from patterns |
| `lib/services/pokemon_resolved/sprite_url_builder.dart` (~600 lines) | Fallback when the backend fails in `resolvedPokemonProvider`, `pokemonVarietiesProvider`, `pokemonFormsProvider` | Live; must match the backend exactly |
| `cosmeticFormHomeUrlOverrides`, `cosmeticFormHomeShinyUrlOverrides`, `baseFormCosmeticHomeUrls` | Detail screen (both layouts), list tile, grid card, `resolvePokedexImageUrl` | Client-only; the backend never reads them (§2.3) |
| `cosmeticFormHomeUrl()`, `pokemonHomeFemaleUrl()`, inline `home/female/{id}.png` strings | Detail screen, `resolvePokedexImageUrl` | URLs built inline on the client |
| `compactIconUrl` + `vgToSubpath` / `formatToVersionGroup` / `genToLastVg` | Pokédex "sprite" image mode | Builds versioned sprite URLs on the client |
| `PokemonDataResolver.iconFallbackUrl` | Move, ability and item "learned by / held by / has ability" lists | Used when the row has no `SpriteUrlsFull` |
| `resolveVersionedSprite` + `gameIdToVersionPath` / `genToDefaultGameId` | **Tests only** (`pokemon_data_resolver_test.dart`, `sprite_resolver_test.dart`) | Dead since Task E (#246) |
| `cosmeticSpriteStems` | **Tests only** | Dead |

### 2.3 The client override maps are mostly stale

The detail screen checks backend URLs **before** the overrides, so an override only matters when the backend has no URL:

| Override | Finding |
|---|---|
| `xerneas-active` → `home/716-neutral.png` | **Can't be reached:** the default form is dropped from the chip list (`cosmeticFormsProvider` and backend `_fetch_forms` skip `form_names[0]`). **Also wrong:** upstream HOME `716.png` is *Neutral* art, while official artwork `716.png` is *Active*, so the override points at the opposite form. Backend `/resolved` returns `home/716.png` (Neutral) for base Xerneas, whose label is "Active". The correct base HOME is `716-active.png`. |
| `mimikyu-busted` → `home/10143.png` | Redundant: backend `/varieties/778` already returns `home/10143.png` and `official-artwork/10143.png`. |
| `unown` (base) → `home/201-a.png` | **Still needed:** official artwork `201.png` is identical to `201-f.png` (form F), while HOME `201.png` is form A. |

This is the core problem: whether a file shows the right form can't be told from its name. It can only be fixed by **looking at an index of real files and choosing** (§4).

### 2.4 Per-game vs per-gen battle sprites

Since Task E, the backend serves one game per gen: Yellow, Crystal, Emerald, HeartGold/SoulSilver, Black/White. In six of the 12 Gen 1–5 game formats, teams show a sibling game's sprite (Red/Blue → Yellow, Gold/Silver → Crystal, Ruby/Sapphire and FireRed/LeafGreen → Emerald, Diamond/Pearl and Platinum → HGSS).

**Decision: keep per-gen.** The chosen game per gen has the best-looking set: Yellow over Red/Blue, Crystal is Gold/Silver plus animation, Emerald is close enough to FRLG/RS, and HGSS to DP/Pt. The dead per-game code gets deleted (Task 9). The preference config (§4.4) can still pick a specific game per gen later if wanted.

### 2.5 The Dart mirror

`withBackendFallback` runs the device-side rebuild only when (1) the backend call fails, (2) there's no Hive copy within 7 days plus 24h grace, and (3) the device **is online**. It is the fallback for a backend outage.

**Decision: keep full parity.** This chain keeps the app fully working while the server is down. Slimming it would undo that work.

Consequence for this design: while the home server is down, the sprite service is down too. The device-side rebuild keeps building **upstream GitHub URLs** and ignores preferences until the server is back. That is acceptable.

### 2.6 Sources

| Source | What | How to import | Size | Licence |
|---|---|---|---|---|
| [PokeAPI/sprites](https://github.com/PokeAPI/sprites) | Front/back/shiny/female sprites per game, HOME, official artwork, icons | `git clone --filter=blob:none --sparse` of a pinned SHA (the repo is ~26 GB with history) | Folders we use: `other/home` 388 MB (3,258 files), `other/official-artwork` 474 MB (3,471), `versions/generation-i…v` ~412 MB, root front/shiny/female a few MB. Gen 7/8 `versions` ~10 GB (3D renders), skipped by default. **Measured in #354 (real import):** the default import is 5.4 GB (52,477 files). It keeps Gen 7 Ultra Sun/Ultra Moon and Gen 9 Scarlet/Violet, which the backend uses (Scarlet/Violet front 1.7 GB, shiny 1.8 GB), plus every `icons/` folder, and skips every `back/` folder (unused; Scarlet/Violet's alone is 3.4 GB). It skips Let's Go (1.7 GB), the Gen 8 game folders (8.2 GB), Gen 9 Champions/Legends Z-A (8.8 GB or more; GitHub truncated that listing) and `other/showdown` (609 MB, covered by #355) | Code CC0; art © Nintendo/Game Freak |
| Pokémon Showdown (`play.pokemonshowdown.com/sprites`) | `gen1–gen5` (+ `-shiny`), `gen5ani`, `ani`, `dex`, `home`, item/type icons | Walk each known folder's file listing (e.g. `gen5/` lists 1,673 PNGs). The folder list is in config: the root listing does show folders (63 of them, checked in #355), but most are unused (back sprites, per-game variants, trainers, AFD). Rate-limit and send ETags. `smogon/sprites` is the build source, not the published files, so it isn't used. | **Measured in #355:** the default 18 folders (`gen1`, `gen2`–`gen5` ± `-shiny`, `gen6`, `gen5ani`/`ani`/`dex`/`home` ± `-shiny`) are 19,069 files, about 540 MB, of which `ani` + `ani-shiny` are 320 MB. There is no `gen1-shiny` or `gen6-shiny` | Art © Nintendo; be a polite client |
| [msikma/pokesprite](https://github.com/msikma/pokesprite) | Gen 1–8 box icons on a 68×56 canvas, shiny/female | Git, already pinned at `c5aaa61` | ~2 MB | MIT code; art © Nintendo |
| [bamq/pokemon-sprites](https://github.com/bamq/pokemon-sprites) | Gen 9 box icons in PokeSprite style | Git, already pinned at `c1958e7` | Small | **No licence** (Version Delta art) |
| [koenigderluegner/pokemon-sprites](https://github.com/koenigderluegner/pokemon-sprites) ([site](https://koenig.gg/pokemon-sprites/)) | **26,576** menu icons in `apps/pokemon-sprite/sprites/`: default, `-3DS` and `-Switch-*` styles, `-★` shiny, `-F` female, Megas **including Legends Z-A** (`Garchomp-Megaz`). ~18,000 are `-Bonus-*` (Café, Pokkén, anime) | Git | 42.5 MB | **No licence**; includes `NDVD.zip` (Version Delta) |

koenig fills the last icon gap left by #231 (the Z-A Megas). Its file names use display-style names (`Pikachu-Alolacap`), so the importer needs a name map. `-Bonus-*` files are indexed as cosmetic extras, never as defaults.

### 2.7 Hosting options considered

| Option | Verdict |
|---|---|
| **Home server, files served by the sprite service** | ✅ **Chosen.** 900 Mbps upload and 2 ms latency is plenty; the main drive has ~460 GB free, and the data folder is one setting so it can move drives later. The existing reverse proxy (Caddy) just forwards a hostname, as it does for the API. |
| Cloudflare proxy / R2 | Not needed. Would only add caching and IP hiding; the IP is already public through duckdns. |
| Firebase Hosting | Spark plan transfer is listed at 360 MB/day, too small for artwork browsing. |
| jsDelivr pinned to a SHA | GitHub packages over 50 MB aren't supported. |
| Pin `raw.githubusercontent.com` SHAs only | Stops upstream breakage, but no CORS fix for Showdown, no index, and no preferences. |

### 2.8 Side findings (separate from this plan)

- **Navigation URLs are `http://`:** `/resolved` and `/varieties` return `moves_url`, `smogon_url`, `varieties_url`, `forms_url`, `flavor_text_url` and `resolved_url` as `http://poketeamdex.duckdns.org/…`. `_base_url(request)` builds them from the scheme uvicorn sees, and Caddy talks to uvicorn over plain HTTP. Uvicorn only trusts Caddy's `X-Forwarded-Proto: https` header from addresses in `--forwarded-allow-ips` (default `127.0.0.1`), and Caddy connects from another address. **No user impact today:** Flutter parses these fields but never follows them. It would matter if a client followed one (the web build blocks `http` requests from an `https` page) and for the sprite service, which builds public file URLs. **Fix (Task 1, #353):** a `PUBLIC_BASE_URL` setting in both services. URLs are built from config, not from the request, so no proxy-specific trust setting (`--forwarded-allow-ips`) is needed and nothing depends on which proxy is used.
- **Lookup by species name fails for some species:** `/pokemon/varieties/mimikyu` returns 404 (the default variety is `mimikyu-disguised`), while the ID `778` works. Flutter uses IDs, so nothing in the app is broken. Worth a separate `bug` issue.

---

## 3. Investigation Questions Answered

**1. Can the backend use the override maps as they are?**  
Not as a long-term design. Two of the three entries are dead or wrong (§2.3), and the pattern doesn't scale. They become **per-Pokémon preferences** in the sprite service (pick a specific file for a Pokémon/form and kind). Unown's base HOME and Xerneas's base HOME (`716-active.png`) are recorded as the first two preferences. After that, every client read of these maps is deleted.

**2. Per-game battle sprites?**  
Keep per-gen (§2.4). Delete `resolveVersionedSprite`, `gameIdToVersionPath`, `genToDefaultGameId` and `cosmeticSpriteStems`, plus their tests.

**3. Pokédex sprite mode (`compactIconUrl`)?**  
The sprite service indexes every versioned sprite, so `/resolved` can return the chosen battle sprite for the Pokédex filter's gen. The Pokédex sprite mode then reads `SpriteUrlsFull` like every other screen, and `compactIconUrl`, `vgToSubpath`, `formatToVersionGroup` (for sprites) and `genToLastVg` are removed from the client. Task 8.

**4. Keep or slim the Dart mirror?**  
Keep full parity (§2.5). It keeps building upstream URLs as the fallback while the server is down.

**5. Pin or self-host PokeAPI/sprites?**  
Self-host every source (§2.7). Each import records the source revision (git SHA or listing date), so nothing changes unless you re-import.

**6. Cache rollout?**  
Changing preferences or re-importing flushes the backend `/resolved` cache: all of it after an import or a global rule change, one Pokémon after a per-Pokémon change. Devices get fresh URLs when their Hive copy expires (7 days plus 24h). Old URLs keep working meanwhile because the upstream GitHub URLs still exist.

---

## 4. Design

### 4.1 Repo and runtime layout

**Same repo, separate service.** One branch and one PR per feature (CLAUDE.md), and name-mapping code shared with the backend through `shared/`. The service runs in its own container, so heavy imports never run in the API process and the two restart independently.

```
sprites/                       # new top-level service (FastAPI, Python 3, same tooling as backend/)
  app/
    importers/                 # one module per source: pokeapi.py, showdown.py, pokesprite.py, bamq.py, koenig.py
    index/                     # SQLite schema, matcher, unmatched report
    api/                       # lookup + admin endpoints
    ui/                        # Jinja2 + HTMX admin pages
  Dockerfile
  README.md
```

```
Internet ── reverse proxy (any: Caddy today) ──┬── poketeamdex.<domain>  → :8000  api (existing backend)
                                               └── sprites.<domain>      → :8010  sprites
                                                     ├── /files/*   public, CORS, immutable cache (served by the app)
                                                     └── /v1/admin  app-level auth (later tasks)
backend ── http://sprites:8010/v1/... (same compose project network)
```

**Proxy-agnostic (decided during #353):** the sprite service serves its own files and headers, authenticates its own admin endpoints, and builds public URLs from `PUBLIC_BASE_URL`, exactly like the API needs nothing proxy-specific. The proxy only forwards a hostname to port 8010, so swapping Caddy for nginx, Traefik or a tunnel, or running it outside Docker, changes nothing in the repo. Serving files from Python is slower per request than a proxy's file server, which doesn't matter at this scale (a few users, every device caches each image once); a proxy can still serve the folder directly later with no code change.

- **Files:** `<SPRITES_DATA_DIR>/files/<source>/<revision>/<original path>`, mounted at `/data` in the container. `SPRITES_DATA_DIR` defaults to `./sprites-data` on the main drive and can point at another drive later. The revision in the path means cached URLs never change meaning, so the service sends `Cache-Control: public, max-age=31536000, immutable` and `Access-Control-Allow-Origin: *` (needed by the web build).
- **Index:** `<SPRITES_DATA_DIR>/index.sqlite`. Rebuilt on import, small writes from the admin UI. Picked up by the existing backup stack.
- **Domain:** `sprites.poketeamdex.duckdns.org` until a user-owned domain exists; `SPRITES_PUBLIC_BASE_URL` is config.

### 4.2 Index model

| Table | Columns |
|---|---|
| `source` | `id` (`pokeapi`, `showdown`, `pokesprite`, `bamq`, `koenig`), `revision`, `imported_at`, `file_count` |
| `asset` | `id`, `source_id`, `path`, `kind` (`icon`, `battle_front`, `battle_back`, `home`, `artwork`, …), `gen`, `game`, `style` (`3ds`, `switch-swsh`, `animated`, …), `shiny`, `female`, `bonus`, `width`, `height`, `sha256` |
| `asset_key` | `asset_id` → `pokemon_key` (PokéAPI Pokémon or form name, e.g. `xerneas-active`, `shellos-east`), `match` (`auto`/`manual`) |
| `unmatched` | Files an importer could not map, with its best guess |
| `preference_rule` | `scenario` (kind + gen/shiny/female filters), ordered `sources`/`styles`, optional `pokemon_key` for per-Pokémon overrides, optional pinned `asset_id` |

The matching key is **the PokéAPI name** (the same key the icon map uses since #231). Name translations already in the repo are reused: `psFormExceptions`/`_to_showdown_name` (Showdown), `build_icon_map.py` (PokeSprite/bamq), and a new koenig translation table. Width, height and hash are recorded so the UI can flag duplicates and odd canvases (the #231 scale problem).

**Built in #356:**
- **Name data:** PokéAPI's own CSVs (`pokemon_species`, `pokemon`, `pokemon_forms`), imported as a sixth git source, `pokeapi-data`. Builds don't call the API and can be repeated exactly. The CSVs matched the live API on 2026-11-30, Z-A Megas included.
- **Matching:** one resolver handles every source's naming. It reduces a name to species plus form words, then applies the per-source alias tables (§2.6's quirks plus typos upstream).
- **Showdown base formes:** a bare Showdown name is the species' base forme. For `maushold`, `minior` and `xerneas` that differs from PokéAPI's default form (`xerneas` = Active, the §2.3 confusion again).
- **Cosmetic extras:** koenig's Bonus, GO and Extra icons are indexed under their Pokémon with `bonus` set, never as a default.
- **Manual matches:** stored in their own table, `manual_key`, keyed by source and path, so they survive rebuilds.
- **Result:** 104,388 images, 0 unmatched, 877 known extras (CAP, Pokéstar, eggs, placeholders). Every species 1–1025 has an icon, a front sprite, a HOME render and official artwork.

### 4.3 Lookup API (internal)

- `GET /v1/pokemon/{key}/assets` returns **every** asset for a Pokémon/form, grouped by source and kind (used by the admin UI and for debugging).
- `GET /v1/pokemon/{key}/resolved?gen=` returns the **chosen** asset per `SpriteUrlsFull` field after applying preferences. The backend uses this.
- Batch form: `POST /v1/resolve` with many keys, so `/varieties` and `/forms` take one call instead of N.
- `POST /v1/admin/import/{source}`, `GET /v1/admin/unmatched`, `PUT /v1/admin/preferences/...`, `GET/PUT /v1/admin/preferences/export` (YAML). All admin endpoints need auth.

### 4.4 Preferences

- **Global rules per scenario**, e.g. `icon` → pokesprite → bamq → pokeapi → koenig (default style; its Mega-named `Switch-*` icons are the regular Pokémon holding a Mega Stone, found in #357); `battle_front gen=2` → pokeapi `crystal/animated` → showdown `gen2`; `home` → pokeapi `home`.
- **Per-Pokémon overrides:** pin an exact asset (Unown base HOME → `home/201-a.png`) or reorder sources for one Pokémon.
- **Source of truth is the SQLite index**, so the UI can edit it. A YAML export goes into the repo at `sprites/preferences.yaml` as a reviewable, restorable snapshot. The first seed comes from the current backend behaviour, so switching over changes no sprites except deliberate fixes.
- Saving a preference calls the backend's existing `DELETE /admin/cache/pokemon` (`?ids=` for the affected species/variety IDs, `?all=true` for a global rule), authenticated with the `X-Admin-Secret` header, so changes show up right away.

**Built in #357 (first PR: lookup and preferences):**
- **Lookup API is public and read-only:** the proxy forwards the whole hostname, and the lookups only return URLs of files `/files` already serves. Admin endpoints will need the secret.
- **Rules target a slot or one field:** `icon_shiny` and `icon_female` need different lists from `icon`. Candidates can also `use` another field (`icon_shiny` → `game_front_shiny`), be `authoritative` (the box icons' female icons only, #334), or apply only to Pokémon or only to form entries (Gen 8: PokéAPI's sprite for Pokémon, Showdown's for forms), or search the species' default Pokémon's files (`of: species`: forms that look like their species, such as Totems, Scatterbug's patterns and Minior's meteors, have no icon of their own), or take a Totem's regular counterpart's answer (`same_as: non-totem`, so Mimikyu-Totem-Busted follows Mimikyu-Busted's rules).
- **Icons copied from the base form are skipped** (`distinct: true` on PokéAPI's icon folders): Sword/Shield reused the base icon for 14 forms whose look differs or nearly matches (Urshifu-Rapid-Strike, Mimikyu-Busted, Mega Meowstic-F showed plain Meowstic). They get koenig's icon, or the species' box icon when the form looks the same (Minior's meteors).
- **Snapshot:** the backend's URLs for 19 species × every gen (10,688 fields), captured from a local backend with the cache emptied before each request. 0 unexplained differences. 855 of the backend's URLs are 404s today, mostly Gen 6: PokéAPI renamed `omegaruby-alphasapphire` to `omega-ruby-alpha-sapphire` and the builders still use the old name (#375). 41 name a file indexed under another form, mostly shared box icons (Mimikyu-Busted and Urshifu-Rapid-Strike use the base icon in the games too), so the picture is the same.
- **Backend cache bug found:** `/resolved` stores "no gen" and gen 9 in one cache row, though their `game_front` differs, so whichever is asked first decides both (#376).
- **Unown HOME:** `home/201.png` and `home/201-a.png` turned out to be the same file (form A), so that pin changes no picture.

**Built in #357 (second PR: admin API):**
- **Own secret:** `/v1/admin` checks `X-Admin-Secret` against `ADMIN_SECRET` (compose: `SPRITES_ADMIN_SECRET`), separate from the backend's `NOTIFY_UPDATE_SECRET`, which the service only uses to flush the backend cache. No secret = admin disabled.
- **Imports run in the background:** `POST /v1/admin/import/{source}` returns 202; `GET /v1/admin/import` shows status, result and log. One at a time (409 otherwise). The CLI and the API share one import runner.
- **Cache flush:** per-Pokémon changes evict the key's Pokémon and its species' default Pokémon (the backend caches a species with its varieties and forms); global changes, YAML imports and imports that changed files evict everything.
- **Discord notifications (optional):** with `DISCORD_WEBHOOK_URL` set, the shared import runner posts when a run starts, for each failed source, when it finishes and if it crashes, so CLI (cron) and admin-API imports both report.

### 4.5 Admin UI

Server-rendered pages (Jinja2 + HTMX) in the sprite-service container. No separate frontend build, and every action goes through the same API.

| Page | Purpose |
|---|---|
| Pokémon browser | For one Pokémon/form, every candidate per scenario side by side, grouped by source. Click to pin. |
| Global preferences | Drag to reorder source and style priority per scenario. |
| Unmatched queue | Assign files to a Pokémon/form, or ignore them. |
| Imports | Revision, last run and diff (added/removed/changed) per source. Trigger a re-import. |

Protected by app-level auth (an admin secret, like the API's `X-Admin-Secret`), not by the proxy. The backend's JWT with an admin flag is an option later.

**Built in #359 (first PR: sign-in and Pokémon browser):**
- **Sign-in with PokeTeamDex accounts:** the service checks email and password with the backend's `/auth/login` and `/auth/me`, then admits emails in `ADMIN_EMAILS`. No backend change (no admin flag on users). The session is a signed cookie holding only the email, re-checked against the list on every request.
- **Pages only read; changes go through the admin API:** the page's script calls `/v1/admin` with the session cookie and an `X-Admin-UI` header, which the admin API now accepts besides `X-Admin-Secret`. Cross-site requests can't add the header, so the cookie can't be used for CSRF.
- **Pokémon browser:** per field, the chosen file and the rule or pin behind it, and every candidate grouped by source; click to pin for every gen or one. Since #358 the API asks the sprite service on each request, so a pin shows in the app on its next request.
- **Pokémon list:** every Pokémon in dex order with the app Pokédex's filters (generation, game, type; dex number or name), from PokéAPI's type and dex CSVs added to `pokeapi-data` (index schema 3). Brilliant Diamond / Shining Pearl uses `original-sinnoh`: the app's `updated-sinnoh` doesn't exist in PokéAPI.
- **Navigation:** a forms bar on each Pokémon page (every Pokémon and form of the species), a contents panel for its fields, and a Pins page listing every pin.
- **Split into three PRs:** this one; global defaults (a Defaults page per Pokédex/gen and field: pick a source and style, which goes to the top of that field's list with the current rules kept as fallbacks; the full drag + form editor behind an Advanced link); the unmatched queue and imports pages with their new API endpoints.

### 4.6 Backend and Flutter integration

- New backend setting `SPRITE_SERVICE_URL`. When set, `/resolved`, `/varieties` and `/forms` fill `SpriteUrlsFull` from the sprite service. When unset or unreachable, they use today's builders (and log it), so rollout can be turned off at any time.
- `SpriteUrlsFull` keeps its shape. No Flutter model change, and no Drift or schema migration.
- Flutter image widgets that walk a list of URLs (`FallbackNetworkImage`) add the upstream GitHub URL after the self-hosted one when they differ, so a broken self-hosted file still falls through.
- The Dart mirror is unchanged and still builds upstream URLs (§2.5).

**Built in #358:**
- **Per response, not cached:** the sprite URLs are swapped in on every response instead of being stored in the 7-day `/resolved` cache, which keeps the URLs the backend builds itself.
  - One `POST /v1/resolve` per response covers the Pokémon, its varieties and its forms, with the request's own gen. No gen and gen 9 share a cache row but not their sprites.
  - Preference changes and imports show up on the next request, and rollout needs no cache flush. This supersedes §3 Q6's flush, though #357's flush still runs and is harmless.
- **Outages:** stopping the `sprites` container switches the next response to upstream URLs. The client waits at most 2 s, then skips the service for 30 s; both the failure and the recovery are logged once.
- **Upstream copy:** in Flutter, a self-hosted `/files/<source>/<revision>/<path>` URL maps to the same file at the same commit on GitHub (raw.githubusercontent accepts the 12-character revision), or to the file on Showdown.
- **Widgets:** `FallbackNetworkImage` adds the upstream copy after every self-hosted URL. The Pokémon image widgets that bypassed it now go through it too: `PokemonSprite`, the detail screen's form and variety images, the cosmetic form header, the form picker and the placeholder screen.
- **Host down:** after one failed self-hosted image, upstream copies go first for 60 s, so a full server outage doesn't cost a connect timeout per image.
- **Icon scale:** `iconSourceOf` recognises the self-hosted box-icon paths. koenig's menu icons, which the chooser uses for Legends Z-A Megas and a few forms, are a box icon on a 68×68 canvas with 12 padding rows on top. All 6,861 non-bonus koenig icons were checked; the rows are dropped, and they're drawn exactly like box icons.

---

## 5. Risks

| Risk | Mitigation |
|---|---|
| Server down means sprites down | The Dart fallback builds upstream URLs; Hive keeps recent backend responses; image widgets fall through to upstream. |
| Matching misses or mismatches files | Importers never guess silently: the unmatched queue plus per-file `match` provenance. Tests cover a variety (Giratina-Origin), a form-entry cosmetic (Shellos-East), a female form (Indeedee-F), a Mega, a Z-A Mega and a Gen 9 species (CLAUDE.md form-test rule). |
| Showdown changes its folder listing | That importer fails loudly; the existing snapshot keeps serving. |
| Copyright exposure (re-serving Nintendo art; bamq/koenig unlicensed) | Fan-project norm, but more exposure than hotlinking. Credits in About (extend #335). Any source can be removed by deleting its folder and re-resolving. |
| Disk growth from keeping old revisions | Keep the current and previous revision per source; a prune command for older ones. |
| Admin UI exposed | Behind auth; lookup API on the internal network only. |
| Preferences in SQLite are lost | Daily backup plus a YAML export committed to the repo. |

---

## 6. Implementation Plan

Each task can ship on its own and becomes a sub-issue of #244 after this PR merges. Labels: `enhancement` (+ `web` where noted).

### Task 1: Sprite service skeleton and static file serving
- `sprites/` FastAPI app serving `/files/*` itself (CORS + immutable cache headers), `/health`, Dockerfile, `sprites/README.md`, CI workflow (`deploy-sprites.yml`: tests, then image build).
- `docker-compose.prod.yml`: `sprites` service on port 8010, data folder via `SPRITES_DATA_DIR`, same compose project as `api`.
- `PUBLIC_BASE_URL` setting in both services, so public URLs are `https://` behind any proxy (§2.8).
- `backend/SETUP.md`: install steps plus a generic "forward the hostname to port 8010" proxy note with a Caddy example. No proxy config in the repo.
- **Acceptance:** a test file served from `sprites.<domain>/files/...` over HTTPS loads in the web build.

### Task 2: Importers for PokeAPI/sprites, PokeSprite, bamq and koenig (git sources)
- Sparse, history-free clone at a pinned or latest revision, copied into `files/<source>/<revision>/`. Configurable include/exclude folders. PokeAPI's default skips the unused 3D render folders but keeps Gen 7 USUM and Gen 9 Scarlet/Violet (decided in #354, see §2.6).
- Records revision and file count; prints a diff against the previous revision.
- **Acceptance:** all four sources imported on the server; re-running without upstream changes does nothing.

### Task 3: Showdown importer
- Walks the configured folders' file listings with rate limiting, ETag/Last-Modified, and resume support.
- **Acceptance:** `gen1–gen5` (+ shiny), `gen5ani`, `dex`, `home` mirrored, and file counts match the listings.

### Task 4: Index and matcher
- SQLite schema (§4.2), matchers per source reusing `psFormExceptions` / `build_icon_map.py` logic, a koenig name table, and the unmatched report.
- **Acceptance:** every species 1–1025 has an icon, front, HOME and artwork entry (or a documented gap); the unmatched list is reviewed and holds only known extras (koenig `-Bonus-*`, etc.).

### Task 5: Lookup API and preferences
- `/v1/pokemon/{key}/assets`, `/v1/pokemon/{key}/resolved`, `POST /v1/resolve`, admin preference endpoints, YAML export/import.
- Seed `sprites/preferences.yaml` from current backend behaviour, plus the Unown and Xerneas fixes (§2.3).
- **Acceptance:** for a fixed set of Pokémon/forms, the resolved output equals today's `/resolved` sprite URLs apart from the host and the deliberate fixes (snapshot test).

### Task 6: Backend uses the sprite service
- `SPRITE_SERVICE_URL` setting; `/resolved`, `/varieties` and `/forms` call the batch resolve, falling back to today's builders when unset or unreachable.
- Cache flush on deploy; preference changes flush via the admin hook.
- Update `backend/README.md` and `lib/services/README.md`.
- **Acceptance:** with the service on, the app shows self-hosted URLs everywhere; stopping the `sprites` container falls back cleanly with no broken images.

### Task 7: Admin web UI
- Pokémon browser, global preferences, unmatched queue and imports pages (§4.5).
- **Acceptance:** pinning a different icon for one Pokémon in the UI shows up in the app after a refresh.

### Task 8: Move client sprite logic to the backend
- `/resolved?gen=` gives the Pokédex sprite-mode sprite. Remove `compactIconUrl` and its registry maps from the client.
- Remove `cosmeticFormHomeUrlOverrides`, `cosmeticFormHomeShinyUrlOverrides`, `baseFormCosmeticHomeUrls` and the inline HOME URL builders from the detail screen, list tile, grid card and `resolvePokedexImageUrl`. The backend's `SpriteUrlsFull` is now the only source.
- Remove the maps from `shared/pokemon_registry.json` once both sides stop reading them.
- **Acceptance:** Unown, Xerneas, Shellos-East, Indeedee-F and Mimikyu-Busted headers and list cards show the correct art; tests cover a variety form and a form-entry cosmetic.

### Task 9: Delete dead client sprite code
- `resolveVersionedSprite`, `gameIdToVersionPath`, `genToDefaultGameId`, `cosmeticSpriteStems` and their tests (`pokemon_data_resolver_test.dart`, `sprite_resolver_test.dart`, the related `form_data_test.dart` / `pokemon_data_registry_test.dart` groups).
- Can ship any time, independently of Tasks 1–8.

**Suggested order:** 9 (any time) → 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8.

**Out of scope:** item, type and ribbon images (the same service can take them later as new sources); the species-name 404 (§2.8, separate bug).
