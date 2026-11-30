"""Pieces shared by every importer: errors, results, the per-source lock and
revision pruning (#354, #355)."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from app.config import Settings
from app.importers.revisions import Diff, RevisionInfo, RevisionStore


class SourceImportError(RuntimeError):
    """An import failed; the current revision is left untouched."""


@dataclass
class ImportResult:
    source: str
    status: str  # "imported" | "up-to-date"
    info: RevisionInfo
    diff: Diff | None = None


def lock_path(settings: Settings, name: str) -> Path:
    return settings.data_dir / "imports" / f".{name}.lock"


@contextlib.contextmanager
def lock(path: Path) -> Iterator[None]:
    """One import per source at a time. Uses flock where available (Linux,
    i.e. the container), so a crashed import never leaves a stale lock."""
    try:
        import fcntl
    except ImportError:  # Windows dev machine: no cross-process lock
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SourceImportError(f"another import of {path.stem.lstrip('.')} is already running") from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def prune_revisions(
    settings: Settings, store: RevisionStore, log: Callable[[str], None]
) -> list[Path]:
    """Delete revisions other than current and previous. Caller holds the lock."""
    removed = store.prune()
    for p in removed:
        log(f"{store.source}: removed {p.relative_to(settings.data_dir).as_posix()}")
    return removed
