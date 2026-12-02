"""SQLite schema of the sprite index (#356, design doc §4.2).

<DATA_DIR>/index.sqlite. WAL mode, so the lookup API (#357) keeps reading
the previous index while a rebuild runs in one transaction.

    source       one row per indexed source: the revision the index was built from
    pokemon_key  every PokéAPI Pokémon/form name, with its species; is_pokemon
                 = the name of a Pokémon (a variety), not only of a form entry
    asset        one row per image file: kind, gen, game, style, shiny, female,
                 bonus, size, sha256. URL = files/<source>/<revision>/<path>
    asset_key    asset → PokéAPI key, match = auto (matcher) | manual
    unmatched    assets with no key: why, a best guess, and whether that's
                 expected (known = an egg, a CAP Pokémon…)
    manual_key   assignments made by hand (admin UI, #359), by source + path so
                 they survive every rebuild; the build copies them into asset_key
    pref_rule    ordered candidates per slot and gen, global or for one Pokémon
                 (#357, app/lookup/prefs.py). A build never touches them.
    pref_pin     an exact file for one Pokémon's field, by source + path (#357)
    species, pokemon_type, form_type, dex_number
                 generation, types and regional dex numbers, for the admin
                 UI's list filters (#359, app/index/dex.py). Rebuilt each build.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 3  # 2: pref_rule, pref_pin, pokemon_key.is_pokemon (#357); 3: dex tables (#359)

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source (
    id          TEXT PRIMARY KEY,
    revision    TEXT NOT NULL,
    upstream    TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    file_count  INTEGER NOT NULL,
    asset_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pokemon_key (
    key        TEXT PRIMARY KEY,
    species_id INTEGER NOT NULL,
    pokemon_id INTEGER,
    form_id    INTEGER,
    is_default INTEGER NOT NULL,
    is_pokemon INTEGER  -- NULL: built before schema 2; rebuild the index
);
CREATE INDEX IF NOT EXISTS pokemon_key_species ON pokemon_key(species_id);
CREATE TABLE IF NOT EXISTS asset (
    id        INTEGER PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES source(id) ON DELETE CASCADE,
    path      TEXT NOT NULL,
    kind      TEXT NOT NULL,
    gen       INTEGER,
    game      TEXT,
    style     TEXT NOT NULL,
    shiny     INTEGER NOT NULL,
    female    INTEGER NOT NULL,
    bonus     INTEGER NOT NULL,
    width     INTEGER,
    height    INTEGER,
    sha256    TEXT NOT NULL,
    bytes     INTEGER NOT NULL,
    UNIQUE (source_id, path)
);
CREATE INDEX IF NOT EXISTS asset_sha256 ON asset(sha256);
CREATE TABLE IF NOT EXISTS asset_key (
    asset_id    INTEGER NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
    pokemon_key TEXT NOT NULL,
    match       TEXT NOT NULL CHECK (match IN ('auto', 'manual')),
    PRIMARY KEY (asset_id, pokemon_key)
);
CREATE INDEX IF NOT EXISTS asset_key_key ON asset_key(pokemon_key);
CREATE TABLE IF NOT EXISTS unmatched (
    asset_id INTEGER PRIMARY KEY REFERENCES asset(id) ON DELETE CASCADE,
    reason   TEXT NOT NULL,
    guess    TEXT,
    known    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS manual_key (
    source_id   TEXT NOT NULL,
    path        TEXT NOT NULL,
    pokemon_key TEXT NOT NULL,
    PRIMARY KEY (source_id, path, pokemon_key)
);
-- pokemon_key '' = the global rules. scope = 'any', 'none' (no gen asked)
-- or '1'..'9'. Filters left NULL match anything; '' matches an empty value.
CREATE TABLE IF NOT EXISTS pref_rule (
    pokemon_key   TEXT NOT NULL,
    slot          TEXT NOT NULL,
    scope         TEXT NOT NULL,
    rank          INTEGER NOT NULL,
    source_id     TEXT,
    kind          TEXT,
    gen           INTEGER,
    game          TEXT,
    style         TEXT,
    use_field     TEXT,
    applies_to    TEXT,  -- NULL = every key, 'pokemon' or 'forms'
    of_key        TEXT,  -- NULL = the key's own files, 'species' = its species' default Pokémon's
    same_as       TEXT,  -- 'non-totem': the field's answer for the key's non-Totem counterpart
    distinct_only INTEGER NOT NULL DEFAULT 0,  -- skip copies of the species' default Pokémon's files
    authoritative INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (pokemon_key, slot, scope, rank)
);
-- gen 0 = every gen.
CREATE TABLE IF NOT EXISTS species (
    id         INTEGER PRIMARY KEY,  -- national dex number
    name       TEXT NOT NULL,
    generation INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pokemon_type (
    pokemon_id INTEGER NOT NULL,
    slot       INTEGER NOT NULL,
    type       TEXT NOT NULL,
    PRIMARY KEY (pokemon_id, slot)
);
-- Form entries whose types differ from their Pokémon's (Arceus's plates).
CREATE TABLE IF NOT EXISTS form_type (
    form_id INTEGER NOT NULL,
    slot    INTEGER NOT NULL,
    type    TEXT NOT NULL,
    PRIMARY KEY (form_id, slot)
);
CREATE TABLE IF NOT EXISTS dex_number (
    pokedex    TEXT NOT NULL,  -- PokéAPI pokedex name, e.g. kalos-central
    species_id INTEGER NOT NULL,
    number     INTEGER NOT NULL,
    PRIMARY KEY (pokedex, species_id)
);
CREATE TABLE IF NOT EXISTS pref_pin (
    pokemon_key TEXT NOT NULL,
    field       TEXT NOT NULL,
    gen         INTEGER NOT NULL,
    source_id   TEXT NOT NULL,
    path        TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (pokemon_key, field, gen)
);
"""


def index_path(data_dir: Path) -> Path:
    return data_dir / "index.sqlite"


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: FastAPI can open a request's connection on one
    # worker thread and run the endpoint on another. Each connection still
    # belongs to one request (or one CLI command) and is never shared.
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)  # explicit BEGIN/COMMIT
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if version is None:
        conn.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    elif int(version[0]) < SCHEMA_VERSION:
        _migrate(conn, int(version[0]))
    elif int(version[0]) > SCHEMA_VERSION:
        raise RuntimeError(f"{path}: schema version {version[0]} is newer than this code ({SCHEMA_VERSION})")
    return conn


def _migrate(conn: sqlite3.Connection, version: int) -> None:
    """Bring an older index up to SCHEMA_VERSION. New tables already exist
    (SCHEMA uses CREATE IF NOT EXISTS); only new columns are added here."""
    if version < 2:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(pokemon_key)")}
        if "is_pokemon" not in columns:
            # NULL until the next build fills it (python -m app.index build).
            conn.execute("ALTER TABLE pokemon_key ADD COLUMN is_pokemon INTEGER")
    conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(SCHEMA_VERSION),))
