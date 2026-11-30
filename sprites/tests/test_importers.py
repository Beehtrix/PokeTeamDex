"""Git importer tests (#354). Upstream is a local git repo built per test,
so nothing here touches the network."""

import os
import subprocess
from pathlib import Path

import pytest

from app.config import Settings
from app.importers.__main__ import main
from app.importers.git_import import (
    REVISION_LEN,
    SourceImportError,
    import_git_source,
    resolve_commit,
)
from app.importers.revisions import RevisionStore
from app.importers.sources import DEFAULT_SOURCES, GitSource, load_sources
from app.main import create_app


# ── helpers ──────────────────────────────────────────────────────────────────

def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd, check=True, capture_output=True, text=True,
    ).stdout.strip()


class Upstream:
    def __init__(self, path: Path):
        self.path = path
        path.mkdir()
        _git(path, "init", "-q", "-b", "main")
        # What GitHub allows: fetch any commit by SHA, partial clone filters.
        _git(path, "config", "uploadpack.allowAnySHA1InWant", "true")
        _git(path, "config", "uploadpack.allowFilter", "true")

    @property
    def url(self) -> str:
        return self.path.as_posix()

    def write(self, rel: str, data: bytes = b"png") -> None:
        p = self.path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def delete(self, rel: str) -> None:
        (self.path / rel).unlink()

    def commit(self, msg: str = "c") -> str:
        _git(self.path, "add", "-A")
        _git(self.path, "commit", "-q", "-m", msg)
        return _git(self.path, "rev-parse", "HEAD")


@pytest.fixture
def upstream(tmp_path) -> Upstream:
    up = Upstream(tmp_path / "upstream")
    up.write("sprites/pokemon/25.png", b"pikachu")
    up.write("sprites/pokemon/shiny/25.png", b"pikachu-shiny")
    up.write("sprites/pokemon/versions/3d/25.png", b"huge-render")
    up.write("sprites/pokemon/versions/3d/icons/25.png", b"icon")
    up.write("README.md", b"readme")
    up.commit("first")
    return up


@pytest.fixture
def source(upstream) -> GitSource:
    return GitSource(
        name="testsrc",
        repo=upstream.url,
        ref="main",
        include=("sprites/pokemon/", "sprites/pokemon/versions/3d/icons/"),
        exclude=("sprites/pokemon/versions/3d/",),
    )


@pytest.fixture
def data_settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path / "data")


def _import(settings, source, **kw):
    return import_git_source(settings, source, log=lambda _msg: None, **kw)


def _rev_dir(settings, source, rev) -> Path:
    return settings.files_dir / source.name / rev


# ── folder rules ─────────────────────────────────────────────────────────────

def test_longest_rule_wins(source):
    assert source.selects("sprites/pokemon/25.png")
    assert source.selects("sprites/pokemon/versions/3d/icons/25.png")
    assert not source.selects("sprites/pokemon/versions/3d/25.png")
    assert not source.selects("README.md")


def test_sparse_patterns_are_ordered_shortest_first(source):
    assert source.sparse_patterns() == [
        "/sprites/pokemon/",
        "!/sprites/pokemon/versions/3d/",
        "/sprites/pokemon/versions/3d/icons/",
    ]


def test_pokeapi_defaults_keep_used_folders_and_skip_3d_renders():
    pa = DEFAULT_SOURCES["pokeapi"]
    v = "sprites/pokemon/versions/"
    for kept in [
        "sprites/pokemon/25.png",
        "sprites/pokemon/other/home/25.png",
        "sprites/pokemon/other/official-artwork/25.png",
        v + "generation-ii/crystal/animated/25.gif",
        v + "generation-vii/ultra-sun-ultra-moon/25.png",
        v + "generation-vii/icons/25.png",
        v + "generation-viii/sword-shield/icons/25.png",
        v + "generation-ix/scarlet-violet/25.png",
        v + "generation-ix/legends-za/icons/25.png",
    ]:
        assert pa.selects(kept), kept
    for skipped in [
        "sprites/pokemon/other/showdown/25.gif",
        "sprites/items/potion.png",
        v + "generation-vii/lets-go-pikachu-lets-go-eevee/25.png",
        v + "generation-viii/sword-shield/25.png",
        v + "generation-ix/legends-za/25.png",
        v + "generation-ix/champions/shiny/25.png",
        # No back sprites anywhere, 2D or 3D.
        "sprites/pokemon/back/25.png",
        "sprites/pokemon/back/shiny/25.png",
        v + "generation-i/yellow/back/gray/25.png",
        v + "generation-ix/scarlet-violet/back/25.png",
        v + "generation-vii/ultra-sun-ultra-moon/back/shiny/25.png",
    ]:
        assert not pa.selects(skipped), skipped
    assert pa.sparse_patterns()[-1] == "!back/"  # last, so it beats every include


