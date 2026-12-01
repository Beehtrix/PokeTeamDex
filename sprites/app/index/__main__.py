"""Sprite index command line (#356).

    python -m app.index build                 # rebuild from every source's current revision
    python -m app.index unmatched             # files no PokéAPI name was found for
    python -m app.index unmatched --known     # ...plus the expected ones (eggs, CAP, …), by reason
    python -m app.index coverage              # species missing an icon/front/HOME/artwork
    python -m app.index show garchomp-mega-z  # every indexed file for one Pokémon/form

``python -m app.importers import`` rebuilds the index after importing.
On the server: docker compose exec sprites python -m app.index ...
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter

from app.config import Settings
from app.index.build import KNOWN_GAPS, IndexBuildError, build_index, coverage, unmatched_rows
from app.index.db import connect, index_path


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.index", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build", help="rebuild the index")
    p_un = sub.add_parser("unmatched", help="list files with no PokéAPI name")
    p_un.add_argument("--source")
    p_un.add_argument("--known", action="store_true", help="also summarise expected extras")
    sub.add_parser("coverage", help="species missing a required kind")
    p_show = sub.add_parser("show", help="indexed files for one Pokémon/form")
    p_show.add_argument("key")
    args = parser.parse_args(argv)
    settings = settings or Settings()

    if args.command == "build":
        try:
            build_index(settings, log=lambda m: print(m, flush=True))
        except IndexBuildError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0

    path = index_path(settings.data_dir)
    if not path.is_file():
        print(f"error: no index at {path}; run: python -m app.index build", file=sys.stderr)
        return 1
    conn = connect(path)

    if args.command == "unmatched":
        rows = unmatched_rows(conn, source=args.source, known=False)
        for r in rows:
            guess = f"  (guess: {r['guess']})" if r["guess"] else ""
            print(f"{r['source_id']}: {r['path']}: {r['reason']}{guess}")
        print(f"{len(rows)} unmatched" + ("" if rows else " (everything is matched or a known extra)"))
        if args.known:
            known = Counter((r["source_id"], r["reason"])
                            for r in unmatched_rows(conn, source=args.source, known=True))
            print("known extras (no PokéAPI name expected):")
            for (src, reason), n in sorted(known.items()):
                print(f"  {src}: {n:5}  {reason}")
        return 1 if rows else 0

    if args.command == "coverage":
        names = dict(conn.execute(
            "SELECT species_id, key FROM pokemon_key WHERE is_default = 1 ORDER BY key DESC"))
        gaps = coverage(conn)
        undocumented = 0
        for sp, kinds in sorted(gaps.items()):
            for kind in kinds:
                note = KNOWN_GAPS.get((sp, kind))
                undocumented += note is None
                print(f"#{sp:<4} {names.get(sp, '?'):28} no {kind:12}" + (f"  known: {note}" if note else ""))
        total = conn.execute("SELECT COUNT(DISTINCT species_id) FROM pokemon_key").fetchone()[0]
        print(f"{total - len(gaps)} of {total} species have every kind; "
              f"{undocumented} undocumented gap(s)")
        return 1 if undocumented else 0

    if args.command == "show":
        rows = conn.execute(
            "SELECT a.source_id, s.revision, a.path, a.kind, a.gen, a.game, a.style, a.shiny,"
            " a.female, a.bonus, a.width, a.height, ak.match FROM asset_key ak"
            " JOIN asset a ON a.id = ak.asset_id JOIN source s ON s.id = a.source_id"
            " WHERE ak.pokemon_key = ? ORDER BY a.kind, a.source_id, a.gen, a.path", (args.key,)).fetchall()
        for r in rows:
            flags = " ".join(f for f, on in (("shiny", r["shiny"]), ("female", r["female"]),
                                              ("bonus", r["bonus"]), ("manual", r["match"] == "manual")) if on)
            where = " ".join(str(x) for x in (f"gen{r['gen']}" if r["gen"] else "", r["game"] or "",
                                               r["style"]) if x)
            print(f"{r['kind']:12} {r['source_id']:10} {where:40} {r['width']}x{r['height']} {flags:18} "
                  f"files/{r['source_id']}/{r['revision']}/{r['path']}")
        print(f"{len(rows)} files for {args.key}")
        return 0 if rows else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
