"""Importer for Pokémon Showdown's published sprite folders (#355).

play.pokemonshowdown.com/sprites/<folder>/ serves a directory listing with
each file's name, size and modification time (UTC). The importer:

1. Fetches the listing of every configured folder (``?view=dir``: some
   folders default to a gallery view) and parses it strictly. Anything
   unexpected (a missing list, a row without a size or date, a name that
   doesn't match its link) fails the import before anything is published.
2. Keeps a mirror at <DATA_DIR>/mirror/<source>/ and downloads only files
   whose listed size or date changed since they were mirrored, with
   If-None-Match / If-Modified-Since. Each download is checked against the
   listed size (or, for an image Cloudflare Polish optimised, against the
   original size Cloudflare reports). Requests are spaced ``request_interval`` apart, and 429/5xx
   responses are retried with backoff (honouring Retry-After).
3. Records progress in the mirror's state file as it goes, so an
   interrupted import resumes where it stopped.
4. Publishes the mirror as files/<source>/<revision>/ with the import date
   as the revision, hard-linking files so the mirror costs no extra disk.

A listing whose fingerprint (every name, size and date) matches the current
revision means nothing changed upstream: the import does nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable
from urllib.parse import unquote

import httpx

from app.config import Settings
from app.importers.common import ImportResult, SourceImportError, lock, lock_path, prune_revisions
from app.importers.revisions import RevisionStore
from app.importers.sources import ShowdownSource

LISTING_QUERY = "?view=dir"
STATE_FILE = ".mirror-state.json"
# Save the mirror state after this many downloads, so a crash loses little.
STATE_SAVE_EVERY = 200
# A folder that loses more than this share of its files since the current
# revision is treated as a broken listing, not a real upstream change.
MAX_SHRINK = 0.10
MAX_ATTEMPTS = 5
MAX_RETRY_AFTER = 300.0

# Cloudflare Polish header, e.g. "ok, orig_size=107492".
_POLISHED_RE = re.compile(r"\borig_size=(\d+)\b")
_SIZE_RE = re.compile(r"^(\d+(?:\.(\d+))?) (bytes|KiB|MiB|GiB)$")
_MTIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
_UNITS = {"bytes": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3}
# Not allowed in Windows file names (the data folder may be a Windows bind
# mount), plus the path separators.
_UNPORTABLE = set('<>:"/\\|?*')


class ListingFormatError(SourceImportError):
    """A folder listing didn't look like the format this importer knows."""


@dataclass(frozen=True)
class Entry:
    """One file in a folder listing."""

    name: str  # decoded file name, e.g. "unown-!.gif"
    href: str  # link as listed, relative to the folder, e.g. "unown-%21.gif"
    size: str  # as listed, e.g. "535 bytes" or "1.13 KiB"
    mtime: str  # as listed, UTC, e.g. "2023-05-07 20:44:14"


@dataclass
class Listing:
    folder: str
    files: list[Entry]
    subfolders: list[str] = field(default_factory=list)


@dataclass
class Selection:
    """What a set of listings means for the mirror."""

    entries: dict[str, tuple[str, Entry]]  # "<folder>/<name>" -> (folder, entry)
    skipped: list[tuple[str, str]]  # ("<folder>/<name>", reason)
    counts: dict[str, int]  # folder -> files listed


# ── listing parser ───────────────────────────────────────────────────────────


