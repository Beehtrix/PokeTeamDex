# Backend Setup Guide

## Architecture

| Environment | API Host | Database |
|---|---|---|
| Local dev | Docker Compose (`localhost:8000`) | `postgres:16` container (`docker-compose.yml`) |
| Production | Self-hosted server, Docker Compose (`https://poketeamdex.duckdns.org`) | [Neon](https://neon.com) (Postgres 18, AWS `us-east-1`, free plan) |

The API and the database are independent. The production compose stack runs the API
container and the [sprite service](#sprite-service) container; the API reaches Neon over the
internet via `DATABASE_URL`. See
[`docs/investigation/311-supabase-vs-alternatives-vs-local.md`](../docs/investigation/311-supabase-vs-alternatives-vs-local.md)
for why Neon was chosen (migrated from Supabase on 2026-11-25).

---

## Local Development

Requires: [Docker Desktop](https://www.docker.com/products/docker-desktop/)

```bash
cd backend
docker compose up          # API + local Postgres; start.sh runs migrations automatically
open http://localhost:8000/docs
```

To stop: `docker compose down`
To wipe the database and start clean: `docker compose down -v`

---

## Production

### Deploying

`.github/workflows/deploy-backend.yml` builds and pushes
`ghcr.io/kwasiasante/poketeamdex-backend:latest` on every push to `main` that touches
`backend/**`. On the server:

```bash
cd ~/docker/services/poketeamdex
docker compose pull && docker compose down && docker compose up -d
docker compose logs -f --tail=50
```

`start.sh` runs `alembic upgrade head` on every container start, so migrations never need
to be run by hand.

**`PUBLIC_BASE_URL`** (in the env file): set it to `https://poketeamdex.duckdns.org`. The
reverse proxy talks to the API over plain http, so without it the `/pokemon` navigation URLs
(`moves_url`, `varieties_url`, `resolved_url`, …) come out as `http://`. Those URLs are stored
in the 7-day `/resolved` cache, so after first setting or changing it, flush the cache once:

```bash
curl -X DELETE "https://poketeamdex.duckdns.org/admin/cache/pokemon?all=true" \
  -H "X-Admin-Secret: $NOTIFY_UPDATE_SECRET"
```

### Environment file

On the server the env file is `~/docker/services/poketeamdex/.env`. The repo's
`docker-compose.prod.yml` and `.env.prod.example` use the name `.env.prod`. The contents
are the same; only the file name differs. It is gitignored. Never commit it.

### Neon connection string

Neon dashboard → **Connect** → turn **Connection pooling off** (direct endpoint, no
`-pooler` in the host). Neon gives:

```
postgresql://neondb_owner:PASS@ep-xxx.c-11.us-east-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require
```

The app needs **two edits**:

```
postgresql+asyncpg://neondb_owner:PASS@ep-xxx.c-11.us-east-1.aws.neon.tech/neondb?ssl=require
```

| Edit | Why |
|---|---|
| `postgresql://` → `postgresql+asyncpg://` | Otherwise SQLAlchemy loads psycopg2 (not installed): `No module named 'psycopg2'` |
| `?sslmode=…&channel_binding=…` → `?ssl=require` | asyncpg's `connect()` only accepts `ssl`: `connect() got an unexpected keyword argument 'sslmode'` |

To convert one automatically:

```bash
echo "$NEON" | sed -E 's#^postgresql://#postgresql+asyncpg://#; s#\?.*#?ssl=require#'
```

> **The reverse applies to Postgres CLI tools** (`psql`, `pg_dump`, `pg_restore`): they
> need plain `postgresql://…?sslmode=require` and reject `?ssl=require`
> (`invalid URI query parameter: "ssl"`).

Use the **direct** endpoint for the app, migrations, and `pg_dump`/`pg_restore`. Neon
suspends compute after 5 minutes idle; the engine sets `pool_pre_ping=True`
(`app/database.py`) so the first request after an idle period doesn't fail on a dead
connection. The first query after a suspend takes slightly longer while compute resumes.

### Checking the database from a laptop

Alembic loads the app's settings, which require `SECRET_KEY` even though migrations don't
use it:

```bash
cd backend
SECRET_KEY=dummy DATABASE_URL='<asyncpg direct string>' alembic current   # prints current revision
alembic heads                                                              # latest revision in the repo
```

### Free plan limits to watch

1 GB storage per project, 100 CU-hours/month, scale-to-zero after 5 min (cannot be
disabled), 6 hours of point-in-time restore history.
Source: [Neon — Plans](https://neon.com/docs/introduction/plans).

---

## Dump / restore

Use the `postgres:18` Docker image so client tools match Neon's major version (a local
Homebrew `pg_dump` may be older). Run from any directory; the dump lands in `$PWD`.

```bash
# Dump (only the app's tables)
docker run --rm -v "$PWD":/dump postgres:18 \
  pg_dump -Fc -v -n public --no-owner --no-acl -d "$SOURCE" -f /dump/db.dump

# Restore
docker run --rm -v "$PWD":/dump postgres:18 \
  pg_restore -v --no-owner --no-acl -d "$TARGET" /dump/db.dump
```

`schema "public" already exists` during restore is expected and harmless. To wipe a target
before restoring: `DROP SCHEMA public CASCADE; CREATE SCHEMA public;`.

Verify by comparing exact row counts on both sides:

```bash
Q="SELECT table_name, (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM public.%I', table_name), false, true, '')))[1]::text::int FROM information_schema.tables WHERE table_schema='public' ORDER BY 1;"
docker run --rm postgres:18 psql -At -d "$SOURCE" -c "$Q" > a.txt
docker run --rm postgres:18 psql -At -d "$TARGET" -c "$Q" > b.txt
diff a.txt b.txt && echo MATCH
```

Delete dump files afterwards; they contain all user data.

---

## Backups (local Postgres copy of Neon)

Neon's free plan keeps only 6 hours of restore history, so `backend/backup/` runs a daily
off-Neon backup on the server (#323). It is a **backup target only**: the API never reads
from or writes to it.

| Container | Purpose |
|---|---|
| `poketeamdex_backup_db` | `postgres:18` holding the latest restored copy. No published port. |
| `poketeamdex_backup_runner` | Once at start, then daily at `BACKUP_HOUR_UTC`: `pg_dump` from Neon → restore into `backup-db` → exact per-table row-count check against Neon → keep newest `KEEP_DUMPS` files in `./dumps`. Retries once after 60s on any failure. |

### Install (server)

The runner image is built by `.github/workflows/deploy-backup.yml` and pushed to
`ghcr.io/kwasiasante/poketeamdex-backup:latest` whenever `backend/backup/**` changes on
`main`. The server only needs two files:

```bash
mkdir -p ~/docker/services/poketeamdex-backup && cd ~/docker/services/poketeamdex-backup
# copy backend/backup/docker-compose.yml and backend/backup/.env.example here (once)
cp .env.example .env && chmod 600 .env   # SOURCE_URL in plain postgresql://…?sslmode=require form
docker compose pull && docker compose up -d
docker compose logs -f backup-runner     # expect "backup succeeded … tables=[…]"
```

**Updating** (after a change to `backup.sh` merges and the workflow finishes):
`docker compose pull && docker compose up -d`. Re-copy `docker-compose.yml` only if it
changed.

**Testing a branch before merging:** any push to a branch that touches `backend/backup/`
builds an image tagged with the branch name (`/` → `-`). Set `BACKUP_IMAGE_TAG=<branch-with-dashes>` in
`.env` and `docker compose pull && docker compose up -d`.

### Checking it

```bash
docker ps --filter name=poketeamdex_backup_runner   # STATUS shows (unhealthy) if no success in 26h
ls -lh dumps/
docker exec poketeamdex_backup_db psql -U backup poketeamdex -c 'SELECT count(*) FROM teams;'
```

### Loki (optional)

Failures always appear in `docker compose logs`. To also push them to Loki, the runner must
be on the same Docker network as Loki. Find the API's networks and its Loki URL:

```bash
docker inspect poketeamdex_api --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}'
grep LOKI_URL ~/docker/services/poketeamdex/.env
```

Set `LOKI_URL` in the backup `.env` to that value, and add `docker-compose.override.yml`
next to the backup compose file (Compose loads it automatically):

```yaml
services:
  backup-runner:
    networks: [default, loki]
networks:
  loki:
    external: true
    name: <network name from docker inspect>
```

Log lines use `app="poketeamdex_backup"`. Query failures with
`{app="poketeamdex_backup", level="ERROR"}`.

### Restoring

**Stop the runner first** so a scheduled run can't overwrite `backup-db` while you work:
`docker compose stop backup-runner`.

**Option 1: restore into a new Neon project (preferred; keeps the normal architecture).**
Create a Neon project (Postgres 18, `us-east-1`), then:

```bash
cd ~/docker/services/poketeamdex-backup
NEW='postgresql://neondb_owner:PASS@ep-new….neon.tech/neondb?sslmode=require'
docker run --rm -v "$PWD/dumps":/dump postgres:18 \
  pg_restore -v --no-owner --no-acl -d "$NEW" /dump/$(ls -t dumps | grep '\.dump$' | head -1)
```

Then update the API's `DATABASE_URL` (asyncpg form; see above) and `docker compose up -d`
in the API directory. Update `SOURCE_URL` in the backup `.env` before restarting the runner.

**Option 2: emergency, point the API at the local copy.** Only use this if Neon is
unavailable and you can't wait. Data is as of the last successful backup.

```bash
cd ~/docker/services/poketeamdex
cp .env .env.neon.bak
# Edit .env (no SSL inside the Docker network):
# DATABASE_URL=postgresql+asyncpg://backup:<BACKUP_DB_PASSWORD>@backup-db:5432/poketeamdex
docker compose up -d                                                  # recreates the API container
docker network connect poketeamdex-backup_default poketeamdex_api     # join the backup network
docker restart poketeamdex_api                                        # start.sh can now reach backup-db
docker logs -f --tail=50 poketeamdex_api
```

Writes made in this mode only exist locally. To return to Neon, dump `backup-db` from inside
its network and restore it into Neon:

```bash
cd ~/docker/services/poketeamdex-backup
docker run --rm --network poketeamdex-backup_default -v "$PWD/dumps":/dump postgres:18 \
  pg_dump -Fc -n public --no-owner --no-acl -d "postgresql://backup:<BACKUP_DB_PASSWORD>@backup-db:5432/poketeamdex" -f /dump/failback.dump
# then restore /dump/failback.dump into Neon (wipe its public schema first), restore .env.neon.bak, docker compose up -d
```

---

## Sprite service

Self-hosted Pokémon images (#244). Code and configuration: [`sprites/README.md`](../sprites/README.md).

| Setting | Default | Purpose |
|---|---|---|
| `SPRITES_DATA_DIR` | `./sprites-data` | Host folder with the images. An absolute path avoids surprises. To move to another drive: stop the service, move the folder, point this at the new path, start it. |
| `SPRITES_PUBLIC_BASE_URL` | `https://sprites.poketeamdex.duckdns.org` | Public scheme + host; every file URL is built from it. |
| `SPRITES_IMAGE_TAG` | `latest` | Set to a branch name (`/` → `-`) to test a branch build. |

### Deployment layouts

The sprite service can be deployed however suits the machine. Pick one:

| Layout | How | Updating |
|---|---|---|
| **Same compose file as the API** | Use `docker-compose.prod.yml` as is: `api` and `sprites` in one file. | One `pull` + `up -d` updates both. |
| **Separate compose file** | Put the `sprites` service in its own compose file (own folder, own `.env`). | `pull` + `up -d` in each folder separately; sprites can be updated or stopped on its own. |
| **Separate file, included** | Separate file as above, plus `include: [<path>/docker-compose.yml]` at the top of the main compose file (Compose v2.20+). | One `pull` + `up -d` from the main file's folder updates both. |

`docker-compose.prod.yml` uses the first layout. The rules below apply to all three.

**Where the `SPRITES_*` settings go.** Docker Compose fills them into the compose file itself
(`${…}`), so they must be in the shell environment or in the `.env` file **in the same folder
as the compose file that defines the sprite service** (for an included file, its own folder).
`env_file:` does not work for them: it only sets variables inside a container, and the
container never reads these. Relative paths resolve from that same folder, never from where the
command is run. If Compose can't find `SPRITES_DATA_DIR`, it silently uses `./sprites-data` next
to the compose file, which shows up as a new empty folder after `up -d`. Check what it resolves
to:

```bash
docker compose config | grep -A1 'source:'    # the sprites volume should show your data folder
```

**Networking.** The API calls the sprite service, so they must share a Docker network.

- Same compose file: nothing to do; the API reaches it at `http://<service name>:8010`
  (`http://sprites:8010` with `docker-compose.prod.yml`).
- Separate or included file: create a shared network once (`docker network create poketeamdex`)
  and attach both services to it **by name**. In the API's service, list `default` as well:
  once a service lists networks, it no longer joins the default one automatically. Don't make
  the shared network the sprites file's `default:`: in an included file, that replaces the
  default network of every service in the main project.

```yaml
# sprites compose file
services:
  sprites:
    # …image, ports, environment and volume as in docker-compose.prod.yml…
    networks:
      - poketeamdex
networks:
  poketeamdex:
    external: true

# API's compose file: api service
    networks:
      - default
      - poketeamdex
# …and under its top-level networks:
  poketeamdex:
    external: true
```

The API then reaches the sprite service at `http://<sprites service name>:8010`. Check from the
API container (swap in your container and service names):

```bash
docker exec poketeamdex_api python -c "import urllib.request; print(urllib.request.urlopen('http://sprites:8010/health').status)"   # 200
```

**Included file:** run `docker compose` from the main file's folder only. Running it inside the
sprites folder while the include is in place starts a second project that fights over the
`poketeamdex_sprites` container name. Remove the `include:` lines before using the file on its
own.

### Install / update (server)

`.github/workflows/deploy-sprites.yml` runs the tests and pushes
`ghcr.io/kwasiasante/poketeamdex-sprites:latest` whenever `sprites/**` changes on `main`.
From the folder of the compose file that defines (or includes) the sprite service:

```bash
docker compose pull sprites && docker compose up -d sprites   # use your service name
# or update everything in that project: docker compose pull && docker compose up -d
curl -s http://localhost:8010/health      # {"status":"ok","files_dir":true}
```

### Reverse proxy

The service serves its own files, CORS and cache headers, so any reverse proxy only needs to
forward the hostname to port `8010` with TLS. Nothing in the repo depends on which proxy is
used. For the current Caddy setup, add a site next to the API's, pointing at port 8010 the
same way the API site points at 8000:

```caddyfile
sprites.poketeamdex.duckdns.org {
    reverse_proxy <same host the API site uses>:8010
}
```

DuckDNS resolves `sprites.poketeamdex.duckdns.org` to the same IP as
`poketeamdex.duckdns.org`; Caddy obtains its certificate automatically. When a custom domain
replaces DuckDNS, change the site address and `SPRITES_PUBLIC_BASE_URL`.

**Check:** `https://sprites.poketeamdex.duckdns.org/health` returns `{"status":"ok",…}`.

### Importing sprites

Imports run inside the container and write to `SPRITES_DATA_DIR`. They are not scheduled; run
them by hand when you want upstream changes.

The commands use the container name (`poketeamdex_sprites` in `docker-compose.prod.yml`; adjust
if yours differs), so they work from any folder and in any layout.

```bash
docker exec poketeamdex_sprites python -m app.importers import --all   # git sources (#354) + Showdown (#355)
                                                                        # + PokéAPI names, then rebuilds the index (#356)
docker exec poketeamdex_sprites python -m app.importers import showdown # one source
docker exec poketeamdex_sprites python -m app.importers status          # revision + file count per source
docker exec poketeamdex_sprites python -m app.importers prune           # by hand; imports already do it (below)
```

The first `--all` downloads about 6 GB: 5.4 GB from PokeAPI and 540 MB (19k files) from Showdown.
Showdown is fetched one file at a time, 5 requests a second, so its first import takes about an
hour; an interrupted import resumes where it stopped when you run it again. After that, a source
with no upstream change is skipped in seconds, and a changed one downloads only the files that
changed. On disk, expect roughly 3× the imported size for the git sources (the published files,
the git clone they come from, and a mostly hard-linked previous revision) and about 1× for
Showdown (its mirror and revisions share hard-linked files).

If Showdown changes its folder listing page, or a folder suddenly loses more than 10% of its
files, the Showdown import fails and the current revision keeps serving. Pass `--force` once you
have checked that upstream really removed the files.

Cleanup is automatic: after an import that changes a source, the importer deletes revisions older
than the previous one and drops the old commits' images from that source's git clone (`git gc`).
`prune` does the same by hand, for every source. The git clone itself is never deleted: it's what
makes the next update download only changed files. Deleting `<SPRITES_DATA_DIR>/git/<source>` is
safe (nothing serves from it); the next upstream change re-clones it. Showdown's equivalent is
`<SPRITES_DATA_DIR>/mirror/showdown`; deleting it makes the next Showdown import download
everything again.

Folder choices and pins can be changed without a rebuild in `<SPRITES_DATA_DIR>/sources.toml`
(see `sprites/README.md`).

**Discord notifications (optional):** set `SPRITES_DISCORD_WEBHOOK_URL` in the `.env` next to the
compose file to a Discord webhook URL (channel → Edit Channel → Integrations → Webhooks), then
`docker compose up -d sprites`. Every import, from the command line or the admin API, then posts
when it starts, once for each source that fails, and when it finishes (green, or orange with
errors), plus a red message if the run crashes. A notification that can't be sent is a warning
in the import's log; it never fails the import.

### Sprite index

After any import that changed something, the importer rebuilds
`<SPRITES_DATA_DIR>/index.sqlite`: every image mapped to its PokéAPI Pokémon/form name (#356). It
needs the `pokeapi-data` source (PokéAPI's name, type and dex tables, ~270 KB), which `import --all` includes;
until that's imported, imports print a warning and skip the index.

```bash
docker exec poketeamdex_sprites python -m app.index unmatched   # files no name was found for (should be 0)
docker exec poketeamdex_sprites python -m app.index coverage    # species missing an icon/front/HOME/artwork
docker exec poketeamdex_sprites python -m app.index show garchomp-mega-z
docker exec poketeamdex_sprites python -m app.index build       # rebuild by hand
```

If `unmatched` lists files after an upstream update (a new form, a renamed file, a new CAP
Pokémon), add the spelling to the alias or known-extra tables in `sprites/app/index/matchers.py`.
The index is backed up with the rest of `SPRITES_DATA_DIR`; it can always be rebuilt from the
imported files, except for hand-made matches (`manual_key`, from the admin UI later) and the
preferences below.

### Sprite lookup and preferences

The service chooses one file per `SpriteUrlsFull` field from preferences stored in
`index.sqlite` (#357), and answers at `https://<sprites host>/v1/pokemon/<name>/resolved?gen=5`.
On first use it loads `sprites/preferences.yaml` from the image. The first deploy with #357
upgrades the index to schema 2; run one build so it records which names are Pokémon:

```bash
docker compose exec sprites python -m app.index build        # once, after deploying #357
docker compose exec sprites python -m app.lookup snapshot     # compare with the backend's URLs (exit 0 = no differences)
docker compose exec sprites python -m app.lookup resolve xerneas --gen 6 --explain
docker compose exec sprites python -m app.lookup prefs export > preferences.yaml   # back up / review
```

Until that build, `/v1/...` answers 503 asking for it. `prefs load` replaces the stored
preferences with a YAML file (default: the image's `preferences.yaml`).

### Sprite admin API

`/v1/admin/...` edits preferences, exports/imports them as YAML, starts imports and lists
unmatched files (#357). It needs its own secret: set `SPRITES_ADMIN_SECRET` in the `.env`
next to the compose file (`openssl rand -hex 32`), then `docker compose up -d sprites`.
Without it every admin route answers 403. Requests send it as `X-Admin-Secret`:

```bash
S=https://sprites.poketeamdex.duckdns.org; H="X-Admin-Secret: $SPRITES_ADMIN_SECRET"
curl -H "$H" $S/v1/admin/preferences/export > preferences.yaml           # back up / review
curl -H "$H" -X PUT --data-binary @preferences.yaml $S/v1/admin/preferences/export   # replace all
curl -H "$H" -X PUT -H "Content-Type: application/json" \
     -d '{"source": "pokeapi", "path": "sprites/pokemon/other/home/716-active.png"}' \
     $S/v1/admin/pokemon/xerneas/pins/home                                # pin one file
curl -H "$H" -X POST "$S/v1/admin/import/all"                             # import in the background
curl -H "$H" $S/v1/admin/import                                           # its status and log
curl -H "$H" $S/v1/admin/unmatched
```

Every change flushes the API's `/resolved` cache through `DELETE /admin/cache/pokemon`: the
affected Pokémon for a per-Pokémon change, everything for a global change, a YAML import or an
import that changed files. It uses `NOTIFY_UPDATE_SECRET` from the same `.env` and reaches the
API at `http://api:8000`; when the sprite service runs in another compose project, set
`SPRITES_BACKEND_URL` (and `SPRITES_BACKEND_ADMIN_SECRET` if that `.env` lacks
`NOTIFY_UPDATE_SECRET`). Each response's `cache_flush` says how it went; a failed flush never
undoes the change, and the cache expires within 7 days anyway. Since #358 the API asks the
sprite service on every response instead of caching its URLs (next section), so sprite changes
show on the next request whether or not the flush ran.

### Sprite admin UI

`https://<sprites host>/admin` is a web UI for the same admin API (#359). Sign in with your
PokeTeamDex account: the service checks the email and password with the API's `/auth/login`, so
it needs `BACKEND_URL` (the compose default reaches `http://api:8000`). Only emails in
`SPRITES_ADMIN_EMAILS` (comma-separated) get in; leave it empty to turn the UI off. Set
`SPRITES_SESSION_SECRET` (`openssl rand -hex 32`) so a restart doesn't sign you out. Then
`docker compose up -d sprites`. The session cookie lasts 7 days, and removing an email from
`SPRITES_ADMIN_EMAILS` signs that account out on its next request.

- **Pokémon list** (`/admin/pokemon`): every Pokémon in dex order, with the app Pokédex's
  filters (generation, game, type; sort by dex number or name) and a search by name or number.
  The type and game filters need PokéAPI's type and dex tables, added to the `pokeapi-data`
  source for #359: run `docker compose exec sprites python -m app.importers import pokeapi-data`
  once after updating (it rebuilds the index).
- **Pokémon page**: pick Pokédex (no gen) or a gen, and see every `SpriteUrlsFull` field's chosen
  file next to every file that could fill it, grouped by source. A bar links the species' other
  Pokémon and forms; a contents panel jumps to each field. Click a file to pin it, for every gen
  or the gen shown; pinned fields have an Unpin button. Changes show in the app on its next
  request.
- **Pins** (`/admin/pins`): every pin in one place, with Unpin.

### API uses the sprite service

With `SPRITE_SERVICE_URL` set, `/pokemon/{id}/resolved`, `/varieties` and `/forms` take their
sprite URLs from the sprite service (#358): one `POST /v1/resolve` per response for the Pokémon,
its varieties and its forms, with the request's gen. The cached `/resolved` data keeps the
upstream URLs the API builds itself and the sprite URLs are swapped in per response, so:

- preference changes and imports show up on the next request (no cache flush needed);
- if the sprite service is stopped, unreachable or has no index yet (503), responses carry the
  upstream URLs (GitHub / Showdown) as before #358. The API logs one warning, skips the service
  for 30 seconds, then tries again; when it answers, it logs that it's back. Each try waits at
  most `SPRITE_SERVICE_TIMEOUT` seconds (default 2).

`docker-compose.prod.yml` sets `SPRITE_SERVICE_URL=http://sprites:8010` (the same compose file).
In another layout, set it in the API's `.env` to `http://<sprites service name>:8010` on the
shared network (above). Set it to an empty value (`SPRITE_SERVICE_URL=`) to turn it off.
Rolling it out needs no cache flush: cached rows hold upstream URLs either way. Check:

```bash
docker compose logs api | grep -i "sprite service"     # nothing, or "unavailable" / "is back"
curl -s "https://poketeamdex.duckdns.org/pokemon/25/resolved" | grep -o '"home":"[^"]*"'
# → "home":"https://sprites.poketeamdex.duckdns.org/files/pokeapi/…/other/home/25.png"
```

The app also keeps working when the sprite service is down while it holds self-hosted URLs from
earlier responses: its image widgets fall back to the same file upstream (see
`lib/services/README.md`).

---

## Generating Migrations

After changing `app/models/`:

```bash
# With docker compose running locally:
docker compose exec api alembic revision --autogenerate -m "describe your change"

# Review the generated file in alembic/versions/ before committing
```

---

## Pointing Flutter at the API

Development: `http://localhost:8000` (Settings → API Base URL).
Production: `https://poketeamdex.duckdns.org` (`BACKEND_URL` GitHub variable).