def test_icon_sources_are_pinned_to_the_icon_map_shas():
    assert DEFAULT_SOURCES["pokesprite"].pinned
    assert DEFAULT_SOURCES["bamq"].pinned
    assert not DEFAULT_SOURCES["pokeapi"].pinned


# ── sources.toml ─────────────────────────────────────────────────────────────

def test_name_exclusion_is_downloaded_never(data_settings, source, upstream):
    upstream.write("sprites/pokemon/back/25.png", b"back")
    upstream.write("sprites/pokemon/versions/3d/icons/back/25.png", b"icon-back")
    upstream.commit()
    no_back = GitSource(**{**source.__dict__, "exclude_names": ("back",)})

    result = _import(data_settings, no_back)
    root = _rev_dir(data_settings, source, result.info.revision)
    clone = data_settings.data_dir / "git" / source.name
    for rel in ["sprites/pokemon/back/25.png", "sprites/pokemon/versions/3d/icons/back/25.png"]:
        assert not (root / rel).exists() and not (clone / rel).exists(), rel
    assert (root / "sprites/pokemon/25.png").exists()


def test_sources_toml_can_clear_name_exclusions(tmp_path):
    (tmp_path / "sources.toml").write_text('[pokeapi]\nexclude_names = []\n', encoding="utf-8")
    assert load_sources(tmp_path)["pokeapi"].selects("sprites/pokemon/back/25.png")


def test_sources_toml_overrides(tmp_path):
    (tmp_path / "sources.toml").write_text(
        '[pokeapi]\nref = "' + "a" * 40 + '"\nexclude_extra = ["sprites/pokemon/other/dream-world/"]\n'
        "[koenig]\nenabled = false\n",
        encoding="utf-8",
    )
    sources = load_sources(tmp_path)
    assert sources["pokeapi"].pinned
    assert not sources["pokeapi"].selects("sprites/pokemon/other/dream-world/25.svg")
    assert sources["pokeapi"].selects("sprites/pokemon/other/home/25.png")
    assert not sources["koenig"].enabled
    assert sources["bamq"] == DEFAULT_SOURCES["bamq"]


@pytest.mark.parametrize("toml", ['[nope]\nref = "main"\n', '[pokeapi]\nbranch = "main"\n'])
def test_sources_toml_rejects_unknown_names(tmp_path, toml):
    (tmp_path / "sources.toml").write_text(toml, encoding="utf-8")
    with pytest.raises(ValueError):
        load_sources(tmp_path)


# ── importing ────────────────────────────────────────────────────────────────

def test_first_import_publishes_selected_files(data_settings, source, upstream):
    result = _import(data_settings, source)
    head = _git(upstream.path, "rev-parse", "HEAD")
    rev = head[:REVISION_LEN]

    assert result.status == "imported"
    assert result.info.revision == rev and result.info.upstream == head
    root = _rev_dir(data_settings, source, rev)
    assert (root / "sprites/pokemon/25.png").read_bytes() == b"pikachu"
    assert (root / "sprites/pokemon/versions/3d/icons/25.png").read_bytes() == b"icon"
    assert not (root / "sprites/pokemon/versions/3d/25.png").exists()
    assert not (root / "README.md").exists()
    assert result.info.file_count == 3
    assert sorted(result.diff.added) == [
        "sprites/pokemon/25.png",
        "sprites/pokemon/shiny/25.png",
        "sprites/pokemon/versions/3d/icons/25.png",
    ]
    # No half-built folders left behind.
    assert [p.name for p in (data_settings.files_dir / source.name).iterdir()] == [rev]


def test_excluded_blobs_are_never_downloaded(data_settings, source):
    _import(data_settings, source)
    clone = data_settings.data_dir / "git" / source.name
    assert not (clone / "sprites/pokemon/versions/3d/25.png").exists()
    assert not (clone / "README.md").exists()


def test_rerun_without_upstream_change_does_nothing(data_settings, source):
    first = _import(data_settings, source)
    store = RevisionStore(data_settings, source.name)
    state_mtime = store.state_path.stat().st_mtime_ns

    again = _import(data_settings, source)
    assert again.status == "up-to-date"
    assert again.info == first.info
    assert store.state_path.stat().st_mtime_ns == state_mtime
    assert store.load_state().previous is None


