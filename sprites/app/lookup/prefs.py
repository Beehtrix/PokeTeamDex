"""Sprite preferences: which indexed file fills each SpriteUrlsFull field (#357).

A **slot** is one kind of picture: ``artwork``, ``home``, ``battle_front`` or
``icon``. Each of the 16 ``SpriteUrlsFull`` fields is a slot plus shiny and
female (``home_female_shiny`` = slot ``home``, shiny, female).

**Rules** are an ordered list of candidates per **target** and **scope**.
A target is a slot (every field of it) or one field, which takes precedence
(``icon_shiny`` has its own list, the other icon fields share ``icon``'s).
Scopes: ``any``
(every gen), ``none`` (no gen asked, the Pokédex) or ``1``–``9``. A request
for gen N uses the ``N`` list, else ``any``; no gen uses ``none``, else
``any``. The first candidate that has a file for the Pokémon wins. A
candidate filters the index by source and optionally kind, gen, game and
style (a filter left out matches anything; ``""`` matches an empty value),
optionally only ``for`` Pokémon (varieties) or form entries, optionally
looking at the files ``of`` the species' default Pokémon instead of the
key's own (a form that looks the same as it, like Mimikyu-Totem or
Scatterbug's patterns, has no icon of its own), or ``use``s another
field's answer, or answers the ``same_as`` the key's non-Totem counterpart
(Mimikyu-Totem-Busted → Mimikyu-Busted, with that key's own rules; does
nothing for a key that isn't a Totem). With ``distinct``, a file that is a
byte-for-byte copy of one of the species' default Pokémon's files is
skipped: Sword/Shield reused the base icon for Urshifu-Rapid-Strike and
Mimikyu-Busted, so PokéAPI's icons for them show the wrong look (``icon_shiny`` falls back to
``game_front_shiny``). ``authoritative`` stops the search when the source
has the Pokémon at all, even if not in the wanted shiny/female variant: the
box-icon map's female icons are the only ones used for the Pokémon it
covers (#334).

A Pokémon can have its own rules for a target (replacing the global list) and
**pins**: an exact file for one field, optionally for one gen only.

The index database (``pref_rule``, ``pref_pin``) is the source of truth, so
the admin UI (#359) can edit it. ``sprites/preferences.yaml`` in the repo is
the reviewable snapshot: loaded into an empty database on first use, and
re-exported after edits.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SLOTS = ("artwork", "home", "battle_front", "icon")
SCOPES = ("any", "none") + tuple(str(g) for g in range(1, 10))

# SpriteUrlsFull field → (slot, shiny, female). Same names and order as
# backend/app/schemas/pokemon_resolved.py.
FIELDS: dict[str, tuple[str, bool, bool]] = {}
for _prefix, _slot in (("official_artwork", "artwork"), ("home", "home"),
                       ("game_front", "battle_front"), ("icon", "icon")):
    FIELDS[_prefix] = (_slot, False, False)
    FIELDS[f"{_prefix}_shiny"] = (_slot, True, False)
    FIELDS[f"{_prefix}_female"] = (_slot, False, True)
    FIELDS[f"{_prefix}_female_shiny"] = (_slot, True, True)

# The YAML seed shipped with the code: sprites/preferences.yaml.
DEFAULT_YAML = Path(__file__).resolve().parents[2] / "preferences.yaml"


class PreferenceError(ValueError):
    """Preferences that can't be loaded; nothing is changed."""


