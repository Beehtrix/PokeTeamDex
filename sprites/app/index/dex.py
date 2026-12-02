"""Pokédex data for the admin UI's list (#359): each species' generation,
each Pokémon's (and form's) types, and regional dex numbers.

Read from the same PokéAPI CSVs as the names (the ``pokeapi-data``
source). The type and dex files were added to that source for #359, so an
older import may lack them: the build then writes species only and says
so, and the UI hides the type and game filters until the next import.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from app.index.names import Names

DEX_CSV_FILES = ("types.csv", "pokemon_types.csv", "pokemon_form_types.csv",
                 "pokedexes.csv", "pokemon_dex_numbers.csv")

# Game → PokéAPI pokedex names, in order. Same games, ids and labels as the
# app's Pokédex filter (assets/data/ps/formats.json, kGameToPokedexNames in
# lib/features/pokedex/models/pokedex_filter.dart). Games with several
# sub-dexes (X/Y) are merged in order, later dexes numbered after earlier ones.
# BDSP uses original-sinnoh: PokéAPI has no "updated-sinnoh" dex.
GAMES: tuple[tuple[str, str, int, tuple[str, ...]], ...] = (
    ("rb", "Red / Blue", 1, ("kanto",)),
    ("yellow", "Yellow", 1, ("kanto",)),
    ("gs", "Gold / Silver", 2, ("original-johto",)),
    ("crystal", "Crystal", 2, ("original-johto",)),
    ("rs", "Ruby / Sapphire", 3, ("hoenn",)),
    ("emerald", "Emerald", 3, ("hoenn",)),
    ("frlg", "FireRed / LeafGreen", 3, ("kanto",)),
    ("dp", "Diamond / Pearl", 4, ("original-sinnoh",)),
    ("platinum", "Platinum", 4, ("extended-sinnoh",)),
    ("hgss", "HeartGold / SoulSilver", 4, ("updated-johto",)),
    ("bw", "Black / White", 5, ("original-unova",)),
    ("b2w2", "Black 2 / White 2", 5, ("updated-unova",)),
    ("xy", "X / Y", 6, ("kalos-central", "kalos-coastal", "kalos-mountain")),
    ("oras", "Omega Ruby / Alpha Sapphire", 6, ("updated-hoenn",)),
    ("sm", "Sun / Moon", 7, ("original-alola",)),
    ("usum", "Ultra Sun / Ultra Moon", 7, ("updated-alola",)),
    ("swsh", "Sword / Shield", 8, ("galar",)),
    ("bdsp", "Brilliant Diamond / Shining Pearl", 8, ("original-sinnoh",)),
    ("pla", "Legends: Arceus", 8, ("hisui",)),
    ("sv", "Scarlet / Violet", 9, ("paldea",)),
)

GENERATION_LABELS = {1: "Kanto", 2: "Johto", 3: "Hoenn", 4: "Sinnoh", 5: "Unova",
                     6: "Kalos", 7: "Alola", 8: "Galar", 9: "Paldea"}


@dataclass
class DexData:
    species: list[tuple[int, str, int]] = field(default_factory=list)  # id, name, generation
    pokemon_types: list[tuple[int, int, str]] = field(default_factory=list)  # pokemon_id, slot, type
    form_types: list[tuple[int, int, str]] = field(default_factory=list)  # form_id, slot, type
    dex_numbers: list[tuple[str, int, int]] = field(default_factory=list)  # pokedex, species_id, number
    missing: tuple[str, ...] = ()


def load_dex(csv_dir: Path, names: Names) -> DexData:
    data = DexData(species=[(s.id, s.name, s.generation) for s in names.species.values()])
    data.missing = tuple(n for n in DEX_CSV_FILES if not (csv_dir / n).is_file())
    if data.missing:
        return data

    def rows(name: str):
        with (csv_dir / name).open(encoding="utf-8", newline="") as f:
            yield from csv.DictReader(f)

    types = {int(r["id"]): r["identifier"] for r in rows("types.csv")}
    data.pokemon_types = [(int(r["pokemon_id"]), int(r["slot"]), types[int(r["type_id"])])
                          for r in rows("pokemon_types.csv") if int(r["pokemon_id"]) in names.pokemon]
    data.form_types = [(int(r["pokemon_form_id"]), int(r["slot"]), types[int(r["type_id"])])
                       for r in rows("pokemon_form_types.csv") if int(r["pokemon_form_id"]) in names.forms]
    dexes = {int(r["id"]): r["identifier"] for r in rows("pokedexes.csv")}
    wanted = {d for _, _, _, ds in GAMES for d in ds}
    data.dex_numbers = [(dexes[int(r["pokedex_id"])], int(r["species_id"]), int(r["pokedex_number"]))
                        for r in rows("pokemon_dex_numbers.csv")
                        if dexes.get(int(r["pokedex_id"])) in wanted and int(r["species_id"]) in names.species]
    return data


def write_dex(conn, data: DexData) -> None:
    for table in ("species", "pokemon_type", "form_type", "dex_number"):
        conn.execute(f"DELETE FROM {table}")
    conn.executemany("INSERT INTO species VALUES (?, ?, ?)", data.species)
    conn.executemany("INSERT INTO pokemon_type VALUES (?, ?, ?)", data.pokemon_types)
    conn.executemany("INSERT INTO form_type VALUES (?, ?, ?)", data.form_types)
    conn.executemany("INSERT OR IGNORE INTO dex_number VALUES (?, ?, ?)", data.dex_numbers)


def game_order(conn, game: str) -> dict[int, int] | None:
    """Species id → number in ``game``'s regional dex (sub-dexes merged in
    order, like the app); None for an unknown game."""
    dexes = next((ds for gid, _, _, ds in GAMES if gid == game), None)
    if dexes is None:
        return None
    merged: dict[int, int] = {}
    for dex in dexes:
        offset = max(merged.values(), default=0)
        for species_id, number in conn.execute(
                "SELECT species_id, number FROM dex_number WHERE pokedex = ? ORDER BY number", (dex,)):
            merged.setdefault(species_id, offset + number)
    return merged
