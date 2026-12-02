"""Choose one indexed file per SpriteUrlsFull field for a Pokémon (#357).

Order per field: a pin for the Pokémon (that gen's, else every gen's), then
the slot's candidates in order (see ``prefs``). Bonus art is never chosen.
When several files match one candidate, the most specific wins: the file
indexed under the fewest Pokémon/forms (``home/716-neutral.png`` beats
``home/716.png``, which also stands for Xerneas itself), then the shortest
path.

For a female Pokémon or form (``indeedee-female``, ``frillish-female``) a
file flagged female is its regular look, so it fills the regular fields and
the ``*_female`` fields stay empty, as for any Pokémon without a gender
difference. Its species' female-flagged files count too, after its own.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, replace

from app.config import Settings
from app.lookup.prefs import FIELDS, Candidate, Preferences

_ASSET_COLUMNS = ("a.id, a.source_id, s.revision, a.path, a.kind, a.gen, a.game, a.style, a.shiny,"
                  " a.female, a.bonus, a.width, a.height, a.sha256")


@dataclass(frozen=True)
class Asset:
    id: int
    source: str
    revision: str
    path: str
    kind: str
    gen: int | None
    game: str | None
    style: str
    shiny: bool
    female: bool
    bonus: bool
    width: int | None
    height: int | None
    keys: int = 1  # how many Pokémon/forms the file is indexed under
    match: str = "auto"
    sha256: str = ""

    @property
    def file(self) -> str:
        return f"{self.source}/{self.revision}/{self.path}"

    def to_json(self, settings: Settings) -> dict:
        return {"url": settings.file_url(self.file), "source": self.source, "path": self.path,
                "kind": self.kind, "gen": self.gen, "game": self.game, "style": self.style,
                "shiny": self.shiny, "female": self.female, "bonus": self.bonus,
                "width": self.width, "height": self.height, "match": self.match, "sha256": self.sha256}


@dataclass(frozen=True)
class Choice:
    asset: Asset
    why: str  # "pin", "<target>.<scope>[<rank>]", or "… use <field>: …"


def _asset(row, keys: int = 1, match: str = "auto") -> Asset:
    return Asset(id=row["id"], source=row["source_id"], revision=row["revision"], path=row["path"],
                 kind=row["kind"], gen=row["gen"], game=row["game"], style=row["style"],
                 shiny=bool(row["shiny"]), female=bool(row["female"]), bonus=bool(row["bonus"]),
                 width=row["width"], height=row["height"], keys=keys, match=match, sha256=row["sha256"])


# Totems whose name doesn't say which form they're a Totem of: PokéAPI's
# marowak-totem is Fire/Ghost, the Alolan Marowak's Totem.
TOTEM_COUNTERPARTS = {"marowak-totem": "marowak-alola"}


def non_totem(key: str) -> str | None:
    """The regular Pokémon/form a Totem key looks like, by name; None for
    a key that isn't a Totem."""
    if key in TOTEM_COUNTERPARTS:
        return TOTEM_COUNTERPARTS[key]
    words = key.split("-")
    if "totem" not in words:
        return None
    return "-".join(w for w in words if w != "totem")


class IndexOutdated(RuntimeError):
    """The index predates the lookup (schema 2): rebuild it."""


def _same(want: str | None, have: str | None) -> bool:
    if want is None:
        return True
    return (have or "") == want


