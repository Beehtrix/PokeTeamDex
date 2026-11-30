"""Showdown importer tests (#355). Upstream is an in-process fake of
play.pokemonshowdown.com/sprites (httpx.MockTransport), so nothing here
touches the network. The parser is also checked against a trimmed copy of a
real listing (fixtures/showdown_gen5_listing.html)."""

import hashlib
import html
import os
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.importers import showdown_import
from app.importers.__main__ import main
from app.importers.common import SourceImportError, lock, lock_path
from app.importers.revisions import RevisionStore
from app.importers.showdown_import import (
    ListingFormatError,
    Mirror,
    import_showdown,
    parse_listing,
    select,
    size_matches,
)
from app.importers.sources import DEFAULT_SOURCES, SHOWDOWN_FOLDERS, ShowdownSource, load_sources
from app.main import create_app

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://sd.example.test/sprites"
OLD = "2023-05-07 20:44:14"
NEW = "2026-11-30 12:00:00"


# ── fake upstream ────────────────────────────────────────────────────────────

def _human(n: int) -> str:
    """Size the way Showdown's listing prints it."""
    if n < 1024:
        return f"{n} bytes"
    return f"{n / 1024:.2f}".rstrip("0").rstrip(".") + " KiB"


class FakeShowdown:
    def __init__(self):
        self.folders: dict[str, dict[str, tuple[bytes, str]]] = {}
        self.requests: list[httpx.Request] = []
        self.broken_listing: str | None = None  # serve this HTML for every listing
        self.fail_files: set[str] = set()  # "<folder>/<name>" -> connection error
        self.status: dict[str, int] = {}  # "<folder>/<name>" -> forced status
        self.wrong_size: set[str] = set()  # body differs from the listed size
        self.throttle = 0  # answer the next N requests with 429
        # "<folder>/<name>" -> (optimised body, reported orig_size or None for the true one):
        # what Cloudflare Polish does on a cache hit.
        self.polish: dict[str, tuple[bytes, int | None]] = {}

    def put(self, folder: str, name: str, data: bytes, mtime: str = OLD) -> None:
        self.folders.setdefault(folder, {})[name] = (data, mtime)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def file_gets(self) -> list[str]:
        return [unquote(r.url.path) for r in self.requests if not r.url.path.endswith("/")]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.throttle:
            self.throttle -= 1
            return httpx.Response(429, headers={"Retry-After": "7"})
        path = unquote(urlsplit(str(request.url)).path)
        assert path.startswith("/sprites/")
        rel = path[len("/sprites/"):]
        if rel.endswith("/"):
            folder = rel.rstrip("/")
            if folder not in self.folders:
                return httpx.Response(404, text="not found")
            assert request.url.query == b"view=dir"
            body = self.broken_listing if self.broken_listing is not None else self.listing(folder)
            return httpx.Response(200, text=body, headers={"content-type": "text/html; charset=UTF-8"})

        folder, _, name = rel.partition("/")
        if rel in self.fail_files:
            raise httpx.ConnectError("connection reset")
        if rel in self.status:
            return httpx.Response(self.status[rel])
        if name not in self.folders.get(folder, {}):
            return httpx.Response(404)
        data, mtime = self.folders[folder][name]
        if rel in self.wrong_size:
            data += b"-extra-bytes"
        etag = '"' + hashlib.sha1(data).hexdigest()[:8] + '"'
        last_mod = format_datetime(datetime.fromisoformat(mtime).replace(tzinfo=timezone.utc), usegmt=True)
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304, headers={"etag": etag})
        ctype = "image/gif" if name.endswith(".gif") else "image/png"
        headers = {"content-type": ctype, "etag": etag, "last-modified": last_mod}
        if rel in self.polish:
            body, orig = self.polish[rel]
            headers["cf-polished"] = f"ok, orig_size={orig if orig is not None else len(data)}"
            data = body
        return httpx.Response(200, content=data, headers=headers)

    def listing(self, folder: str) -> str:
        rows = []
        for name, (data, mtime) in sorted(self.folders[folder].items()):
            rows.append(
                "\t\t\t<li>\n"
                f'\t\t\t\t<a class="row" href="./{quote(name)}">\n'
                '\t\t\t\t\t<i class="icon fa fa-picture-o">\n'
                f'\t\t\t\t\t</i><code class="filename">{html.escape(name)}\n'
                f'\t\t\t\t\t</code><em class="filesize">{_human(len(data))}\n'
                f'\t\t\t\t\t</em><small class="filemtime">{mtime}</small>\n'
                "\t\t\t\t</a>\n\t\t\t</li>\n"
            )
        return (
            '<html><body><main><p class="parentlink"><a class="row" href="../">'
            '<i class="icon fa fa-arrow-circle-o-up"></i><em>(Parent directory)</em></a></p>'
            '<ul class="dirlist"><li class="header"><a class="icon" href="./?sort=type">&nbsp;</a>'
            '<a class="filename" href="./?sort=name">Name</a></li>\n'
            + "".join(rows) + "</ul></main></body></html>"
        )