class _ListingParser(HTMLParser):
    """Collects the rows of ``<ul class="dirlist">``. Each row is
    ``<a class="row" href="./x.png"><i class="icon fa ..."></i>
    <code class="filename">x.png</code><em class="filesize">535 bytes</em>
    <small class="filemtime">2023-05-07 20:44:14</small></a>``."""

    _FIELDS = {"code": "filename", "em": "filesize", "small": "filemtime"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.dirlists = 0
        self.rows: list[dict[str, str]] = []
        self._ul_depth = 0  # depth of <ul> nesting inside the dirlist
        self._row: dict[str, str] | None = None
        self._field: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        if tag == "ul":
            if self._ul_depth:
                self._ul_depth += 1
            elif "dirlist" in classes:
                self.dirlists += 1
                self._ul_depth = 1
            return
        if not self._ul_depth:
            return
        if tag == "a" and "row" in classes:
            self._row = {"href": a.get("href", "")}
        elif self._row is not None and tag == "i" and "icon" in classes:
            self._row["icon"] = a.get("class", "")
        elif self._row is not None and tag in self._FIELDS and self._FIELDS[tag] in classes:
            self._field = self._FIELDS[tag]
            self._row.setdefault(self._field, "")

    def handle_data(self, data: str) -> None:
        if self._row is not None and self._field:
            self._row[self._field] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "ul" and self._ul_depth:
            self._ul_depth -= 1
        elif self._row is not None and tag in self._FIELDS:
            self._field = None
        elif self._row is not None and tag == "a":
            self.rows.append({k: v.strip() for k, v in self._row.items()})
            self._row = None
            self._field = None


def parse_listing(html: str, folder: str) -> Listing:
    """Files (and subfolders) in a Showdown folder listing. Raises
    ListingFormatError on anything unexpected."""

    def fail(msg: str) -> ListingFormatError:
        return ListingFormatError(f"showdown listing for {folder}/ changed format: {msg}")

    parser = _ListingParser()
    parser.feed(html)
    parser.close()
    if parser.dirlists != 1:
        raise fail(f'expected one <ul class="dirlist">, found {parser.dirlists}')

    listing = Listing(folder=folder, files=[])
    seen: set[str] = set()
    for row in parser.rows:
        href = row.get("href", "")
        if not href.startswith("./") or len(href) <= 2:
            raise fail(f"unexpected link {href!r}")
        name = unquote(href[2:])
        if "fa-folder" in row.get("icon", ""):
            listing.subfolders.append(name.rstrip("/"))
            continue
        missing = [f for f in ("filename", "filesize", "filemtime") if f not in row]
        if missing:
            raise fail(f"row {href!r} has no {', '.join(missing)}")
        if row["filename"] != name:
            raise fail(f"link {href!r} doesn't match file name {row['filename']!r}")
        if not _SIZE_RE.match(row["filesize"]):
            raise fail(f"unexpected size {row['filesize']!r} for {name!r}")
        if not _MTIME_RE.match(row["filemtime"]):
            raise fail(f"unexpected date {row['filemtime']!r} for {name!r}")
        if name in seen:
            raise fail(f"{name!r} is listed twice")
        seen.add(name)
        listing.files.append(Entry(name=name, href=href[2:], size=row["filesize"], mtime=row["filemtime"]))
    return listing


def size_matches(listed: str, actual: int) -> bool:
    """Whether ``actual`` bytes fits a listed size like "1.13 KiB" (rounded
    to the shown precision; one step of slack for truncation)."""
    m = _SIZE_RE.match(listed)
    if not m:
        return False
    value, decimals, unit = float(m.group(1)), len(m.group(2) or ""), _UNITS[m.group(3)]
    if unit == 1:
        return actual == int(value)
    step = 10**-decimals * unit
    return abs(actual - value * unit) <= step


def _unportable_reason(name: str) -> str | None:
    if name in (".", "..") or not name:
        return "not a file name"
    if any(c in _UNPORTABLE or ord(c) < 32 for c in name):
        return "has characters Windows file names can't hold"
    if name.endswith((".", " ")):
        return "ends with a dot or space (not portable)"
    return None


def select(listings: list[Listing]) -> Selection:
    """Files to mirror. Names that can't be stored on every filesystem the
    data folder may live on are skipped and reported, so a revision's
    contents never depend on the host: unportable characters, and names that
    differ from another in the folder only by case (``unown-L.gif`` next to
    ``unown-l.gif``; the lowercase one, Showdown's ID form, is kept)."""
    entries: dict[str, tuple[str, Entry]] = {}
    skipped: list[tuple[str, str]] = []
    counts: dict[str, int] = {}
    for listing in listings:
        counts[listing.folder] = len(listing.files)
        by_lower: dict[str, list[Entry]] = {}
        for e in listing.files:
            by_lower.setdefault(e.name.lower(), []).append(e)
        for e in listing.files:
            path = f"{listing.folder}/{e.name}"
            reason = _unportable_reason(e.name)
            if reason is None:
                group = by_lower[e.name.lower()]
                if len(group) > 1:
                    keep = next((g for g in group if g.name == g.name.lower()), min(group, key=lambda g: g.name))
                    if e is not keep:
                        reason = f"differs from {keep.name!r} only by case"
            if reason:
                skipped.append((path, reason))
            else:
                entries[path] = (listing.folder, e)
    return Selection(entries=entries, skipped=sorted(skipped), counts=counts)


def listing_fingerprint(selection: Selection) -> str:
    lines = sorted(f"{p}\t{e.size}\t{e.mtime}" for p, (_f, e) in selection.entries.items())
    return "listing-" + hashlib.sha256("\n".join(lines).encode()).hexdigest()[:16]


def selection_fingerprint(source: ShowdownSource) -> str:
    """Changes when the folder list or base URL changes, so a config edit
    re-imports even if no listing changed."""
    text = "\n".join([source.base_url.rstrip("/"), *sorted(source.folders)])
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# ── HTTP ─────────────────────────────────────────────────────────────────────


class _Http:
    """One keep-alive connection, requests spaced ``interval`` apart,
    transient failures retried with backoff."""

    def __init__(
        self,
        client: httpx.Client,
        interval: float,
        sleep: Callable[[float], None],
        clock: Callable[[], float],
    ):
        self.client = client
        self.interval = interval
        self.sleep = sleep
        self.clock = clock
        self._last: float | None = None
        self.requests = 0

    def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        delay = 2.0
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self._wait()
            try:
                self.requests += 1
                resp = self.client.get(url, headers=headers)
            except httpx.TransportError as exc:
                if attempt == MAX_ATTEMPTS:
                    raise SourceImportError(f"GET {url} failed: {exc}") from None
                self.sleep(delay)
                delay = min(delay * 2, 60.0)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == MAX_ATTEMPTS:
                    raise SourceImportError(f"GET {url}: HTTP {resp.status_code} after {attempt} attempts")
                self.sleep(_retry_after(resp) or delay)
                delay = min(delay * 2, 60.0)
                continue
            return resp
        raise AssertionError("unreachable")

    def _wait(self) -> None:
        now = self.clock()
        if self._last is not None:
            wait = self._last + self.interval - now
            if wait > 0:
                self.sleep(wait)
                now += wait
        self._last = now


def _retry_after(resp: httpx.Response) -> float | None:
    value = resp.headers.get("retry-after")
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError):
            return None
    return min(max(seconds, 0.0), MAX_RETRY_AFTER)


