"""Sprite lookup command line (#357).

    python -m app.lookup resolve xerneas --gen 5     # chosen file per SpriteUrlsFull field
    python -m app.lookup resolve xerneas --explain   # ...and the rule that chose it
    python -m app.lookup prefs export [FILE]         # database → YAML (stdout by default)
    python -m app.lookup prefs load [FILE]           # YAML → database (default: the repo's preferences.yaml)
    python -m app.lookup snapshot [-v]               # compare with the backend's URLs before #358

On the server: docker compose exec sprites python -m app.lookup ...
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.config import Settings
from app.index.db import connect, index_path
from app.lookup import prefs as prefs_mod
from app.lookup.chooser import Chooser
from app.lookup.snapshot import compare, summary


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.lookup", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_res = sub.add_parser("resolve", help="chosen file per field for one Pokémon/form")
    p_res.add_argument("key")
    p_res.add_argument("--gen", type=int, choices=range(1, 10))
    p_res.add_argument("--explain", action="store_true", help="show the rule behind each choice")
    p_prefs = sub.add_parser("prefs", help="export or load the preferences")
    p_prefs.add_argument("action", choices=("export", "load"))
    p_prefs.add_argument("file", nargs="?", type=Path)
    p_snap = sub.add_parser("snapshot", help="compare with the backend's sprite URLs")
    p_snap.add_argument("-v", "--verbose", action="store_true", help="list every field, not just differences")
    args = parser.parse_args(argv)
    settings = settings or Settings()

    path = index_path(settings.data_dir)
    if not path.is_file():
        print(f"error: no index at {path}; run: python -m app.index build", file=sys.stderr)
        return 1
    conn = connect(path)
    if prefs_mod.ensure_seeded(conn):
        print(f"preferences: seeded from {prefs_mod.DEFAULT_YAML.name}", file=sys.stderr)

    if args.command == "prefs":
        if args.action == "export":
            text = prefs_mod.to_yaml(prefs_mod.load(conn))
            if args.file:
                args.file.write_text(text, encoding="utf-8", newline="\n")
            else:
                sys.stdout.write(text)
            return 0
        source = args.file or prefs_mod.DEFAULT_YAML
        try:
            loaded = prefs_mod.from_yaml(source.read_text(encoding="utf-8"))
        except (OSError, prefs_mod.PreferenceError) as exc:
            print(f"error: {source}: {exc}", file=sys.stderr)
            return 1
        prefs_mod.save(conn, loaded)
        print(f"preferences: loaded {source}")
        return 0

    chooser = Chooser(conn, prefs_mod.load(conn))

    if args.command == "resolve":
        if not chooser.is_key(args.key):
            print(f"error: {args.key!r} is not a PokéAPI Pokémon or form name", file=sys.stderr)
            return 1
        for name, choice in chooser.choose(args.key, args.gen).items():
            target = settings.file_url(choice.asset.file) if choice else "-"
            print(f"{name:26} {target}" + (f"  [{choice.why}]" if args.explain and choice else ""))
        return 0

    if args.command == "snapshot":
        report = compare(chooser)
        for row in report.rows:
            if args.verbose or row.outcome == "differ":
                print(row.line())
        for key in sorted(set(report.missing_keys)):
            print(f"missing  {key}: not a key in the index")
        print(summary(report))
        return 0 if report.ok else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
