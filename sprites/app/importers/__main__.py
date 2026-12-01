"""Sprite import command line (#354, #355).

    python -m app.importers import pokeapi showdown # named sources
    python -m app.importers import --all            # every enabled source
    python -m app.importers import pokeapi --force  # rebuild even if up to date
                                                    # (showdown: also accept a folder
                                                    # that lost >10% of its files)
    python -m app.importers status
    python -m app.importers prune [--dry-run]       # keep current + previous only

A successful import that changes a source prunes it automatically, and the
sprite index (#356) is rebuilt after any import that changed something
(--no-index skips that; python -m app.index build runs it on its own).

On the server: docker compose exec sprites python -m app.importers ...
"""

from __future__ import annotations

import argparse
import sys

from app.config import Settings
from app.importers import git_import, showdown_import
from app.importers.common import SourceImportError
from app.importers.revisions import RevisionStore
from app.importers.sources import GitSource, ShowdownSource, load_sources
from app.index.build import build_index


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.importers", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_import = sub.add_parser("import", help="import sources")
    p_import.add_argument("sources", nargs="*")
    p_import.add_argument("--all", action="store_true", help="every enabled source")
    p_import.add_argument("--force", action="store_true", help="rebuild even if up to date")
    p_import.add_argument("--no-prune", action="store_true",
                          help="keep older revisions and clone objects after importing")
    p_import.add_argument("--no-index", action="store_true",
                          help="don't rebuild the sprite index afterwards")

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

    def log(msg: str) -> None:
        print(msg, flush=True)

    if args.command == "import":
        if args.all == bool(args.sources):
            parser.error("name one or more sources, or pass --all")
        unknown = [s for s in args.sources if s not in sources]
        if unknown:
            parser.error(f"unknown source(s): {', '.join(unknown)} (known: {', '.join(sources)})")
        names = [n for n, s in sources.items() if s.enabled] if args.all else args.sources
        failed = []
        changed = False
        for name in names:
            source = sources[name]
            importer = (showdown_import.import_showdown if isinstance(source, ShowdownSource)
                        else git_import.import_git_source)
            try:
                result = importer(settings, source, force=args.force, prune=not args.no_prune, log=log)
                changed |= result.status == "imported"
            except SourceImportError as exc:
                print(f"error: {exc}", file=sys.stderr)
                failed.append(name)
        if changed and not args.no_index:
            # The imports themselves succeeded, so an index problem (e.g. the
            # PokéAPI names aren't imported yet) is a warning, not a failure.
            try:
                build_index(settings, log=log)
            except SourceImportError as exc:
                print(f"warning: {exc}", file=sys.stderr)
        if failed:
            print(f"failed: {', '.join(failed)} (their current revisions are unchanged)", file=sys.stderr)
            return 1
        return 0

    if args.command == "status":
        for name, source in sources.items():
            state = RevisionStore(settings, name).load_state()
            flag = "" if source.enabled else " (disabled)"
            if isinstance(source, GitSource):
                print(f"{name}{flag}: {source.repo} @ {source.ref}")
            else:
                n = len(source.folders)
                print(f"{name}{flag}: {source.base_url} ({n} folder{'' if n == 1 else 's'})")
            for label, info in (("current", state.current), ("previous", state.previous)):
                if info:
                    print(f"  {label:8} {info.revision}  {info.file_count} files, "
                          f"{info.bytes / 1e6:.1f} MB, imported {info.imported_at}")
                elif label == "current":
                    print("  never imported")
        return 0

    if args.command == "prune":
        failed = []
        for name, source in sources.items():
            if args.dry_run:
                for p in RevisionStore(settings, name).prunable():
                    print(f"{name}: would remove {p.relative_to(settings.data_dir).as_posix()}")
                continue
            module = showdown_import if isinstance(source, ShowdownSource) else git_import
            try:
                module.prune_source(settings, name, log=log)
            except SourceImportError as exc:
                print(f"error: {exc}", file=sys.stderr)
                failed.append(name)
        return 1 if failed else 0

    return 2  # unreachable: argparse requires a command


if __name__ == "__main__":
    sys.exit(main())
