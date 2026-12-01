"""SQLite schema of the sprite index (#356, design doc §4.2).

<DATA_DIR>/index.sqlite. WAL mode, so the lookup API (#357) keeps reading
the previous index while a rebuild runs in one transaction.

    source       one row per indexed source: the revision the index was built from
    pokemon_key  every PokéAPI Pokémon/form name, with its species
    asset        one row per image file: kind, gen, game, style, shiny, female,
                 bonus, size, sha256. URL = files/<source>/<revision>/<path>
    asset_key    asset → PokéAPI key, match = auto (matcher) | manual
    unmatched    assets with no key: why, a best guess, and whether that's
                 expected (known = an egg, a CAP Pokémon…)
    manual_key   assignments made by hand (admin UI, #359), by source + path so
                 they survive every rebuild; the build copies them into asset_key

Preference rules (#357) get their own table when that task lands.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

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
    is_default INTEGER NOT NULL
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
"""


def index_path(data_dir: Path) -> Path:
    return data_dir / "index.sqlite"


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)  # explicit BEGIN/COMMIT
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    version = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if version is None:
        conn.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    elif int(version[0]) != SCHEMA_VERSION:
        raise RuntimeError(f"{path}: schema version {version[0]}, expected {SCHEMA_VERSION}")
    return conn
