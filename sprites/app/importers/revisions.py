"""Publishing imported files as immutable revisions (#354).

Layout under the data dir:

    files/<source>/<revision>/<original path>    served at /files/...
    imports/<source>.json                        current + previous revision
    imports/<source>/<revision>.json             manifest: path -> [sha256, size]

A revision folder is built next to its final name and renamed into place
when complete, so a served revision is never half-written. Files that are
unchanged since the current revision are hard-linked to it instead of copied,
so keeping the previous revision costs almost no extra disk.

Not git-specific: the Showdown importer (#355) publishes through the same code.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from app.config import Settings

STAGING_PREFIX = ".staging-"


@dataclass(frozen=True)
class RevisionInfo:
    revision: str  # folder name under files/<source>/
    upstream: str  # full upstream identifier (git commit SHA; Showdown: listing fingerprint)
    imported_at: str
    file_count: int
    bytes: int
    # Fingerprint of the folder rules the revision was built with; a config
    # change re-imports the same upstream revision.
    selection: str = ""


@dataclass
class Diff:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    unchanged: int = 0

    def summary(self, sample: int = 10) -> str:
        lines = [
            f"  added {len(self.added)}, removed {len(self.removed)}, "
            f"changed {len(self.changed)}, unchanged {self.unchanged}"
        ]
        if sample <= 0:
            return lines[0]
        for label, paths in (("+", self.added), ("-", self.removed), ("~", self.changed)):
            for p in paths[:sample]:
                lines.append(f"    {label} {p}")
            if len(paths) > sample:
                lines.append(f"    {label} ... {len(paths) - sample} more")
        return "\n".join(lines)


@dataclass
class SourceState:
    current: RevisionInfo | None = None
    previous: RevisionInfo | None = None

    def kept(self) -> set[str]:
        return {r.revision for r in (self.current, self.previous) if r}


class RevisionStore:
    def __init__(self, settings: Settings, source: str):
        self.source = source
        self.source_dir = settings.files_dir / source
        self.meta_dir = settings.data_dir / "imports"
        self.state_path = self.meta_dir / f"{source}.json"
        self.manifest_dir = self.meta_dir / source

    # ── state ────────────────────────────────────────────────────────────────

    def load_state(self) -> SourceState:
        if not self.state_path.is_file():
            return SourceState()
        raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        return SourceState(
            current=RevisionInfo(**raw["current"]) if raw.get("current") else None,
            previous=RevisionInfo(**raw["previous"]) if raw.get("previous") else None,
        )

    def _save_state(self, state: SourceState) -> None:
        _write_json(self.state_path, {
            "current": asdict(state.current) if state.current else None,
            "previous": asdict(state.previous) if state.previous else None,
        })

    def load_manifest(self, revision: str) -> dict[str, list]:
        path = self.manifest_dir / f"{revision}.json"
        if not path.is_file():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def is_current(self, revision: str) -> bool:
        current = self.load_state().current
        return bool(current and current.revision == revision and (self.source_dir / revision).is_dir())

    # ── publish ──────────────────────────────────────────────────────────────

    def publish(
        self,
        revision: str,
        upstream: str,
        root: Path,
        paths: list[str],
        *,
        selection: str = "",
        link_from_root: bool = False,
    ) -> tuple[RevisionInfo, Diff]:
        """Copy ``paths`` (relative to ``root``) into files/<source>/<revision>/
        and make it the current revision. The old current becomes previous.

        ``link_from_root``: hard-link new files from ``root`` instead of
        copying them. Only for a ``root`` whose files are replaced, never
        modified in place (the Showdown mirror writes a temp file and renames
        it), or a later update would change a published revision."""
        state = self.load_state()
        base = state.current
        base_manifest = self.load_manifest(base.revision) if base else {}
        base_dir = self.source_dir / base.revision if base else None

        manifest: dict[str, list] = {}
        staging = self.source_dir / f"{STAGING_PREFIX}{revision}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)

        total = 0
        for rel in sorted(paths):
            src = root / rel
            digest, size = _hash(src)
            manifest[rel] = [digest, size]
            total += size
            dest = staging / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            old = base_manifest.get(rel)
            if old and old[0] == digest and base_dir is not None:
                try:
                    os.link(base_dir / rel, dest)
                    continue
                except OSError:
                    pass  # different filesystem, or the old file is gone: copy
            if link_from_root:
                try:
                    os.link(src, dest)
                    continue
                except OSError:
                    pass
            shutil.copy2(src, dest)

        final = self.source_dir / revision
        if final.exists():
            # Re-publishing a revision that is still on disk (e.g. pinning
            # back to the previous one): replace it with the fresh build.
            shutil.rmtree(final)
        _rename_with_retry(staging, final)

        _write_json(self.manifest_dir / f"{revision}.json", manifest)
        info = RevisionInfo(
            revision=revision,
            upstream=upstream,
            imported_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            file_count=len(manifest),
            bytes=total,
            selection=selection,
        )
        previous = base if base and base.revision != revision else state.previous
        self._save_state(SourceState(current=info, previous=previous))
        return info, diff_manifests(base_manifest, manifest)

    # ── prune ────────────────────────────────────────────────────────────────

    def prunable(self) -> list[Path]:
        """Revision folders and leftovers that are neither current nor previous."""
        kept = self.load_state().kept()
        out: list[Path] = []
        if self.source_dir.is_dir():
            out += [p for p in sorted(self.source_dir.iterdir()) if p.is_dir() and p.name not in kept]
        if self.manifest_dir.is_dir():
            out += [p for p in sorted(self.manifest_dir.glob("*.json")) if p.stem not in kept]
        return out

    def prune(self) -> list[Path]:
        removed = self.prunable()
        for p in removed:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        return removed


def diff_manifests(old: dict[str, list], new: dict[str, list]) -> Diff:
    old_keys, new_keys = set(old), set(new)
    common = old_keys & new_keys
    changed = sorted(p for p in common if old[p][0] != new[p][0])
    return Diff(
        added=sorted(new_keys - old_keys),
        removed=sorted(old_keys - new_keys),
        changed=changed,
        unchanged=len(common) - len(changed),
    )


RENAME_WAIT_SECONDS = 300.0


def _rename_with_retry(src: Path, dest: Path, timeout: float = RENAME_WAIT_SECONDS) -> None:
    """Rename a folder, retrying on PermissionError for up to ``timeout`` seconds.

    On a Windows-hosted data folder (Docker Desktop bind mount, or running
    natively) a folder can't be renamed while any program holds a file in it
    open, and Defender or an editor's file watcher opens freshly written
    files. The lock clears on its own, but with 50k new files that took
    longer than 16 s, so wait minutes rather than seconds. Linux never hits
    this, so the wait costs nothing there.
    """
    deadline = time.monotonic() + timeout
    delay = 0.25
    warned = False
    while True:
        try:
            src.rename(dest)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            if not warned:
                print(
                    f"{src.name}: a file in it is open in another program (antivirus or a file "
                    f"watcher?); retrying the rename for up to {timeout / 60:.0f} min",
                    file=sys.stderr,
                    flush=True,
                )
                warned = True
            time.sleep(delay)
            delay = min(delay * 2, 5.0)


def _hash(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