class Chooser:
    def __init__(self, conn: sqlite3.Connection, prefs: Preferences):
        self.conn = conn
        self.prefs = prefs

    def is_key(self, key: str) -> bool:
        return self.conn.execute("SELECT 1 FROM pokemon_key WHERE key = ?", (key,)).fetchone() is not None

    def is_pokemon(self, key: str) -> bool:
        row = self.conn.execute("SELECT is_pokemon FROM pokemon_key WHERE key = ?", (key,)).fetchone()
        if row is None:
            return False
        if row[0] is None:
            raise IndexOutdated("the index was built before the lookup existed; "
                                "rebuild it: python -m app.index build")
        return bool(row[0])

    def assets(self, key: str) -> list[Asset]:
        rows = self.conn.execute(
            f"SELECT {_ASSET_COLUMNS}, ak.match,"
            " (SELECT COUNT(*) FROM asset_key x WHERE x.asset_id = a.id) AS nkeys"
            " FROM asset_key ak JOIN asset a ON a.id = ak.asset_id JOIN source s ON s.id = a.source_id"
            " WHERE ak.pokemon_key = ? ORDER BY a.source_id, a.kind, a.path", (key,)).fetchall()
        return [_asset(r, keys=r["nkeys"], match=r["match"]) for r in rows]

    def _species_default(self, key: str) -> list[str]:
        """The default Pokémon of ``key``'s species, unless that is ``key``."""
        rows = self.conn.execute(
            "SELECT d.key FROM pokemon_key k JOIN pokemon_key d ON d.species_id = k.species_id"
            " WHERE k.key = ? AND d.is_default = 1 AND d.is_pokemon = 1 AND d.key != k.key", (key,))
        return [r[0] for r in rows]

    def file(self, source: str, path: str) -> Asset | None:
        row = self.conn.execute(
            f"SELECT {_ASSET_COLUMNS} FROM asset a JOIN source s ON s.id = a.source_id"
            " WHERE a.source_id = ? AND a.path = ?", (source, path)).fetchone()
        return _asset(row) if row else None

    def choose(self, key: str, gen: int | None, assets: list[Asset] | None = None,
               fields: Iterable[str] | None = None) -> dict[str, Choice | None]:
        """Every SpriteUrlsFull field for ``key`` at ``gen`` (None: no gen),
        or only ``fields`` (plus whatever they ``use``)."""
        pool = [a for a in (self.assets(key) if assets is None else assets) if not a.bonus]
        species_pool: list[Asset] | None = None  # loaded on first `of: species`
        species_shas: set[str] | None = None  # loaded on first `distinct`
        if "female" in key.split("-"):
            # The species' female art is this form's look too (PokéAPI files
            # Frillish's female HOME render under Frillish), after its own.
            own = {a.id for a in pool}
            borrowed = [replace(a, match="species-female") for base in self._species_default(key)
                        for a in self.assets(base) if a.female and not a.bonus and a.id not in own]
            pool = [replace(a, female=False) for a in pool + borrowed]
        pool.sort(key=lambda a: (a.match == "species-female", a.keys, len(a.path), a.path))
        target = "pokemon" if self.is_pokemon(key) else "forms"
        done: dict[str, Choice | None] = {}

        def field_choice(name: str, seen: tuple[str, ...] = ()) -> Choice | None:
            if name in done:
                return done[name]
            if name in seen:
                return None  # a `use` loop: misconfigured, answer nothing
            slot, shiny, female = FIELDS[name]
            result = None
            pin = self.prefs.pin(key, name, gen)
            if pin is not None:
                pinned = self.file(pin.source, pin.path)
                if pinned is not None:
                    result = Choice(pinned, "pin")
            if result is None:
                label, cands = self.prefs.candidates(key, name, gen)
                for rank, cand in enumerate(cands):
                    where = f"{label}[{rank}]"
                    if cand.use:
                        used = field_choice(cand.use, seen + (name,))
                        if used is not None:
                            result = Choice(used.asset, f"{where} use {cand.use}: {used.why}")
                            break
                        continue
                    if cand.same_as == "non-totem":
                        counterpart = non_totem(key)
                        if counterpart and self.is_key(counterpart):
                            same = self.choose(counterpart, gen)[name]
                            if same is not None:
                                result = Choice(same.asset, f"{where} same as {counterpart}: {same.why}")
                                break
                        continue
                    if cand.applies_to and cand.applies_to != target:
                        continue
                    search = pool
                    if cand.of == "species":
                        nonlocal species_pool
                        if species_pool is None:
                            species_pool = sorted(
                                (a for base in self._species_default(key) for a in self.assets(base)
                                 if not a.bonus),
                                key=lambda a: (a.keys, len(a.path), a.path))
                        search = species_pool
                    if cand.distinct:
                        nonlocal species_shas
                        if species_shas is None:
                            species_shas = {a.sha256 for base in self._species_default(key)
                                            for a in self.assets(base)}
                        search = [a for a in search if a.sha256 not in species_shas]
                    hit = self._first(search, cand, slot, shiny, female)
                    if hit is not None:
                        result = Choice(hit, where)
                        break
                    if cand.authoritative and self._first(search, cand, slot, None, None) is not None:
                        break  # the source has this Pokémon, just not this variant
            done[name] = result
            return result

        return {name: field_choice(name) for name in (FIELDS if fields is None else fields)}

    @staticmethod
    def _first(pool: list[Asset], c: Candidate, slot: str,
               shiny: bool | None, female: bool | None) -> Asset | None:
        kind = c.kind or slot
        for a in pool:
            if (a.source == c.source and a.kind == kind
                    and (c.gen is None or a.gen == c.gen)
                    and _same(c.game, a.game) and _same(c.style, a.style)
                    and (shiny is None or a.shiny == shiny)
                    and (female is None or a.female == female)):
                return a
        return None


def sprite_urls(choices: dict[str, Choice | None], settings: Settings) -> dict[str, str | None]:
    return {name: (settings.file_url(c.asset.file) if c else None) for name, c in choices.items()}