def make_client(source: ShowdownSource) -> httpx.Client:
    # No image/webp in Accept: Showdown is behind Cloudflare, which can
    # convert images to WebP for clients that advertise it.
    return httpx.Client(
        headers={"User-Agent": source.user_agent, "Accept": "image/png,image/gif,image/jpeg,text/html;q=0.9"},
        timeout=httpx.Timeout(30.0, connect=10.0),
        follow_redirects=False,
    )


# ── mirror ───────────────────────────────────────────────────────────────────


class Mirror:
    """Downloaded files plus what the listing said about each when it was
    fetched. State is written atomically, so it always describes files that
    are fully on disk."""

    def __init__(self, root: Path):
        self.root = root
        self.state_path = root / STATE_FILE
        self.state: dict[str, dict[str, str]] = {}
        if self.state_path.is_file():
            try:
                self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.state = {}  # unreadable: everything is re-checked

    def is_fresh(self, path: str, entry: Entry) -> bool:
        st = self.state.get(path)
        return bool(
            st and st.get("size") == entry.size and st.get("mtime") == entry.mtime and (self.root / path).is_file()
        )

    def conditional_headers(self, path: str) -> dict[str, str]:
        st = self.state.get(path)
        if not st or not (self.root / path).is_file():
            return {}
        headers = {}
        if st.get("etag"):
            headers["If-None-Match"] = st["etag"]
        if st.get("last_modified"):
            headers["If-Modified-Since"] = st["last_modified"]
        return headers

    def write(self, path: str, data: bytes) -> None:
        dest = self.root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(data)
        # Replace, never rewrite in place: published revisions hard-link
        # mirror files, and must keep the old content.
        os.replace(tmp, dest)

    def record(
        self, path: str, entry: Entry, resp: httpx.Response | None, *, orig_size: int | None = None
    ) -> None:
        """``orig_size``: the upstream size of a file Cloudflare Polish
        optimised (the mirrored bytes are smaller than the listing says)."""
        st: dict = {"size": entry.size, "mtime": entry.mtime}
        old = self.state.get(path, {})
        if resp is not None and resp.status_code == 200:
            for key, header in (("etag", "etag"), ("last_modified", "last-modified")):
                if resp.headers.get(header):
                    st[key] = resp.headers[header]
            if orig_size is not None:
                st["orig_size"] = orig_size
        else:  # 304: the validators we sent, and the file we kept, still hold
            st.update({k: old[k] for k in ("etag", "last_modified", "orig_size") if k in old})
        self.state[path] = st

    def upstream_size(self, path: str) -> int:
        """Size of the mirrored file as upstream has it (before Polish)."""
        orig = self.state.get(path, {}).get("orig_size")
        return int(orig) if orig is not None else (self.root / path).stat().st_size

    def save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=0, sort_keys=True, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def remove_except(self, keep: set[str]) -> int:
        """Delete mirrored files (and their state) that are no longer selected."""
        removed = 0
        for path in list(self.state):
            if path not in keep:
                del self.state[path]
        if self.root.is_dir():
            for p in self.root.rglob("*"):
                if not p.is_file() or p.name.startswith(STATE_FILE.removesuffix(".json")):
                    continue
                rel = p.relative_to(self.root).as_posix()
                if rel not in keep:
                    p.unlink()
                    removed += 1
        return removed


