"""The admin UI's Pokémon list (#359): every Pokémon in dex order, with the
app Pokédex's filters (generation, game, type) and sorts (dex number,
name). Search also lists form entries, like the old search did.

Everything comes from the index (``pokemon_key`` plus the dex tables from
app/index/dex.py); about 1,600 keys, so filtering runs in Python.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from app.index.dex import GAMES, GENERATION_LABELS, game_order


@dataclass(frozen=True)
class Filters:
    q: str = ""
    gen: int | None = None
    game: str | None = None
    type: str | None = None
    sort: str = "dex"  # dex | name
    forms: bool = False

    @property
    def is_default(self) -> bool:
        return self == Filters(q=self.q)


@dataclass
class Entry:
    key: str
    species_id: int
    generation: int | None
    types: list[str]
    is_form: bool
    regional: int | None = None

    @property
    def number(self) -> str:
        return f"#{self.species_id:04d}"


@dataclass
class Listing:
    filters: Filters  # as applied (normalize())
    entries: list[Entry]
    total: int
    games: list[tuple[str, str]] = field(default_factory=list)  # the chosen gen's games
    types: list[str] = field(default_factory=list)
    has_dex_data: bool = True
    gens: dict[int, str] = field(default_factory=lambda: dict(GENERATION_LABELS))


def _types(conn: sqlite3.Connection) -> tuple[dict[int, list[str]], dict[int, list[str]]]:
    by_pokemon: dict[int, list[str]] = {}
    for pid, _slot, t in conn.execute("SELECT pokemon_id, slot, type FROM pokemon_type ORDER BY pokemon_id, slot"):
        by_pokemon.setdefault(pid, []).append(t)
    by_form: dict[int, list[str]] = {}
    for fid, _slot, t in conn.execute("SELECT form_id, slot, type FROM form_type ORDER BY form_id, slot"):
        by_form.setdefault(fid, []).append(t)
    return by_pokemon, by_form


def normalize(f: Filters) -> Filters:
    """Drop values that don't fit: a game outside the chosen gen (the app
    shows games only once a gen is picked), an unknown sort."""
    game = f.game if f.gen and any(g == f.game and gen == f.gen for g, _, gen, _ in GAMES) else None
    return Filters(q=f.q.strip(), gen=f.gen, game=game, type=f.type or None,
                   sort=f.sort if f.sort in ("dex", "name") else "dex", forms=f.forms)


def listing(conn: sqlite3.Connection, f: Filters) -> Listing:
    f = normalize(f)
    by_pokemon, by_form = _types(conn)
    has_dex = bool(by_pokemon)
    gens = dict(conn.execute("SELECT id, generation FROM species").fetchall())
    regional = game_order(conn, f.game) if f.game else None

    q = f.q.lower().lstrip("#").replace(" ", "-")
    show_forms = f.forms or bool(q)
    rows = conn.execute(
        "SELECT key, species_id, pokemon_id, form_id, is_default, is_pokemon FROM pokemon_key").fetchall()
    entries: list[Entry] = []
    for key, species_id, pokemon_id, form_id, is_default, is_pokemon in rows:
        is_form = not (is_default and is_pokemon)
        if is_form and not show_forms:
            continue
        if q and q not in key and not (q.isdigit() and q in str(species_id)):
            continue
        gen = gens.get(species_id)
        # A game's regional dex decides membership, so its gen filter is
        # skipped (remakes span gens), as in the app.
        if regional is not None:
            if species_id not in regional:
                continue
        elif f.gen and gen != f.gen:
            continue
        types = by_form.get(form_id) or by_pokemon.get(pokemon_id, [])
        if f.type and f.type not in types:
            continue
        entries.append(Entry(key, species_id, gen, types, is_form,
                             regional.get(species_id) if regional else None))

    if f.sort == "name":
        entries.sort(key=lambda e: e.key)
    else:
        entries.sort(key=lambda e: (e.regional if e.regional is not None else e.species_id,
                                    e.is_form, e.key))
    all_types = sorted({t for ts in by_pokemon.values() for t in ts})
    games = [(g, label) for g, label, gen, _ in GAMES if gen == f.gen]
    return Listing(filters=f, entries=entries, total=len(entries), games=games, types=all_types, has_dex_data=has_dex)


def forms_of(conn: sqlite3.Connection, key: str) -> list[dict]:
    """Every Pokémon and form of ``key``'s species: the default first, then
    the other Pokémon (varieties), then form entries."""
    rows = conn.execute(
        "SELECT o.key, o.is_default, o.is_pokemon FROM pokemon_key k"
        " JOIN pokemon_key o ON o.species_id = k.species_id WHERE k.key = ?"
        " ORDER BY (o.is_default AND o.is_pokemon) DESC, o.is_pokemon DESC, o.pokemon_id, o.form_id, o.key",
        (key,)).fetchall()
    return [{"key": r[0], "kind": "default" if (r[1] and r[2]) else "variety" if r[2] else "form"} for r in rows]
