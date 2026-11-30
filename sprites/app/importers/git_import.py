"""Importer for git-hosted sprite sources (#354).

Each source keeps a shallow, blob-less, sparse clone at <DATA_DIR>/git/<name>:
only the selected folders' files are ever downloaded, history is never
fetched, and a later import downloads only blobs that changed upstream.
The checked-out files are then published as files/<name>/<revision>/ with
the short commit SHA as the revision.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from app.config import Settings
from app.importers.revisions import Diff, RevisionInfo, RevisionStore
from app.importers.sources import GitSource

REVISION_LEN = 12


class SourceImportError(RuntimeError):
    """An import failed; the current revision is left untouched."""


@dataclass
class ImportResult:
    source: str
    status: str  # "imported" | "up-to-date"
    info: RevisionInfo
    diff: Diff | None = None


def selection_fingerprint(source: GitSource) -> str:
    """Changes when the include/exclude rules change, so a config edit
    re-imports the same commit with the new folder set."""
    lines = [f"{'+' if inc else '-'}{p}" for p, inc in source.rules()]
    # Appended only when set, so sources without name exclusions keep the
    # fingerprint they were first imported with.
    lines += [f"!{name}/" for name in source.exclude_names]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:12]


def import_git_source(
    settings: Settings,
    source: GitSource,
    *,
    force: bool = False,
    prune: bool = True,
    log: Callable[[str], None] = print,
) -> ImportResult:
    """Import ``source``. After a successful import that changed something,
    old revisions and the clone's stale objects are pruned (``prune=False``
    keeps them)."""
    store = RevisionStore(settings, source.name)
    workdir = settings.data_dir / "git" / source.name

    with _lock(_lock_path(settings, source.name)):
        commit = resolve_commit(source)
        revision = commit[:REVISION_LEN]
        selection = selection_fingerprint(source)
        current = store.load_state().current
        if (
            not force
            and current is not None
            and store.is_current(revision)
            and current.selection == selection
        ):
            log(f"{source.name}: up to date at {revision}")
            return ImportResult(source.name, "up-to-date", current)

        log(f"{source.name}: fetching {revision} ({source.ref})")
        checkout(source, commit, workdir)
        paths = selected_files(source, workdir)
        if not paths:
            raise SourceImportError(
                f"{source.name}: no files matched the include/exclude rules at {revision}; "
                "check the folder names (see sources.toml)"
            )
        log(f"{source.name}: publishing {len(paths)} files")
        info, diff = store.publish(revision, commit, workdir, paths, selection=selection)
        log(f"{source.name}: now at {revision} ({info.file_count} files, {info.bytes / 1e6:.1f} MB)")
        # A first import is all additions; listing them says nothing.
        log(diff.summary(sample=0 if current is None else 10))
        if prune:
            _prune(settings, store, source.name, log)
        return ImportResult(source.name, "imported", info, diff)


def prune_source(settings: Settings, name: str, *, log: Callable[[str], None] = print) -> list[Path]:
    """Delete revisions other than current and previous, and drop objects of
    older commits from the source's clone. Waits for no one: fails if an
    import of the source is running."""
    with _lock(_lock_path(settings, name)):
        return _prune(settings, RevisionStore(settings, name), name, log)


def _prune(settings: Settings, store: RevisionStore, name: str, log: Callable[[str], None]) -> list[Path]:
    removed = store.prune()
    for p in removed:
        log(f"{name}: removed {p.relative_to(settings.data_dir).as_posix()}")
    prune_clone(settings, name)
    return removed


def resolve_commit(source: GitSource) -> str:
    """Full commit SHA the source's ref points at upstream."""
    if source.pinned:
        return source.ref.lower()
    out = _git(["ls-remote", source.repo, f"refs/heads/{source.ref}"])
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        if ref == f"refs/heads/{source.ref}":
            return sha
    raise SourceImportError(f"{source.name}: branch {source.ref!r} not found in {source.repo}")


def checkout(source: GitSource, commit: str, workdir: Path) -> None:
    """Make ``workdir`` a sparse checkout of exactly ``commit``."""
    if not _is_clone_of(workdir, source.repo):
        if workdir.exists():
            shutil.rmtree(workdir)
        workdir.mkdir(parents=True)
        _git(["init", "-q"], cwd=workdir)
        _git(["remote", "add", "origin", source.repo], cwd=workdir)

    _git(["config", "core.sparseCheckout", "true"], cwd=workdir)
    _git(["config", "core.sparseCheckoutCone", "false"], cwd=workdir)
    sparse_file = workdir / ".git" / "info" / "sparse-checkout"
    sparse_file.parent.mkdir(parents=True, exist_ok=True)
    sparse_file.write_text("\n".join(source.sparse_patterns()) + "\n", encoding="utf-8")

    # --depth 1: no history. --filter=blob:none: file contents are fetched
    # lazily by checkout, and only for paths the sparse patterns select.
    _git(["fetch", "-q", "--depth", "1", "--filter=blob:none", "--no-tags", "origin", commit], cwd=workdir)
    _git(["checkout", "-q", "--force", "--detach", commit], cwd=workdir)
    # Apply the patterns to the whole tree, so files deselected by a config
    # change since the last import leave the working tree too.
    _git(["sparse-checkout", "reapply"], cwd=workdir)


def prune_clone(settings: Settings, name: str) -> None:
    """Drop objects of commits no longer checked out from a source's clone
    (each import fetches a new commit; the old one's blobs stay until now)."""
    workdir = settings.data_dir / "git" / name
    if (workdir / ".git").is_dir():
        _git(["reflog", "expire", "--expire=now", "--all"], cwd=workdir)
        _git(["gc", "-q", "--prune=now"], cwd=workdir)


def selected_files(source: GitSource, workdir: Path) -> list[str]:
    """Checked-out tracked files that the source's rules select."""
    out = _git(["ls-files", "-t", "-z"], cwd=workdir)
    paths = []
    for entry in out.split("\0"):
        # "H <path>" = in the working tree; "S <path>" = skipped by sparse.
        if entry.startswith("H ") and source.selects(entry[2:]):
            paths.append(entry[2:])
    return paths


def _lock_path(settings: Settings, name: str) -> Path:
    return settings.data_dir / "imports" / f".{name}.lock"


def _is_clone_of(workdir: Path, repo: str) -> bool:
    if not (workdir / ".git").is_dir():
        return False
    try:
        return _git(["remote", "get-url", "origin"], cwd=workdir).strip() == repo
    except SourceImportError:
        return False


def _git(args: list[str], cwd: Path | None = None) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        proc = subprocess.run(
            ["git", "-c", "advice.detachedHead=false", "-c", "core.quotePath=false", *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except FileNotFoundError:
        raise SourceImportError("git is not installed") from None
    if proc.returncode != 0:
        raise SourceImportError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


@contextlib.contextmanager
def _lock(path: Path) -> Iterator[None]:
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
