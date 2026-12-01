"""Run imports the way the CLI and the admin API both do (#357): each named
source with its importer, then one index rebuild if anything changed.
With ``DISCORD_WEBHOOK_URL`` set, each run also posts to Discord when it
starts, for each source that fails, when it finishes, and if it crashes."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from app.config import Settings
from app.importers import git_import, showdown_import
from app.importers.common import SourceImportError
from app.importers.sources import ShowdownSource, load_sources
from app.index.build import build_index
from app.notify import GREEN, ORANGE, RED, Notifier, code_block


@dataclass
class RunResult:
    imported: list[str] = field(default_factory=list)
    up_to_date: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)  # source → error
    index: str = "not needed"  # "rebuilt", "not needed", "skipped", or a warning

    @property
    def changed(self) -> bool:
        return bool(self.imported)


def resolve_names(settings: Settings, names: list[str] | None) -> list[str]:
    """``None`` = every enabled source. Raises ValueError for an unknown name
    (or a broken sources.toml)."""
    sources = load_sources(settings.data_dir)
    if names is None:
        return [n for n, s in sources.items() if s.enabled]
    unknown = [n for n in names if n not in sources]
    if unknown:
        raise ValueError(f"unknown source(s): {', '.join(unknown)} (known: {', '.join(sources)})")
    return names


def run_imports(settings: Settings, names: list[str], *, force: bool = False, prune: bool = True,
                index: bool = True, log: Callable[[str], None] = print,
                warn: Callable[[str], None] | None = None, trigger: str = "command line",
                notifier: Notifier | None = None) -> RunResult:
    warn = warn or log
    notifier = notifier or Notifier(settings)

    def notify(*args, **kwargs) -> None:
        problem = notifier.send(*args, **kwargs)
        if problem:
            warn(problem)

    notify("Sprite import started", fields={
        "Sources": ", ".join(names), "Started from": trigger, **({"Force": "yes"} if force else {})})
    started = time.monotonic()
    try:
        result = _run(settings, names, force=force, prune=prune, index=index, log=log, warn=warn,
                      notify=notify)
    except Exception as exc:
        notify("Sprite import crashed", code_block(f"{exc.__class__.__name__}: {exc}"), color=RED,
               fields={"Sources": ", ".join(names)})
        raise
    failed = bool(result.failed) or result.index.startswith("warning")
    notify("Sprite import finished" + (" with errors" if failed else ""), color=ORANGE if failed else GREEN,
           fields={
               "Imported": ", ".join(result.imported) or "none",
               "Up to date": ", ".join(result.up_to_date) or "none",
               **({"Failed": ", ".join(result.failed)} if result.failed else {}),
               "Index": result.index,
               "Took": _duration(time.monotonic() - started),
           })
    return result


def _duration(seconds: float) -> str:
    minutes, secs = divmod(round(seconds), 60)
    return f"{minutes} min {secs} s" if minutes else f"{secs} s"


def _run(settings: Settings, names: list[str], *, force: bool, prune: bool, index: bool,
         log: Callable[[str], None], warn: Callable[[str], None], notify: Callable) -> RunResult:
    sources = load_sources(settings.data_dir)
    result = RunResult()
    for name in names:
        source = sources[name]
        importer = (showdown_import.import_showdown if isinstance(source, ShowdownSource)
                    else git_import.import_git_source)
        try:
            outcome = importer(settings, source, force=force, prune=prune, log=log)
        except SourceImportError as exc:
            warn(f"error: {exc}")
            result.failed[name] = str(exc)
            notify(f"Sprite import error: {name}", code_block(str(exc)) +
                   "\nIts current revision is unchanged.", color=RED)
            continue
        (result.imported if outcome.status == "imported" else result.up_to_date).append(name)
    if result.changed:
        if not index:
            result.index = "skipped"
        else:
            # The imports themselves succeeded, so an index problem (e.g. the
            # PokéAPI names aren't imported yet) is a warning, not a failure.
            try:
                build_index(settings, log=log)
                result.index = "rebuilt"
            except SourceImportError as exc:
                warn(f"warning: {exc}")
                result.index = f"warning: {exc}"
    return result