# ── import ───────────────────────────────────────────────────────────────────


def import_showdown(
    settings: Settings,
    source: ShowdownSource,
    *,
    force: bool = False,
    prune: bool = True,
    log: Callable[[str], None] = print,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    today: Callable[[], str] | None = None,
) -> ImportResult:
    """Mirror ``source``'s folders and publish them as a new revision if
    anything changed. ``force`` rebuilds an unchanged listing and accepts a
    folder that shrank by more than MAX_SHRINK."""
    store = RevisionStore(settings, source.name)
    mirror = Mirror(settings.data_dir / "mirror" / source.name)
    own_client = client is None
    http = _Http(client or make_client(source), source.request_interval, sleep, clock)
    try:
        with lock(lock_path(settings, source.name)):
            return _import(settings, source, store, mirror, http, force=force, prune=prune, log=log, today=today)
    finally:
        if own_client:
            http.client.close()


def _import(
    settings: Settings,
    source: ShowdownSource,
    store: RevisionStore,
    mirror: Mirror,
    http: _Http,
    *,
    force: bool,
    prune: bool,
    log: Callable[[str], None],
    today: Callable[[], str] | None,
) -> ImportResult:
    name = source.name
    listings = [_fetch_listing(http, source, folder) for folder in source.folders]
    for listing in listings:
        extra = f", {len(listing.subfolders)} subfolders ignored" if listing.subfolders else ""
        log(f"{name}: {listing.folder}/ lists {len(listing.files)} files{extra}")
    selection = select(listings)
    for path, reason in selection.skipped:
        log(f"{name}: skipping {path}: {reason}")

    state = store.load_state()
    current = state.current
    _check_shrink(store, current, selection, force=force)

    upstream = listing_fingerprint(selection)
    chosen = selection_fingerprint(source)
    if (
        not force
        and current is not None
        and current.upstream == upstream
        and current.selection == chosen
        and store.is_current(current.revision)
    ):
        log(f"{name}: up to date at {current.revision}")
        return ImportResult(name, "up-to-date", current)

    _download(http, source, mirror, selection, log)

    paths = sorted(selection.entries)
    missing = [p for p in paths if not (mirror.root / p).is_file()]
    if missing:
        raise SourceImportError(f"{name}: {len(missing)} files missing from the mirror, e.g. {missing[0]}")
    listed = sum(selection.counts.values())
    if len(paths) + len(selection.skipped) != listed:
        raise SourceImportError(
            f"{name}: mirrored {len(paths)} + skipped {len(selection.skipped)} != {listed} listed"
        )

    if current is not None and current.upstream == upstream:
        revision = current.revision  # --force on an unchanged listing: rebuild in place
    else:
        revision = _new_revision_name(store, (today or _utc_date)())
    log(f"{name}: publishing {len(paths)} files as {revision}")
    info, diff = store.publish(revision, upstream, mirror.root, paths, selection=chosen, link_from_root=True)
    log(f"{name}: now at {revision} ({info.file_count} files, {info.bytes / 1e6:.1f} MB)")
    log(diff.summary(sample=0 if current is None else 10))
    if prune:
        prune_revisions(settings, store, log)
    return ImportResult(name, "imported", info, diff)


def _fetch_listing(http: _Http, source: ShowdownSource, folder: str) -> Listing:
    url = source.folder_url(folder) + LISTING_QUERY
    resp = http.get(url, headers={"Accept": "text/html"})
    if resp.status_code == 404:
        raise SourceImportError(
            f"{source.name}: folder {folder}/ not found upstream (HTTP 404); "
            "remove it from the folder list (sources.toml)"
        )
    if resp.status_code != 200:
        raise SourceImportError(f"{source.name}: listing {url}: HTTP {resp.status_code}")
    if "text/html" not in resp.headers.get("content-type", ""):
        raise ListingFormatError(
            f"{source.name}: listing {url} is {resp.headers.get('content-type')!r}, not HTML"
        )
    listing = parse_listing(resp.text, folder)
    if not listing.files:
        raise ListingFormatError(f"showdown listing for {folder}/ has no files; refusing to publish an empty folder")
    return listing