@pytest.fixture
def fake() -> FakeShowdown:
    sd = FakeShowdown()
    sd.put("gen5", "pikachu.png", b"pika-gen5")
    sd.put("gen5", "bulbasaur.png", b"bulba-gen5")
    sd.put("gen5", "mr.mime.png", b"mime-gen5")
    sd.put("ani", "pikachu.gif", b"G" * 3000)  # listed as "2.93 KiB"
    sd.put("ani", "unown-!.gif", b"unown-exclaim")  # href unown-%21.gif
    sd.put("ani", "unown-l.gif", b"unown-l")
    sd.put("ani", "unown-L.gif", b"unown-L")  # case twin: skipped
    return sd


@pytest.fixture
def source() -> ShowdownSource:
    return ShowdownSource(name="showdown", base_url=BASE, folders=("gen5", "ani"), request_interval=0.0)


@pytest.fixture
def data_settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path / "data")


class Clock:
    """Fake time: sleeping advances it, nothing else does."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _import(settings, source, fake, *, day="2026-11-30", clock=None, **kw):
    clock = clock or Clock()
    return import_showdown(
        settings, source, client=fake.client(), sleep=clock.sleep, clock=clock,
        today=lambda: day, log=lambda _msg: None, **kw,
    )


def _rev_dir(settings, rev) -> Path:
    return settings.files_dir / "showdown" / rev


# ── listing parser ───────────────────────────────────────────────────────────

def test_parses_a_real_showdown_listing():
    listing = parse_listing((FIXTURES / "showdown_gen5_listing.html").read_text(encoding="utf-8"), "gen5")
    assert [(e.name, e.size, e.mtime) for e in listing.files] == [
        ("0.png", "288 bytes", OLD),
        ("pikachu.png", "535 bytes", OLD),
        ("zygarde-complete.png", "1.8 KiB", OLD),
    ]
    assert listing.subfolders == []  # the parent-directory link is not a row


def test_percent_encoded_links_decode_to_the_file_name(fake):
    listing = parse_listing(fake.listing("ani"), "ani")
    entry = next(e for e in listing.files if e.name == "unown-!.gif")
    assert entry.href == "unown-%21.gif"


def test_subfolders_are_reported_not_mirrored():
    html_ = (
        '<ul class="dirlist"><li><a class="row" href="./female"><i class="icon fa fa-folder-open"></i>'
        '<code class="filename">female</code><em class="filesize"></em>'
        '<small class="filemtime">2023-05-07 20:44:14</small></a></li>'
        '<li><a class="row" href="./a.png"><i class="icon fa fa-picture-o"></i>'
        '<code class="filename">a.png</code><em class="filesize">1 bytes</em>'
        '<small class="filemtime">2023-05-07 20:44:14</small></a></li></ul>'
    )
    listing = parse_listing(html_, "x")
    assert listing.subfolders == ["female"] and [e.name for e in listing.files] == ["a.png"]


def _row(href="./a.png", name="a.png", size="1 bytes", mtime=OLD, extra=""):
    return (
        f'<ul class="dirlist"><li><a class="row" href="{href}"><i class="icon fa fa-picture-o"></i>'
        f'<code class="filename">{name}</code>'
        + (f'<em class="filesize">{size}</em>' if size is not None else "")
        + f'<small class="filemtime">{mtime}</small></a></li>{extra}</ul>'
    )


@pytest.mark.parametrize("html_, match", [
    ("<html><body><table><tr><td>a.png</td></tr></table></body></html>", "dirlist"),
    (_row(size=None), "no filesize"),
    (_row(name="b.png"), "doesn't match"),
    (_row(size="12 bananas"), "unexpected size"),
    (_row(mtime="May 7 2023"), "unexpected date"),
    (_row(href="/sprites/gen5/a.png"), "unexpected link"),
    (_row(extra='<li><a class="row" href="./a.png"><i class="icon fa fa-picture-o"></i>'
                '<code class="filename">a.png</code><em class="filesize">1 bytes</em>'
                f'<small class="filemtime">{OLD}</small></a></li>'), "twice"),
])
def test_listing_format_changes_fail_loudly(html_, match):
    with pytest.raises(ListingFormatError, match=match):
        parse_listing(html_, "gen5")


@pytest.mark.parametrize("listed, actual, ok", [
    ("535 bytes", 535, True),
    ("535 bytes", 536, False),
    ("18.99 KiB", 19441, True),
    ("1.8 KiB", 1843, True),
    ("1.8 KiB", 2100, False),
    ("240.43 KiB", 246201, True),
    ("1.2 MiB", 1258291, True),
    ("garbage", 1, False),
])
def test_size_matches_listing_precision(listed, actual, ok):
    assert size_matches(listed, actual) is ok


def test_selection_skips_case_twins_and_unportable_names(fake):
    fake.put("types", "???.png", b"q")
    fake.put("types", "Fire.png", b"f")
    listings = [parse_listing(fake.listing(f), f) for f in ("ani", "types")]
    sel = select(listings)
    assert "ani/unown-l.gif" in sel.entries and "ani/unown-L.gif" not in sel.entries
    assert "types/Fire.png" in sel.entries  # capitals alone are fine
    assert dict(sel.skipped) == {
        "ani/unown-L.gif": "differs from 'unown-l.gif' only by case",
        "types/???.png": "has characters Windows file names can't hold",
    }
    assert sel.counts == {"ani": 4, "types": 2}


# ── sources ──────────────────────────────────────────────────────────────────

def test_default_folders_cover_what_the_backend_links_to():
    sd = DEFAULT_SOURCES["showdown"]
    assert isinstance(sd, ShowdownSource) and sd.folders == SHOWDOWN_FOLDERS
    expected = {"gen1", "gen2", "gen3", "gen4", "gen5", "gen6", "gen5ani", "ani", "dex", "home"}
    assert expected <= set(sd.folders)
    # Upstream has no gen1-shiny or gen6-shiny folder (both 404).
    assert "gen1-shiny" not in sd.folders and "gen6-shiny" not in sd.folders
    assert sd.request_interval > 0


def test_sources_toml_showdown_overrides(tmp_path):
    (tmp_path / "sources.toml").write_text(
        '[showdown]\nfolders = ["gen5"]\nfolders_extra = ["itemicons"]\n'
        'request_interval = 1.5\nuser_agent = "my-mirror (admin@example.test)"\n',
        encoding="utf-8",
    )
    sd = load_sources(tmp_path)["showdown"]
    assert sd.folders == ("gen5", "itemicons")
    assert sd.request_interval == 1.5 and sd.user_agent.startswith("my-mirror")
    assert load_sources(tmp_path)["pokeapi"] == DEFAULT_SOURCES["pokeapi"]


@pytest.mark.parametrize("toml", [
    '[showdown]\nref = "main"\n',  # a git key
    '[showdown]\nfolders_extra = ["../etc"]\n',
    '[showdown]\nfolders_extra = ["gen5"]\n',  # already a default
    '[showdown]\nrequest_interval = -1\n',
])
def test_sources_toml_rejects_bad_showdown_settings(tmp_path, toml):
    (tmp_path / "sources.toml").write_text(toml, encoding="utf-8")
    with pytest.raises(ValueError):
        load_sources(tmp_path)


# ── importing ────────────────────────────────────────────────────────────────

def test_first_import_mirrors_every_listed_file(data_settings, source, fake):
    result = _import(data_settings, source, fake)
    assert result.status == "imported" and result.info.revision == "2026-11-30"
    rev = _rev_dir(data_settings, "2026-11-30")
    published = sorted(p.relative_to(rev).as_posix() for p in rev.rglob("*") if p.is_file())
    assert published == [
        "ani/pikachu.gif", "ani/unown-!.gif", "ani/unown-l.gif",
        "gen5/bulbasaur.png", "gen5/mr.mime.png", "gen5/pikachu.png",
    ]
    assert (rev / "ani/unown-!.gif").read_bytes() == b"unown-exclaim"
    # Counts match the listings, minus the reported case twin.
    assert result.info.file_count == 3 + 4 - 1
    assert result.info.upstream.startswith("listing-")


@pytest.mark.skipif(os.name == "nt", reason="hard links on the CI filesystem")
def test_published_files_are_hard_links_into_the_mirror(data_settings, source, fake):
    rev = _import(data_settings, source, fake).info.revision
    published = _rev_dir(data_settings, rev) / "gen5/pikachu.png"
    mirrored = data_settings.data_dir / "mirror/showdown/gen5/pikachu.png"
    assert published.stat().st_ino == mirrored.stat().st_ino


def test_imported_file_is_served(data_settings, source, fake):
    rev = _import(data_settings, source, fake).info.revision
    r = TestClient(create_app(data_settings)).get(f"/files/showdown/{rev}/ani/unown-%21.gif")
    assert r.status_code == 200 and r.content == b"unown-exclaim"


def test_rerun_without_upstream_change_does_nothing(data_settings, source, fake):
    first = _import(data_settings, source, fake)
    fake.requests.clear()
    again = _import(data_settings, source, fake, day="2026-12-01")
    assert again.status == "up-to-date" and again.info == first.info
    assert fake.file_gets() == []  # only the two listings were fetched
    assert len(fake.requests) == 2


def test_upstream_change_downloads_only_changed_files(data_settings, source, fake):
    _import(data_settings, source, fake)
    fake.put("gen5", "pikachu.png", b"pika-gen5-v2", mtime=NEW)
    fake.put("gen5", "charmander.png", b"char", mtime=NEW)
    del fake.folders["gen5"]["bulbasaur.png"]
    fake.requests.clear()

    result = _import(data_settings, source, fake)  # same day
    assert result.info.revision == "2026-11-30.2"
    assert sorted(fake.file_gets()) == ["/sprites/gen5/charmander.png", "/sprites/gen5/pikachu.png"]
    # The changed file was asked for conditionally (its old ETag no longer matches).
    pika = next(r for r in fake.requests if r.url.path.endswith("/pikachu.png"))
    assert "if-none-match" in pika.headers

    d = result.diff
    assert (d.added, d.removed, d.changed) == (["gen5/charmander.png"], ["gen5/bulbasaur.png"], ["gen5/pikachu.png"])
    store = RevisionStore(data_settings, "showdown")
    state = store.load_state()
    assert (state.current.revision, state.previous.revision) == ("2026-11-30.2", "2026-11-30")
    # The previous revision still has the old bytes (the mirror replaced its
    # file instead of rewriting the hard-linked one).
    assert (_rev_dir(data_settings, "2026-11-30") / "gen5/pikachu.png").read_bytes() == b"pika-gen5"
    assert (_rev_dir(data_settings, "2026-11-30.2") / "gen5/pikachu.png").read_bytes() == b"pika-gen5-v2"
    assert not (data_settings.data_dir / "mirror/showdown/gen5/bulbasaur.png").exists()


def test_not_modified_keeps_the_mirrored_file(data_settings, source, fake):
    _import(data_settings, source, fake)
    # Re-dated upstream with identical bytes: the ETag still matches.
    data, _ = fake.folders["gen5"]["pikachu.png"]
    fake.put("gen5", "pikachu.png", data, mtime=NEW)
    fake.requests.clear()
    result = _import(data_settings, source, fake, day="2026-12-01")
    assert result.info.revision == "2026-12-01"
    assert fake.file_gets() == ["/sprites/gen5/pikachu.png"]
    assert result.diff.changed == []
    state = Mirror(data_settings.data_dir / "mirror/showdown").state["gen5/pikachu.png"]
    assert state["mtime"] == NEW and state["etag"]


def test_interrupted_import_resumes(data_settings, source, fake):
    fake.fail_files = {"gen5/mr.mime.png"}
    with pytest.raises(SourceImportError, match="mr.mime.png"):
        _import(data_settings, source, fake)
    store = RevisionStore(data_settings, "showdown")
    assert store.load_state().current is None  # nothing published

    fake.fail_files = set()
    fake.requests.clear()
    result = _import(data_settings, source, fake)
    assert result.status == "imported"
    # Files downloaded before the failure were not fetched again.
    assert "/sprites/ani/pikachu.gif" not in fake.file_gets()
    assert "/sprites/gen5/mr.mime.png" in fake.file_gets()
    assert result.info.file_count == 6


def test_listing_format_change_keeps_the_previous_snapshot(data_settings, source, fake):
    first = _import(data_settings, source, fake).info
    fake.broken_listing = "<html><body><div class='gallery'>new layout</div></body></html>"
    with pytest.raises(ListingFormatError, match="changed format"):
        _import(data_settings, source, fake, day="2026-12-01")
    assert RevisionStore(data_settings, "showdown").load_state().current == first
    r = TestClient(create_app(data_settings)).get(f"/files/showdown/{first.revision}/gen5/pikachu.png")
    assert r.status_code == 200


def test_empty_listing_is_refused(data_settings, source, fake):
    fake.folders["gen5"] = {}
    with pytest.raises(ListingFormatError, match="no files"):
        _import(data_settings, source, fake)


def test_folder_that_shrinks_a_lot_needs_force(data_settings, source, fake):
    for i in range(20):
        fake.put("gen5", f"extra-{i}.png", b"x")
    _import(data_settings, source, fake)
    for i in range(10):
        del fake.folders["gen5"][f"extra-{i}.png"]
    with pytest.raises(ListingFormatError, match="--force"):
        _import(data_settings, source, fake, day="2026-12-01")
    result = _import(data_settings, source, fake, day="2026-12-01", force=True)
    assert result.status == "imported" and len(result.diff.removed) == 10


def test_force_rebuilds_an_unchanged_listing_in_place(data_settings, source, fake):
    first = _import(data_settings, source, fake).info
    again = _import(data_settings, source, fake, day="2026-12-01", force=True)
    assert again.status == "imported" and again.info.revision == first.revision
    assert RevisionStore(data_settings, "showdown").load_state().previous is None


def test_missing_folder_fails_with_a_hint(data_settings, fake):
    src = ShowdownSource(name="showdown", base_url=BASE, folders=("gen5", "gen6-shiny"), request_interval=0)
    with pytest.raises(SourceImportError, match="gen6-shiny/ not found.*sources.toml"):
        _import(data_settings, src, fake)


def test_file_that_disagrees_with_the_listing_fails(data_settings, source, fake):
    fake.wrong_size = {"gen5/pikachu.png"}
    with pytest.raises(SourceImportError, match="listing says"):
        _import(data_settings, source, fake)
    assert RevisionStore(data_settings, "showdown").load_state().current is None


def test_html_instead_of_an_image_fails(data_settings, source, fake):
    def handler(request):
        if request.url.path.endswith("/"):
            return fake.handle(request)
        return httpx.Response(200, text="<html>challenge</html>", headers={"content-type": "text/html"})

    clock = Clock()
    with pytest.raises(SourceImportError, match="not the image"):
        import_showdown(data_settings, source, client=httpx.Client(transport=httpx.MockTransport(handler)),
                        sleep=clock.sleep, clock=clock, log=lambda _m: None)


def test_rate_limited_responses_are_retried_after_the_given_delay(data_settings, source, fake):
    fake.throttle = 2
    clock = Clock()
    result = _import(data_settings, source, fake, clock=clock)
    assert result.status == "imported"
    assert clock.sleeps[:2] == [7.0, 7.0]


def test_persistent_server_errors_give_up(data_settings, source, fake):
    fake.status = {"gen5/pikachu.png": 503}
    with pytest.raises(SourceImportError, match="HTTP 503 after 5 attempts"):
        _import(data_settings, source, fake)


def test_requests_are_spaced_by_the_interval(data_settings, fake):
    src = ShowdownSource(name="showdown", base_url=BASE, folders=("gen5", "ani"), request_interval=0.25)
    clock = Clock()
    _import(data_settings, src, fake, clock=clock)
    n = len(fake.requests)
    assert n == 2 + 6
    # Requests take no fake time, so every gap is a full interval.
    assert clock.sleeps == [0.25] * (n - 1)


def test_second_concurrent_import_is_refused(data_settings, source, fake):
    with lock(lock_path(data_settings, "showdown")):
        with pytest.raises(SourceImportError, match="already running"):
            _import(data_settings, source, fake)


# ── prune and CLI ────────────────────────────────────────────────────────────

def test_import_prunes_old_revisions_but_keeps_the_mirror(data_settings, source, fake):
    days = ["2026-11-01", "2026-11-02", "2026-11-03"]
    for i, day in enumerate(days):
        fake.put("gen5", "pikachu.png", f"v{i}".encode(), mtime=f"2026-11-0{i + 1} 00:00:00")
        _import(data_settings, source, fake, day=day)
    store = RevisionStore(data_settings, "showdown")
    assert sorted(p.name for p in store.source_dir.iterdir()) == days[1:]
    assert (data_settings.data_dir / "mirror/showdown/gen5/pikachu.png").read_bytes() == b"v2"


def test_cli_imports_showdown_and_shows_status(data_settings, fake, monkeypatch, capsys):
    data_settings.data_dir.mkdir(parents=True)
    (data_settings.data_dir / "sources.toml").write_text(
        f'[showdown]\nbase_url = "{BASE}"\nfolders = ["gen5", "ani"]\nrequest_interval = 0\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(showdown_import, "make_client", lambda _source: fake.client())
    assert main(["import", "showdown"], settings=data_settings) == 0
    assert main(["import", "showdown"], settings=data_settings) == 0
    out = capsys.readouterr().out
    assert "showdown: now at" in out and "showdown: up to date" in out
    assert "skipping ani/unown-L.gif" in out

    assert main(["status"], settings=data_settings) == 0
    out = capsys.readouterr().out
    assert f"showdown: {BASE} (2 folders)" in out and "6 files" in out
    assert main(["prune"], settings=data_settings) == 0


def test_unrequested_not_modified_fails_cleanly(data_settings, source, fake):
    # A 304 to a request without validators would leave no file behind.
    def handler(request):
        if request.url.path.endswith("/"):
            return fake.handle(request)
        return httpx.Response(304)

    clock = Clock()
    with pytest.raises(SourceImportError, match="missing from the mirror"):
        import_showdown(data_settings, source, client=httpx.Client(transport=httpx.MockTransport(handler)),
                        sleep=clock.sleep, clock=clock, log=lambda _m: None)


def test_cloudflare_polished_copy_is_accepted_by_its_original_size(data_settings, source, fake):
    # Real case: ani-shiny/absol-mega.gif, listed 104.97 KiB (107,492 bytes),
    # served as 107,443 bytes with "cf-polished: ok, orig_size=107492".
    fake.put("ani", "absol-mega.gif", b"A" * 107492)
    fake.polish = {"ani/absol-mega.gif": (b"A" * 107443, None)}
    result = _import(data_settings, source, fake)
    assert result.status == "imported"
    mirror = Mirror(data_settings.data_dir / "mirror/showdown")
    assert (mirror.root / "ani/absol-mega.gif").stat().st_size == 107443
    assert mirror.state["ani/absol-mega.gif"]["orig_size"] == 107492

    # Re-dated upstream, same file: the 304 is trusted because the listing
    # matches the recorded original size, not the smaller mirrored file.
    fake.put("ani", "absol-mega.gif", b"A" * 107492, mtime=NEW)
    fake.requests.clear()
    _import(data_settings, source, fake, day="2026-12-01")
    assert fake.file_gets() == ["/sprites/ani/absol-mega.gif"]
    assert Mirror(mirror.root).state["ani/absol-mega.gif"]["orig_size"] == 107492


def test_polished_copy_whose_original_size_disagrees_fails(data_settings, source, fake):
    fake.put("ani", "absol-mega.gif", b"A" * 107492)
    fake.polish = {"ani/absol-mega.gif": (b"A" * 90000, 95000)}
    with pytest.raises(SourceImportError, match="original size 95000.*listing says 104.97 KiB"):
        _import(data_settings, source, fake)
