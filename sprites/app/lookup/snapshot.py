"""Compare the chooser against the backend's sprite URLs before #358 (#357).

``tests/fixtures/resolved_snapshot.json`` holds what the backend's
``/resolved``, ``/varieties`` and ``/forms`` returned for a fixed set of
Pokémon and gens (``scripts/capture_sprite_snapshot.py``). Each URL is
mapped to the indexed file it names (same source and path, any host) and
compared with the chooser's pick for the same Pokémon, gen and field.

Outcomes per field:
    same       the same file (only the host differs)
    pinned     a deliberate fix: the field is pinned in the preferences
    broken     the backend's URL names a file upstream doesn't have (a 404
               today); the chooser's answer, a real file or nothing, is kept
    otherform  the backend's file is indexed only under other Pokémon/forms
               (Mimikyu-Busted got Mimikyu's box icon); the chooser uses the
               Pokémon's own file, or nothing
    filled     the backend had nothing; the chooser has a file indexed under
               this exact Pokémon (Unown B's shiny artwork)
    fallback   a female field the backend filled with the regular file (Ogerpon
               is female-only); the chooser leaves it empty, and the app then
               shows the same regular file
    deliberate a listed improvement (DELIBERATE below)
    differ     anything else: a rule doesn't match today's behaviour
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from app.lookup.chooser import Choice, Chooser
from app.lookup.prefs import FIELDS

SNAPSHOT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "resolved_snapshot.json"

# Upstream URL → (source, path in that source's revision folder).
_UPSTREAM = (
    (re.compile(r"https://raw\.githubusercontent\.com/PokeAPI/sprites/[^/]+/(.+)"), "pokeapi"),
    (re.compile(r"https://play\.pokemonshowdown\.com/sprites/(.+)"), "showdown"),
    (re.compile(r"https://raw\.githubusercontent\.com/msikma/pokesprite/[0-9a-f]+/(.+)"), "pokesprite"),
    (re.compile(r"https://raw\.githubusercontent\.com/bamq/pokemon-sprites/[0-9a-f]+/(.+)"), "bamq"),
)


# Differences on purpose, each with the case it covers.
DELIBERATE: tuple[tuple[str, object], ...] = (
    ("Gen 9 shiny sprites of form entries come from Scarlet/Violet like every other Gen 9 sprite; "
     "the backend sent them to Showdown because it assumed PokéAPI has no Gen 9 shinies",
     lambda r: r.gen == 9 and r.field.startswith("game_front") and "shiny" in r.field
     and (r.expected or "").startswith("showdown/dex-shiny/")
     and "/generation-ix/scarlet-violet/shiny/" in (r.actual or "")),
    ("A koenig menu icon instead of the battle sprite the backend used as an icon, for Pokémon "
     "no box-icon set or PokéAPI icon folder covers (the Legends Z-A Megas)",
     lambda r: r.field.startswith("icon") and (r.actual or "").startswith("koenig/")
     and (r.expected or "").startswith("pokeapi/sprites/pokemon/") and "/versions/" not in r.expected
     and "/other/" not in r.expected),
)


def upstream_file(url: str) -> tuple[str, str] | None:
    for pattern, source in _UPSTREAM:
        m = pattern.fullmatch(url)
        if m:
            return source, m.group(1)
    return None


@dataclass
class Row:
    outcome: str
    key: str
    gen: int | None
    field: str
    expected: str | None  # "source/path"
    actual: str | None
    why: str = ""

    def line(self) -> str:
        gen = f"gen {self.gen}" if self.gen else "no gen"
        return (f"{self.outcome:7} {self.key} ({gen}) {self.field}: backend {self.expected or '-'}"
                f" | chooser {self.actual or '-'}" + (f"  [{self.why}]" if self.why else ""))


@dataclass
class Report:
    rows: list[Row] = field(default_factory=list)
    missing_keys: list[str] = field(default_factory=list)

    @property
    def counts(self) -> Counter:
        return Counter(r.outcome for r in self.rows)

    OUTCOMES = ("same", "pinned", "broken", "otherform", "filled", "fallback", "deliberate", "differ")

    @property
    def ok(self) -> bool:
        return not self.missing_keys and not self.counts["differ"]


def _name(choice: Choice | None) -> str | None:
    return f"{choice.asset.source}/{choice.asset.path}" if choice else None


def _regular(field_name: str) -> str | None:
    """The non-female field a female field falls back to in the app."""
    slot, shiny, female = FIELDS[field_name]
    if not female:
        return None
    return next(f for f, (sl, sh, fe) in FIELDS.items() if sl == slot and sh == shiny and not fe)


def compare(chooser: Chooser, snapshot: Path = SNAPSHOT) -> Report:
    data = json.loads(snapshot.read_text(encoding="utf-8"))
    report = Report()
    exists: dict[tuple[str, str], bool] = {}
    seen: set[tuple[str, int | None, str]] = set()
    for entry in data["entries"]:
        key, gen = entry["key"], entry["gen"]
        if not chooser.is_key(key):
            report.missing_keys.append(key)
            continue
        assets = chooser.assets(key)
        own = {f"{a.source}/{a.path}" for a in assets}
        choices = chooser.choose(key, gen, assets)
        for fname, url in entry["sprite_urls"].items():
            if (key, gen, fname) in seen:
                continue  # /resolved and /varieties can both list a Pokémon
            seen.add((key, gen, fname))
            choice = choices.get(fname)
            actual = _name(choice)
            target = upstream_file(url) if url else None
            expected = f"{target[0]}/{target[1]}" if target else url
            regular = _regular(fname)
            if expected == actual:
                outcome = "same"
            elif choice is not None and choice.why == "pin":
                outcome = "pinned"
            elif target is not None and not exists.setdefault(target, chooser.file(*target) is not None):
                outcome = "broken"
            elif target is not None and expected not in own:
                outcome = "otherform"
            elif expected is None and actual in own:
                outcome = "filled"
            elif actual is None and regular and expected == _name(choices.get(regular)):
                outcome = "fallback"
            else:
                outcome = "differ"
            row = Row(outcome, key, gen, fname, expected, actual, choice.why if choice else "")
            if outcome == "differ":
                for reason, applies in DELIBERATE:
                    if applies(row):
                        row.outcome, row.why = "deliberate", reason
                        break
            report.rows.append(row)
    return report


def summary(report: Report) -> str:
    c = report.counts
    text = f"{len(report.rows)} fields: " + ", ".join(f"{c[o]} {o}" for o in Report.OUTCOMES)
    if report.missing_keys:
        text += f"; {len(set(report.missing_keys))} key(s) not in the index"
    return text