def _check_shrink(store: RevisionStore, current, selection: Selection, *, force: bool) -> None:
    if current is None or force:
        return
    before = Counter(p.split("/", 1)[0] for p in store.load_manifest(current.revision))
    for folder, now in selection.counts.items():
        was = before.get(folder, 0)
        if was and now < was * (1 - MAX_SHRINK):
            raise ListingFormatError(
                f"showdown listing for {folder}/ has {now} files, the current revision has {was}; "
                "refusing to publish (re-run with --force if upstream really removed them)"
            )


def _download(
    http: _Http,
    source: ShowdownSource,
    mirror: Mirror,
    selection: Selection,
    log: Callable[[str], None],
) -> None:
    todo = [(p, f, e) for p, (f, e) in sorted(selection.entries.items()) if not mirror.is_fresh(p, e)]
    removed = mirror.remove_except(set(selection.entries))
    if removed:
        log(f"{source.name}: removed {removed} files no longer listed from the mirror")
    log(f"{source.name}: {len(todo)} of {len(selection.entries)} files to download")
    not_modified = polished = 0
    try:
        for i, (path, folder, entry) in enumerate(todo, 1):
            url = source.folder_url(folder) + entry.href
            conditional = mirror.conditional_headers(path)
            resp = http.get(url, headers=conditional)
            if resp.status_code == 304 and (
                not conditional or not size_matches(entry.size, mirror.upstream_size(path))
            ):
                # An unasked-for 304, or "not modified" while the listing gives
                # a different size: trust neither, fetch the file plainly.
                resp = http.get(url)
            orig_size = None
            if resp.status_code == 304:
                not_modified += 1
            elif resp.status_code == 200:
                orig_size = _check_file(source, url, entry, resp)
                if orig_size is not None:
                    polished += 1
                mirror.write(path, resp.content)
            else:
                raise SourceImportError(f"{source.name}: GET {url}: HTTP {resp.status_code}")
            mirror.record(path, entry, resp, orig_size=orig_size)
            if i % STATE_SAVE_EVERY == 0:
                mirror.save()
                log(f"{source.name}: downloaded {i}/{len(todo)}")
    finally:
        mirror.save()  # keeps progress for the next run, even on failure
    if not_modified:
        log(f"{source.name}: {not_modified} files unchanged (HTTP 304)")
    if polished:
        log(f"{source.name}: {polished} files arrived optimised by Cloudflare Polish (smaller than listed; "
            "checked against Cloudflare's reported original size)")


def _check_file(source: ShowdownSource, url: str, entry: Entry, resp: httpx.Response) -> int | None:
    """Raise unless ``resp`` is the image the listing describes. Returns the
    original size when Cloudflare Polish served an optimised copy.

    Showdown is behind Cloudflare with Polish on, which recompresses some
    images on cache hits: e.g. ani-shiny/absol-mega.gif comes back as 107,443
    bytes, ``cf-polished: ok, orig_size=107492``, against a listed 104.97 KiB
    (107,492). Polish renumbered its palette; no visible pixel changed. That
    copy is what Showdown serves every visitor, and requesting the original
    means skipping Cloudflare's cache, so it is accepted when Cloudflare's
    reported original size matches the listing.
    """
    ctype = resp.headers.get("content-type", "")
    want_webp = entry.name.lower().endswith(".webp")
    if not ctype.startswith("image/") or (ctype.startswith("image/webp") and not want_webp):
        raise SourceImportError(f"{source.name}: {url} returned {ctype!r}, not the image the listing describes")
    actual = len(resp.content)
    if size_matches(entry.size, actual):
        return None
    m = _POLISHED_RE.search(resp.headers.get("cf-polished", ""))
    if m and actual < int(m.group(1)) and size_matches(entry.size, int(m.group(1))):
        return int(m.group(1))
    polish = f" (Cloudflare reports original size {m.group(1)})" if m else ""
    raise SourceImportError(
        f"{source.name}: {url} is {actual} bytes{polish} but the listing says {entry.size}; "
        "the folder may be changing upstream, re-run later"
    )


def _new_revision_name(store: RevisionStore, date: str) -> str:
    """The import date, with .2, .3, ... for further imports on one day."""
    taken = store.load_state().kept()
    candidate, n = date, 1
    while candidate in taken or (store.source_dir / candidate).exists():
        n += 1
        candidate = f"{date}.{n}"
    return candidate


def _utc_date() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def prune_source(settings: Settings, name: str, *, log: Callable[[str], None] = print) -> list[Path]:
    """Delete revisions other than current and previous. The mirror is kept:
    it is what makes the next import incremental."""
    with lock(lock_path(settings, name)):
        return prune_revisions(settings, RevisionStore(settings, name), log)
