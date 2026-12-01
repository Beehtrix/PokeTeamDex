"""Discord import notifications: the webhook request, and the messages an
import run sends (started, each error, finished, crashed)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from app import notify as notify_mod
from app.config import Settings
from app.importers import git_import
from app.importers import run as run_mod
from app.importers.common import SourceImportError
from app.notify import GREEN, ORANGE, RED, Notifier

HOOK = "https://discord.com/api/webhooks/123/token-secret"


def _notifier(tmp_path, handler) -> tuple[Notifier, list[dict]]:
    sent: list[dict] = []

    def record(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return handler(request)

    settings = Settings(data_dir=tmp_path, discord_webhook_url=HOOK)
    return Notifier(settings, transport=httpx.MockTransport(record)), sent


def test_disabled_without_a_webhook(tmp_path):
    n = Notifier(Settings(data_dir=tmp_path))
    assert not n.enabled and n.send("anything") is None


def test_sends_one_embed_and_never_pings(tmp_path):
    n, sent = _notifier(tmp_path, lambda r: httpx.Response(204))
    assert n.send("Title", "x" * 5000, color=RED, fields={"Sources": "pokeapi", "Long": "y" * 2000}) is None
    (payload,) = sent
    assert payload["allowed_mentions"] == {"parse": []}
    (embed,) = payload["embeds"]
    assert embed["title"] == "Title" and embed["color"] == RED
    assert len(embed["description"]) == 4096 and embed["description"].endswith("…")
    assert embed["fields"][0] == {"name": "Sources", "value": "pokeapi", "inline": True}
    assert len(embed["fields"][1]["value"]) == 1024


def test_problems_are_warnings_without_the_url(tmp_path, monkeypatch):
    n, _ = _notifier(tmp_path, lambda r: httpx.Response(404))
    assert n.send("t") == "warning: Discord notification failed: HTTP 404"

    def down(request):
        raise httpx.ConnectError(f"cannot reach {HOOK}", request=request)

    n, _ = _notifier(tmp_path, down)
    problem = n.send("t")
    assert problem.startswith("warning: Discord notification failed: ConnectError")
    assert "token-secret" not in problem and "<webhook>" in problem


def test_rate_limit_waits_and_retries_once(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(notify_mod.time, "sleep", waits.append)
    answers = iter([httpx.Response(429, json={"retry_after": 60}), httpx.Response(204)])
    n, sent = _notifier(tmp_path, lambda r: next(answers))
    assert n.send("t") is None
    assert len(sent) == 2 and waits == [notify_mod.MAX_RATE_LIMIT_WAIT]


def test_code_block_cannot_be_closed_early():
    assert notify_mod.code_block("a```b") == "```\naʼʼʼb\n```"


# ── messages from an import run ──────────────────────────────────────────────


@pytest.fixture
def fake_sources(monkeypatch):
    """Three git sources: bamq imports, koenig fails, pokesprite is up to date."""
    outcomes = {"bamq": "imported", "pokesprite": "up-to-date"}
    monkeypatch.setattr(run_mod, "load_sources",
                        lambda data_dir: {n: SimpleNamespace(name=n) for n in ("bamq", "koenig", "pokesprite")})

    def importer(settings, source, **kw):
        if source.name == "koenig":
            raise SourceImportError("koenig: git fetch failed")
        return SimpleNamespace(status=outcomes[source.name])

    monkeypatch.setattr(git_import, "import_git_source", importer)
    monkeypatch.setattr(run_mod, "build_index", lambda settings, log: None)


def _titles(sent):
    return [(p["embeds"][0]["title"], p["embeds"][0]["color"]) for p in sent]


def test_run_reports_start_errors_and_finish(tmp_path, fake_sources):
    n, sent = _notifier(tmp_path, lambda r: httpx.Response(204))
    result = run_mod.run_imports(Settings(data_dir=tmp_path), ["bamq", "koenig", "pokesprite"],
                                 log=lambda m: None, trigger="admin API", notifier=n)
    assert result.imported == ["bamq"] and list(result.failed) == ["koenig"]
    assert _titles(sent) == [
        ("Sprite import started", notify_mod.BLUE),
        ("Sprite import error: koenig", RED),
        ("Sprite import finished with errors", ORANGE),
    ]
    start = {f["name"]: f["value"] for f in sent[0]["embeds"][0]["fields"]}
    assert start == {"Sources": "bamq, koenig, pokesprite", "Started from": "admin API"}
    assert "git fetch failed" in sent[1]["embeds"][0]["description"]
    done = {f["name"]: f["value"] for f in sent[2]["embeds"][0]["fields"]}
    assert done["Imported"] == "bamq" and done["Up to date"] == "pokesprite"
    assert done["Failed"] == "koenig" and done["Index"] == "rebuilt"


def test_clean_run_finishes_green(tmp_path, fake_sources):
    n, sent = _notifier(tmp_path, lambda r: httpx.Response(204))
    run_mod.run_imports(Settings(data_dir=tmp_path), ["pokesprite"], force=True, log=lambda m: None, notifier=n)
    assert _titles(sent) == [("Sprite import started", notify_mod.BLUE), ("Sprite import finished", GREEN)]
    start = {f["name"]: f["value"] for f in sent[0]["embeds"][0]["fields"]}
    assert start["Started from"] == "command line" and start["Force"] == "yes"


def test_crash_is_reported_and_reraised(tmp_path, fake_sources, monkeypatch):
    def bug(settings, source, **kw):
        raise KeyError("oops")

    monkeypatch.setattr(git_import, "import_git_source", bug)
    n, sent = _notifier(tmp_path, lambda r: httpx.Response(204))
    with pytest.raises(KeyError):
        run_mod.run_imports(Settings(data_dir=tmp_path), ["bamq"], log=lambda m: None, notifier=n)
    assert _titles(sent)[-1] == ("Sprite import crashed", RED)
    assert "KeyError" in sent[-1]["embeds"][0]["description"]


def test_a_broken_webhook_never_fails_the_run(tmp_path, fake_sources):
    n, _ = _notifier(tmp_path, lambda r: httpx.Response(500))
    warnings = []
    result = run_mod.run_imports(Settings(data_dir=tmp_path), ["bamq"], log=lambda m: None,
                                 warn=warnings.append, notifier=n)
    assert result.imported == ["bamq"] and result.index == "rebuilt"
    assert warnings == ["warning: Discord notification failed: HTTP 500"] * 2
