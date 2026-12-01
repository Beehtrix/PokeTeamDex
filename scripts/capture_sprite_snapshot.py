"""Capture the backend's current sprite URLs as the sprite service's snapshot (#357).

The sprite service's preferences are seeded from what the backend returns
today, so switching the backend over (#358) changes no sprite except the
deliberate fixes. This script records today's answer for a fixed set of
Pokémon and generations; `python -m app.lookup snapshot` in the sprite
service compares the real index against it.

    NOTIFY_UPDATE_SECRET=... python scripts/capture_sprite_snapshot.py --backend http://localhost:8009

Use a local backend and its admin secret: the cache is emptied before every
request. /resolved keeps "no gen" and gen 9 in one cache row, so without
this the first of the two requests decides both answers, and a production
backend answers from rows up to 7 days old.

Writes sprites/tests/fixtures/resolved_snapshot.json. Re-run only on purpose:
the file is the baseline the preferences were seeded from.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "sprites" / "tests" / "fixtures" / "resolved_snapshot.json"

# Species chosen to cover every path in the backend's sprite builders
# (CLAUDE.md form-test rule: a variety, a form-entry cosmetic, a female form,
# a Mega, a Z-A Mega, a Gen 9 species), plus the two deliberate fixes.
SPECIES = {
    3: "venusaur: female differences, Mega",
    6: "charizard: Mega X/Y, Gmax",
    25: "pikachu: female differences, cap forms, Gen 1",
    150: "mewtwo: Gen 1 legendary, Megas",
    201: "unown: default form A has a suffix (fix: base HOME 201-a)",
    351: "castform: battle forms, Gen 3",
    422: "shellos: form-entry cosmetic (east-sea is east in the repo)",
    445: "garchomp: female differences, Mega, Z-A Mega",
    479: "rotom: appliance varieties",
    487: "giratina: Origin variety",
    521: "unfezant: real female box icon",
    592: "frillish: female form art",
    666: "vivillon: 20 cosmetic patterns",
    716: "xerneas: Active/Neutral (fix: base HOME 716-active)",
    778: "mimikyu: Busted variety, default variety name differs",
    876: "indeedee: separate female variety",
    892: "urshifu: Rapid Strike variety, Gmax",
    1000: "gholdengo: Gen 9 species",
    1017: "ogerpon: mask varieties, default has no suffix",
}
GENS = (None, 1, 2, 3, 4, 5, 6, 7, 8, 9)


def flush_cache(base: str, secret: str) -> None:
    req = urllib.request.Request(base + "/admin/cache/pokemon?all=true", method="DELETE",
                                 headers={"X-Admin-Secret": secret, "User-Agent": "poketeamdex-snapshot"})
    with urllib.request.urlopen(req, timeout=60):
        pass


def get(base: str, path: str, secret: str = "") -> dict | None:
    if secret:
        flush_cache(base, secret)
    req = urllib.request.Request(base + path, headers={"User-Agent": "poketeamdex-snapshot"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 404, 422):
            return None  # e.g. gen before the species existed
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend", default="http://localhost:8009")
    args = parser.parse_args()
    base = args.backend.rstrip("/")
    secret = os.environ.get("NOTIFY_UPDATE_SECRET", "")
    if not secret:
        print("error: set NOTIFY_UPDATE_SECRET (the backend's admin secret) so the cache can be "
              "emptied before each request", file=sys.stderr)
        return 2

    entries: list[dict] = []
    for species_id, note in SPECIES.items():
        print(f"#{species_id} {note}", flush=True)
        for gen in GENS:
            q = f"?gen={gen}" if gen else ""
            data = get(base, f"/pokemon/{species_id}/resolved{q}", secret)
            if data is None:
                continue
            entries.append({"via": "resolved", "key": data["name"], "gen": gen,
                            "sprite_urls": data["sprite_urls"]})
            if gen is None:
                continue  # /varieties and /forms always resolve a gen (default 9)
            varieties = get(base, f"/pokemon/varieties/{species_id}{q}", secret) or {}
            for v in varieties.get("varieties") or []:
                if v.get("sprite_urls"):
                    entries.append({"via": "varieties", "key": v["name"], "gen": gen,
                                    "sprite_urls": v["sprite_urls"]})
            forms = get(base, f"/pokemon/forms/{species_id}{q}", secret) or {}
            for f in forms.get("forms") or []:
                if f.get("sprite_urls"):
                    entries.append({"via": "forms", "key": f["name"], "gen": gen,
                                    "sprite_urls": f["sprite_urls"]})

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"backend": base, "cache": "emptied before each request",
                               "species": SPECIES, "entries": entries},
                              indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(entries)} entries -> {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