@dataclass(frozen=True)
class Candidate:
    source: str | None = None
    kind: str | None = None  # default: the slot
    gen: int | None = None
    game: str | None = None
    style: str | None = None
    use: str | None = None  # another field's answer instead of a file
    applies_to: str | None = None  # None: every key; "pokemon" or "forms" only
    of: str | None = None  # None: the key's own files; "species": its species' default Pokémon's
    same_as: str | None = None  # "non-totem": the counterpart's answer for the field
    distinct: bool = False  # skip copies of the species' default Pokémon's files
    authoritative: bool = False

    def to_yaml(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name in ("use", "same_as", "source", "kind", "gen", "game", "style"):
            value = getattr(self, name)
            if value is not None:
                out[name] = value
        if self.applies_to:
            out["for"] = self.applies_to
        if self.of:
            out["of"] = self.of
        if self.distinct:
            out["distinct"] = True
        if self.authoritative:
            out["authoritative"] = True
        return out


@dataclass(frozen=True)
class Pin:
    field: str
    source: str
    path: str
    gen: int = 0  # 0 = every gen
    note: str = ""


@dataclass
class Preferences:
    # target (slot or field) → scope → candidates
    rules: dict[str, dict[str, list[Candidate]]] = field(default_factory=dict)
    # Pokémon key → target → scope → candidates (replaces the global list)
    pokemon_rules: dict[str, dict[str, dict[str, list[Candidate]]]] = field(default_factory=dict)
    pins: dict[str, list[Pin]] = field(default_factory=dict)

    def candidates(self, key: str, field_name: str, gen: int | None) -> tuple[str, list[Candidate]]:
        """The candidate list for one field, and where it came from
        (``icon_shiny.any``, ``xerneas: home.any``). Most specific first:
        the Pokémon's own rules before the global ones, a field before its
        slot, the gen's scope before ``any``."""
        slot = FIELDS[field_name][0]
        scopes = (str(gen) if gen else "none", "any")
        for owner, table in ((key, self.pokemon_rules.get(key, {})), ("", self.rules)):
            for target in (field_name, slot):
                by_scope = table.get(target, {})
                for scope in scopes:
                    if scope in by_scope:
                        label = f"{target}.{scope}"
                        return (f"{owner}: {label}" if owner else label), by_scope[scope]
        return "", []

    def pin(self, key: str, field_name: str, gen: int | None) -> Pin | None:
        best = None
        for p in self.pins.get(key, []):
            if p.field == field_name and p.gen in (0, gen or 0):
                if best is None or p.gen:  # a gen-specific pin beats an every-gen one
                    best = p
        return best


# ── YAML ────────────────────────────────────────────────────────────────────


def _candidate(raw: Any, where: str) -> Candidate:
    if not isinstance(raw, dict):
        raise PreferenceError(f"{where}: a candidate must be a mapping, got {raw!r}")
    unknown = set(raw) - {"source", "kind", "gen", "game", "style", "use", "same_as", "for", "of",
                          "distinct", "authoritative"}
    if unknown:
        raise PreferenceError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
    if sum(k in raw for k in ("source", "use", "same_as")) != 1:
        raise PreferenceError(f"{where}: a candidate needs exactly one of 'source', 'use' or 'same_as'")
    if "same_as" in raw and raw["same_as"] != "non-totem":
        raise PreferenceError(f"{where}: 'same_as' must be 'non-totem'")
    if "use" in raw and raw["use"] not in FIELDS:
        raise PreferenceError(f"{where}: 'use: {raw['use']}' is not a SpriteUrlsFull field")
    for name in ("game", "style", "kind", "source"):
        if name in raw and raw[name] is not None and not isinstance(raw[name], str):
            raise PreferenceError(f"{where}: {name} must be text")
    if "gen" in raw and not (isinstance(raw["gen"], int) and 1 <= raw["gen"] <= 9):
        raise PreferenceError(f"{where}: gen must be 1-9")
    if raw.get("for") not in (None, "pokemon", "forms"):
        raise PreferenceError(f"{where}: 'for' must be 'pokemon' or 'forms'")
    if raw.get("of") not in (None, "species"):
        raise PreferenceError(f"{where}: 'of' must be 'species'")
    return Candidate(source=raw.get("source"), kind=raw.get("kind"), gen=raw.get("gen"),
                     game=raw.get("game"), style=raw.get("style"), use=raw.get("use"),
                     applies_to=raw.get("for"), of=raw.get("of"), same_as=raw.get("same_as"),
                     distinct=bool(raw.get("distinct", False)),
                     authoritative=bool(raw.get("authoritative", False)))


def _rule_table(raw: Any, where: str) -> dict[str, dict[str, list[Candidate]]]:
    if not isinstance(raw, dict):
        raise PreferenceError(f"{where}: expected target → scope → candidates")
    out: dict[str, dict[str, list[Candidate]]] = {}
    for slot, scopes in raw.items():
        if slot not in SLOTS and slot not in FIELDS:
            raise PreferenceError(f"{where}: unknown target {slot!r}: a slot ({', '.join(SLOTS)})"
                                  " or a SpriteUrlsFull field")
        if not isinstance(scopes, dict):
            raise PreferenceError(f"{where}.{slot}: expected scope → candidates")
        for scope, cands in scopes.items():
            scope = str(scope)
            if scope not in SCOPES:
                raise PreferenceError(f"{where}.{slot}: unknown scope {scope!r} (any, none or 1-9)")
            if not isinstance(cands, list):
                raise PreferenceError(f"{where}.{slot}.{scope}: expected a list of candidates")
            out.setdefault(slot, {})[scope] = [
                _candidate(c, f"{where}.{slot}.{scope}[{i}]") for i, c in enumerate(cands)]
    return out


def parse_candidates(raw: Any, where: str = "candidates") -> list[Candidate]:
    """A list of candidates as JSON/YAML (the admin API's request body)."""
    if not isinstance(raw, list):
        raise PreferenceError(f"{where}: expected a list of candidates")
    return [_candidate(c, f"{where}[{i}]") for i, c in enumerate(raw)]


def parse_pin(raw: Any, where: str = "pin") -> Pin:
    if not isinstance(raw, dict) or set(raw) - {"field", "gen", "source", "path", "note"}:
        raise PreferenceError(f"{where}: expected field, source, path and optional gen, note")
    if raw.get("field") not in FIELDS:
        raise PreferenceError(f"{where}: {raw.get('field')!r} is not a SpriteUrlsFull field")
    if not raw.get("source") or not raw.get("path"):
        raise PreferenceError(f"{where}: source and path are required")
    gen = raw.get("gen", 0)
    if not (isinstance(gen, int) and 0 <= gen <= 9):
        raise PreferenceError(f"{where}: gen must be 1-9 (or left out for every gen)")
    return Pin(field=raw["field"], source=raw["source"], path=raw["path"], gen=gen,
               note=str(raw.get("note", "")))


def from_yaml(text: str) -> Preferences:
    try:
        raw = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise PreferenceError(f"invalid YAML: {exc}") from None
    return from_doc(raw)


def from_doc(raw: Any) -> Preferences:
    """Preferences from the YAML document's structure (also the admin API's JSON)."""
    if not isinstance(raw, dict):
        raise PreferenceError("preferences must be a mapping")
    unknown = set(raw) - {"version", "rules", "pokemon"}
    if unknown:
        raise PreferenceError(f"unknown top-level key(s): {', '.join(sorted(unknown))}")
    if raw.get("version", 1) != 1:
        raise PreferenceError(f"unsupported preferences version {raw.get('version')!r}")
    prefs = Preferences(rules=_rule_table(raw.get("rules") or {}, "rules"))
    for key, entry in (raw.get("pokemon") or {}).items():
        where = f"pokemon.{key}"
        if not isinstance(entry, dict) or set(entry) - {"rules", "pins"}:
            raise PreferenceError(f"{where}: expected 'rules' and/or 'pins'")
        if entry.get("rules"):
            prefs.pokemon_rules[key] = _rule_table(entry["rules"], f"{where}.rules")
        pins = [parse_pin(p, f"{where}.pins[{i}]") for i, p in enumerate(entry.get("pins") or [])]
        if pins:
            prefs.pins[key] = pins
    return prefs


def _scopes_yaml(by_scope: dict[str, list[Candidate]]) -> dict[Any, list]:
    order = {s: i for i, s in enumerate(SCOPES)}
    return {(int(s) if s.isdigit() else s): [c.to_yaml() for c in cands]
            for s, cands in sorted(by_scope.items(), key=lambda kv: order[kv[0]])}


TARGETS = SLOTS + tuple(FIELDS)


def to_yaml(prefs: Preferences, header: str = "") -> str:
    body = yaml.safe_dump(to_doc(prefs), sort_keys=False, allow_unicode=True,
                          default_flow_style=None, width=120)
    return header + body


def to_doc(prefs: Preferences) -> dict[str, Any]:
    """The YAML document's structure, also returned as JSON by the admin API."""
    doc: dict[str, Any] = {"version": 1, "rules": {
        t: _scopes_yaml(prefs.rules[t]) for t in TARGETS if t in prefs.rules}}
    pokemon: dict[str, Any] = {}
    for key in sorted(set(prefs.pokemon_rules) | set(prefs.pins)):
        entry: dict[str, Any] = {}
        if key in prefs.pokemon_rules:
            own = prefs.pokemon_rules[key]
            entry["rules"] = {t: _scopes_yaml(own[t]) for t in TARGETS if t in own}
        if key in prefs.pins:
            entry["pins"] = [
                {"field": p.field, **({"gen": p.gen} if p.gen else {}), "source": p.source,
                 "path": p.path, **({"note": p.note} if p.note else {})}
                for p in sorted(prefs.pins[key], key=lambda p: (list(FIELDS).index(p.field), p.gen))]
        pokemon[key] = entry
    if pokemon:
        doc["pokemon"] = pokemon
    return doc


# ── database ────────────────────────────────────────────────────────────────


def save(conn: sqlite3.Connection, prefs: Preferences) -> None:
    """Replace every stored preference with ``prefs``, in one transaction."""
    rows = []
    for key, table in [("", prefs.rules), *prefs.pokemon_rules.items()]:
        for slot, scopes in table.items():
            for scope, cands in scopes.items():
                for rank, c in enumerate(cands):
                    rows.append((key, slot, scope, rank, c.source, c.kind, c.gen, c.game, c.style,
                                 c.use, c.applies_to, c.of, c.same_as, int(c.distinct),
                                 int(c.authoritative)))
    pins = [(key, p.field, p.gen, p.source, p.path, p.note)
            for key, ps in prefs.pins.items() for p in ps]
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM pref_rule")
        conn.execute("DELETE FROM pref_pin")
        conn.executemany("INSERT INTO pref_rule VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.executemany("INSERT INTO pref_pin VALUES (?, ?, ?, ?, ?, ?)", pins)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def load(conn: sqlite3.Connection) -> Preferences:
    prefs = Preferences()
    for r in conn.execute("SELECT * FROM pref_rule ORDER BY pokemon_key, slot, scope, rank"):
        c = Candidate(source=r["source_id"], kind=r["kind"], gen=r["gen"], game=r["game"],
                      style=r["style"], use=r["use_field"], applies_to=r["applies_to"], of=r["of_key"],
                      same_as=r["same_as"], distinct=bool(r["distinct_only"]),
                      authoritative=bool(r["authoritative"]))
        table = prefs.rules if r["pokemon_key"] == "" else prefs.pokemon_rules.setdefault(r["pokemon_key"], {})
        table.setdefault(r["slot"], {}).setdefault(r["scope"], []).append(c)
    for r in conn.execute("SELECT * FROM pref_pin ORDER BY pokemon_key, field, gen"):
        prefs.pins.setdefault(r["pokemon_key"], []).append(
            Pin(field=r["field"], source=r["source_id"], path=r["path"], gen=r["gen"], note=r["note"]))
    return prefs


def is_empty(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM pref_rule LIMIT 1").fetchone() is None


def ensure_seeded(conn: sqlite3.Connection, seed: Path = DEFAULT_YAML) -> bool:
    """Load the repo's preferences.yaml into a database with no rules yet.
    Returns True when it seeded."""
    if not is_empty(conn):
        return False
    save(conn, from_yaml(seed.read_text(encoding="utf-8")))
    return True