def test_upstream_change_makes_a_new_revision_with_diff(data_settings, source, upstream):
    first = _import(data_settings, source)
    upstream.write("sprites/pokemon/25.png", b"pikachu-v2")      # changed
    upstream.write("sprites/pokemon/26.png", b"raichu")          # added
    upstream.delete("sprites/pokemon/shiny/25.png")              # removed
    upstream.write("sprites/pokemon/versions/3d/26.png", b"x")   # excluded: not in diff
    upstream.commit("second")

    second = _import(data_settings, source)
    d = second.diff
    assert second.status == "imported"
    assert second.info.revision != first.info.revision
    assert d.added == ["sprites/pokemon/26.png"]
    assert d.removed == ["sprites/pokemon/shiny/25.png"]
    assert d.changed == ["sprites/pokemon/25.png"]
    assert d.unchanged == 1

    state = RevisionStore(data_settings, source.name).load_state()
    assert state.current.revision == second.info.revision
    assert state.previous.revision == first.info.revision
    old = _rev_dir(data_settings, source, first.info.revision)
    new = _rev_dir(data_settings, source, second.info.revision)
    # The previous revision still serves its own content.
    assert (old / "sprites/pokemon/25.png").read_bytes() == b"pikachu"
    assert (new / "sprites/pokemon/25.png").read_bytes() == b"pikachu-v2"
    # Unchanged files share disk with the previous revision.
    icon = "sprites/pokemon/versions/3d/icons/25.png"
    assert os.path.samefile(old / icon, new / icon)


def test_pinned_commit_is_imported_exactly(data_settings, source, upstream):
    pinned = _git(upstream.path, "rev-parse", "HEAD")
    upstream.write("sprites/pokemon/26.png", b"raichu")
    upstream.commit("later")

    result = _import(data_settings, GitSource(**{**source.__dict__, "ref": pinned}))
    root = _rev_dir(data_settings, source, pinned[:REVISION_LEN])
    assert result.info.upstream == pinned
    assert not (root / "sprites/pokemon/26.png").exists()


def test_rule_change_reimports_same_commit(data_settings, source):
    first = _import(data_settings, source)
    narrower = GitSource(**{**source.__dict__, "exclude": source.exclude + ("sprites/pokemon/shiny/",)})

    result = _import(data_settings, narrower)
    root = _rev_dir(data_settings, source, first.info.revision)
    assert result.status == "imported"
    assert result.info.revision == first.info.revision
    assert result.diff.removed == ["sprites/pokemon/shiny/25.png"]
    assert not (root / "sprites/pokemon/shiny/25.png").exists()
    assert (root / "sprites/pokemon/25.png").exists()


def test_name_exclusion_change_reimports_same_commit(data_settings, source, upstream):
    upstream.write("sprites/pokemon/back/25.png", b"back")
    upstream.commit()
    first = _import(data_settings, source)
    no_back = GitSource(**{**source.__dict__, "exclude_names": ("back",)})

    result = _import(data_settings, no_back)
    assert result.status == "imported"
    assert result.info.revision == first.info.revision
    assert result.diff.removed == ["sprites/pokemon/back/25.png"]


def test_no_matching_files_fails_and_keeps_current(data_settings, source):
    first = _import(data_settings, source)
    broken = GitSource(**{**source.__dict__, "include": ("does/not/exist/",), "exclude": ()})
    with pytest.raises(SourceImportError):
        _import(data_settings, broken)
    assert RevisionStore(data_settings, source.name).load_state().current == first.info


def test_unknown_branch_fails(source):
    with pytest.raises(SourceImportError):
        resolve_commit(GitSource(**{**source.__dict__, "ref": "no-such-branch"}))


@pytest.mark.skipif(os.name == "nt", reason="flock lock is Linux-only (the container)")
def test_second_concurrent_import_is_refused(data_settings, source):
    from app.importers.git_import import _lock

    lock = data_settings.data_dir / "imports" / f".{source.name}.lock"
    with _lock(lock):
        with pytest.raises(SourceImportError, match="already running"):
            _import(data_settings, source)
    assert _import(data_settings, source).status == "imported"  # released


def test_imported_file_is_served(data_settings, source):
    from fastapi.testclient import TestClient

    rev = _import(data_settings, source).info.revision
    r = TestClient(create_app(data_settings)).get(f"/files/{source.name}/{rev}/sprites/pokemon/25.png")
    assert r.status_code == 200 and r.content == b"pikachu"


# ── prune ────────────────────────────────────────────────────────────────────

def _commits(settings, source) -> set[str]:
    out = _git(settings.data_dir / "git" / source.name, "rev-list", "--all", "--reflog")
    return set(out.split())


