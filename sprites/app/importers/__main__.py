"""Sprite import command line (#354).

    python -m app.importers import pokeapi koenig   # named sources
    python -m app.importers import --all            # every enabled source
    python -m app.importers import pokeapi --force  # rebuild even if up to date
    python -m app.importers status
    python -m app.importers prune [--dry-run]       # keep current + previous only

On the server: docker compose exec sprites python -m app.importers ...
"""

from __future__ import annotations

import argparse
import sys

from app.config import Settings
from app.importers.git_import import SourceImportError, import_git_source, prune_clone
from app.importers.revisions import RevisionStore
from app.importers.sources import load_sources


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.importers", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_import = sub.add_parser("import", help="import sources")
    p_import.add_argument("sources", nargs="*")
    p_import.add_argument("--all", action="store_true", help="every enabled source")
    p_import.add_argument("--force", action="store_true", help="rebuild even if up to date")

    sub.add_parser("status", help="show each source's current and previous revision")

    p_prune = sub.add_parser("prune", help="delete revisions other than current and previous")
    p_prune.add_argument("--dry-run", action="store_true")

    args = parser.parse_args(argv)
    settings = settings or Settings()
    try:
        sources = load_sources(settings.data_dir)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.command == "import":
        if args.all == bool(args.sources):
            parser.error("name one or more sources, or pass --all")
        unknown = [s for s in args.sources if s not in sources]
        if unknown:
            parser.error(f"unknown source(s): {', '.join(unknown)} (known: {', '.join(sources)})")
        names = [n for n, s in sources.items() if s.enabled] if args.all else args.sources
        failed = []
        for name in names:
            try:
                import_git_source(settings, sources[name], force=args.force,
                                  log=lambda msg: print(msg, flush=True))
            except SourceImportError as exc:
                print(f"error: {exc}", file=sys.stderr)
                failed.append(name)
        if failed:
            print(f"failed: {', '.join(failed)} (their current revisions are unchanged)", file=sys.stderr)
            return 1
        return 0

    if args.command == "status":
        for name, source in sources.items():
            state = RevisionStore(settings, name).load_state()
            flag = "" if source.enabled else " (disabled)"
            print(f"{name}{flag}: {source.repo} @ {source.ref}")
            for label, info in (("current", state.current), ("previous", state.previous)):
                if info:
                    print(f"  {label:8} {info.revision}  {info.file_count} files, "
                          f"{info.bytes / 1e6:.1f} MB, imported {info.imported_at}")
                elif label == "current":
                    print("  never imported")
        return 0

    if args.command == "prune":
        verb = "would remove" if args.dry_run else "removed"
        for name in sources:
            store = RevisionStore(settings, name)
            paths = store.prunable() if args.dry_run else store.prune()
            for p in paths:
                print(f"{name}: {verb} {p.relative_to(settings.data_dir)}")
            if not args.dry_run:
                prune_clone(settings, name)
        return 0

    return 2  # unreachable: argparse requires a command


if __name__ == "__main__":
    sys.exit(main())