def test_prune_keeps_current_and_previous(data_settings, source, upstream):
    revs = [_import(data_settings, source, prune=False).info.revision]
    for i in range(2):
        upstream.write("sprites/pokemon/25.png", f"v{i}".encode())
        upstream.commit()
        revs.append(_import(data_settings, source, prune=False).info.revision)

    store = RevisionStore(data_settings, source.name)
    removed = store.prune()
    assert {p.name for p in removed} == {revs[0], f"{revs[0]}.json"}
    assert sorted(p.name for p in store.source_dir.iterdir()) == sorted(revs[1:])
    assert store.prune() == []


def test_import_prunes_old_revisions_and_clone_objects(data_settings, source, upstream):
    revs = [_import(data_settings, source).info.revision]
    for i in range(2):
        upstream.write("sprites/pokemon/25.png", f"v{i}".encode())
        upstream.commit()
        revs.append(_import(data_settings, source).info.revision)

    store = RevisionStore(data_settings, source.name)
    assert sorted(p.name for p in store.source_dir.iterdir()) == sorted(revs[1:])
    assert not (store.manifest_dir / f"{revs[0]}.json").exists()
    # The clone keeps only the commit that is checked out now.
    assert {c[:REVISION_LEN] for c in _commits(data_settings, source)} == {revs[2]}


def test_up_to_date_import_does_not_prune(data_settings, source, upstream):
    _import(data_settings, source, prune=False)
    for i in range(2):
        upstream.write("sprites/pokemon/25.png", f"v{i}".encode())
        upstream.commit()
        _import(data_settings, source, prune=False)

    store = RevisionStore(data_settings, source.name)
    assert _import(data_settings, source).status == "up-to-date"
    assert len(list(store.source_dir.iterdir())) == 3


@pytest.mark.skipif(os.name == "nt", reason="flock lock is Linux-only (the container)")
def test_prune_refuses_while_an_import_runs(data_settings, source):
    from app.importers.git_import import _lock, prune_source

    _import(data_settings, source)
    with _lock(data_settings.data_dir / "imports" / f".{source.name}.lock"):
        with pytest.raises(SourceImportError, match="already running"):
            prune_source(data_settings, source.name, log=lambda _msg: None)


# ── CLI ──────────────────────────────────────────────────────────────────────

def test_cli_import_all_status_and_prune(data_settings, upstream, capsys):
    data_settings.data_dir.mkdir(parents=True)
    # Point pokeapi at the local upstream and turn the network sources off.
    (data_settings.data_dir / "sources.toml").write_text(
        f'[pokeapi]\nrepo = "{upstream.url}"\nref = "main"\n'
        '[pokesprite]\nenabled = false\n[bamq]\nenabled = false\n[koenig]\nenabled = false\n'
        '[showdown]\nenabled = false\n[pokeapi-data]\nenabled = false\n',
        encoding="utf-8",
    )
    assert main(["import", "--all"], settings=data_settings) == 0
    assert main(["import", "pokeapi"], settings=data_settings) == 0
    out = capsys.readouterr().out
    assert "pokeapi: now at" in out and "pokeapi: up to date" in out

    assert main(["status"], settings=data_settings) == 0
    out = capsys.readouterr().out
    assert "current " in out and "4 files" in out and "koenig (disabled)" in out

    assert main(["prune", "--dry-run"], settings=data_settings) == 0
    assert main(["prune"], settings=data_settings) == 0


def test_cli_rejects_unknown_source(data_settings):
    with pytest.raises(SystemExit):
        main(["import", "nope"], settings=data_settings)


def test_publish_retries_a_briefly_locked_rename(data_settings, source, monkeypatch):
    # Windows-hosted data folders refuse a folder rename while Defender or a
    # file watcher has a new file open; the lock clears on its own.
    real_rename = Path.rename
    calls = {"n": 0}

    def flaky_rename(self, target):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(13, "Permission denied")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", flaky_rename)
    monkeypatch.setattr("app.importers.revisions.time.sleep", lambda _s: None)
    result = _import(data_settings, source)
    assert result.status == "imported" and calls["n"] == 3
    assert (_rev_dir(data_settings, source, result.info.revision) / "sprites/pokemon/25.png").exists()


def test_rename_waits_minutes_then_gives_up(tmp_path, monkeypatch):
    from app.importers import revisions

    clock = {"t": 0.0}
    monkeypatch.setattr(revisions.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(revisions.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    calls = {"n": 0}

    def locked(self, target):
        calls["n"] += 1
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "rename", locked)
    with pytest.raises(PermissionError):
        revisions._rename_with_retry(tmp_path / "a", tmp_path / "b")
    # Kept retrying for the whole window (a 50k-file publish needed > 16 s).
    assert clock["t"] >= revisions.RENAME_WAIT_SECONDS
    assert calls["n"] > 8
