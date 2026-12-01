"""Lookup API and preferences tests (#357).

A small hand-built index stands in for the real one: a variety (Giratina-
Origin), a form-entry cosmetic (Shellos-East), a separate female form
(Frillish-Female), Unown and Xerneas for the pins. The comparison with the
backend's real URLs (``python -m app.lookup snapshot``) needs a full import,
so ``test_real_snapshot`` runs only when SPRITES_SNAPSHOT_DATA_DIR points at
a data folder with a built index.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.index.db import SCHEMA_VERSION, connect, index_path
from app.lookup import prefs as prefs_mod
from app.lookup.__main__ import main as lookup_main
from app.lookup.chooser import Chooser, IndexOutdated
from app.lookup.prefs import Candidate, Pin, PreferenceError, Preferences, from_yaml, to_yaml
from app.lookup.snapshot import compare
from app.main import create_app

REV = {"pokeapi": "aaaaaaaaaaaa", "showdown": "2026-12-01", "pokesprite": "bbbbbbbbbbbb",
       "koenig": "cccccccccccc"}

# key, species, is_pokemon, is_default
KEYS = [
    ("giratina-altered", 487, 1, 1), ("giratina-origin", 487, 1, 0),
    ("shellos", 422, 1, 1), ("shellos-west", 422, 0, 1), ("shellos-east", 422, 0, 0),
    ("frillish", 592, 1, 1), ("frillish-male", 592, 0, 1), ("frillish-female", 592, 0, 0),
    ("unown", 201, 1, 1), ("unown-a", 201, 0, 1), ("unown-b", 201, 0, 0),
    ("xerneas", 716, 1, 1), ("xerneas-active", 716, 0, 0), ("xerneas-neutral", 716, 0, 0),
]


def _a(source, path, kind, keys, *, gen=None, game=None, style="", shiny=0, female=0, bonus=0):
    return dict(source=source, path=path, kind=kind, keys=keys, gen=gen, game=game, style=style,
                shiny=shiny, female=female, bonus=bonus)


P = "sprites/pokemon/"
ASSETS = [
    # Giratina-Origin: a variety with its own files
    _a("pokeapi", P + "other/home/10007.png", "home", ["giratina-origin"]),
    _a("pokeapi", P + "other/home/shiny/10007.png", "home", ["giratina-origin"], shiny=1),
    _a("pokeapi", P + "10007.png", "battle_front", ["giratina-origin"], style="default"),
    _a("pokeapi", P + "versions/generation-v/black-white/animated/10007.gif", "battle_front",
       ["giratina-origin"], gen=5, game="black-white", style="animated"),
    _a("showdown", "gen5/giratina-origin.png", "battle_front", ["giratina-origin"], gen=5),
    _a("showdown", "dex/giratina-origin.png", "battle_front", ["giratina-origin"], style="dex"),
    _a("pokesprite", "pokemon-gen8/regular/giratina-origin.png", "icon", ["giratina-origin"], style="gen8"),
    _a("koenig", "apps/pokemon-sprite/sprites/Giratina-Origin-Bonus-Anime.png", "icon",
       ["giratina-origin"], style="default", bonus=1),
    # Shellos-East: a form entry; PokéAPI front only, Showdown dex + HOME
    _a("pokeapi", P + "422-east.png", "battle_front", ["shellos-east"], style="default"),
    _a("showdown", "dex/shellos-east.png", "battle_front", ["shellos-east"], style="dex"),
    _a("showdown", "home/shellos-east.png", "home", ["shellos-east"]),
    _a("pokesprite", "pokemon-gen8/regular/shellos-east.png", "icon", ["shellos-east"], style="gen8"),
    # Frillish: the female HOME render is filed under the species with a flag
    _a("pokeapi", P + "other/home/592.png", "home", ["frillish", "frillish-male"]),
    _a("pokeapi", P + "other/home/female/592.png", "home", ["frillish", "frillish-male"], female=1),
    _a("pokesprite", "pokemon-gen8/regular/frillish.png", "icon", ["frillish", "frillish-male"], style="gen8"),
    _a("pokesprite", "pokemon-gen8/regular/female/frillish.png", "icon", ["frillish-female"],
       style="gen8", female=1),
    _a("pokeapi", P + "versions/generation-viii/sword-shield/icons/female/592.png", "icon",
       ["frillish", "frillish-male"], game="sword-shield", female=1),
    # Unown and Xerneas: what the seed's pins point at
    _a("pokeapi", P + "other/home/201.png", "home", ["unown", "unown-a"]),
    _a("pokeapi", P + "other/home/201-a.png", "home", ["unown-a"]),
    _a("pokeapi", P + "other/home/716.png", "home", ["xerneas", "xerneas-neutral"]),
    _a("pokeapi", P + "other/home/716-neutral.png", "home", ["xerneas-neutral"]),
    _a("pokeapi", P + "other/home/716-active.png", "home", ["xerneas-active"]),
]

RULES_YAML = """
version: 1
rules:
  home:
    any:
    - {source: pokeapi}
    - {source: showdown}
  battle_front:
    none:
    - {source: pokeapi, style: default}
    5:
    - {source: pokeapi, game: black-white, style: animated}
    - {source: showdown, gen: 5, style: ''}
    8:
    - {source: pokeapi, style: default, for: pokemon}
    - {source: showdown, style: dex}
  icon:
    any:
    - {source: pokesprite, style: gen8}
    - {source: koenig}
  icon_shiny:
    any:
    - {source: pokesprite, style: gen8}
    - {use: game_front_shiny}
  icon_female:
    any:
    - {source: pokesprite, style: gen8, authoritative: true}
    - {source: pokeapi, game: sword-shield}
pokemon:
  xerneas:
    pins:
    - {field: home, source: pokeapi, path: sprites/pokemon/other/home/716-active.png}
  shellos-east:
    rules:
      home:
        any:
        - {source: showdown}
"""


def build_index(data_dir: Path, *, assets=ASSETS, keys=KEYS) -> Path:
    path = index_path(data_dir)
    conn = connect(path)
    for source, rev in REV.items():
        conn.execute("INSERT INTO source VALUES (?, ?, 'x', 'now', 0, 0)", (source, rev))
    conn.executemany("INSERT INTO pokemon_key VALUES (?, ?, NULL, NULL, ?, ?)",
                     [(k, sp, default, is_pokemon) for k, sp, is_pokemon, default in keys])
    for i, a in enumerate(assets, start=1):
        conn.execute("INSERT INTO asset VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 68, 56, ?, 1)",
                     (i, a["source"], a["path"], a["kind"], a["gen"], a["game"], a["style"],
                      a["shiny"], a["female"], a["bonus"], f"sha{i}"))
        conn.executemany("INSERT INTO asset_key VALUES (?, ?, 'auto')", [(i, k) for k in a["keys"]])
    conn.close()
    return path


@pytest.fixture
def data(tmp_path) -> Settings:
    build_index(tmp_path)
    return Settings(data_dir=tmp_path, public_base_url="https://sprites.example.test")


@pytest.fixture
def chooser(data) -> Chooser:
    conn = connect(index_path(data.data_dir))
    yield Chooser(conn, from_yaml(RULES_YAML))
    conn.close()


def _pick(chooser, key, field, gen=None):
    c = chooser.choose(key, gen)[field]
    return f"{c.asset.source}/{c.asset.path}" if c else None


# ── preferences ──────────────────────────────────────────────────────────────


def test_seed_yaml_loads_and_round_trips():
    seed = from_yaml(prefs_mod.DEFAULT_YAML.read_text(encoding="utf-8"))
    assert seed.rules["battle_front"]["5"][0] == Candidate(source="pokeapi", game="black-white", style="animated")
    assert {p.path for p in seed.pins["xerneas"]} == {"sprites/pokemon/other/home/716-active.png",
                                                      "sprites/pokemon/other/home/shiny/716-active.png"}
    assert {p.path for p in seed.pins["unown"]} == {"sprites/pokemon/other/home/201-a.png",
                                                    "sprites/pokemon/other/home/shiny/201-a.png"}
    assert from_yaml(to_yaml(seed)) == seed


def test_database_round_trip(data):
    conn = connect(index_path(data.data_dir))
    assert prefs_mod.ensure_seeded(conn) is True
    assert prefs_mod.ensure_seeded(conn) is False  # only into an empty database
    custom = from_yaml(RULES_YAML)
    prefs_mod.save(conn, custom)
    assert prefs_mod.load(conn) == custom


@pytest.mark.parametrize("text, message", [
    ("rules: {sprite: {any: []}}", "unknown target"),
    ("rules: {home: {10: []}}", "unknown scope"),
    ("rules: {home: {any: [{source: pokeapi, use: home}]}}", "exactly one of"),
    ("rules: {home: {any: [{use: nope}]}}", "not a SpriteUrlsFull field"),
    ("rules: {home: {any: [{source: pokeapi, for: everything}]}}", "'for' must be"),
    ("rules: {home: {any: [{source: pokeapi, colour: red}]}}", "unknown key"),
    ("pokemon: {unown: {pins: [{field: home, source: pokeapi}]}}", "source and path are required"),
    ("pokemon: {unown: {pins: [{field: sprite, source: a, path: b}]}}", "not a SpriteUrlsFull field"),
    ("version: 2", "unsupported preferences version"),
    ("rules: [", "invalid YAML"),
])
def test_invalid_preferences_are_rejected(text, message):
    with pytest.raises(PreferenceError, match=message):
        from_yaml(text)


# ── chooser ──────────────────────────────────────────────────────────────────


def test_variety_giratina_origin(chooser):
    assert _pick(chooser, "giratina-origin", "home") == "pokeapi/sprites/pokemon/other/home/10007.png"
    assert _pick(chooser, "giratina-origin", "game_front", 5).endswith("black-white/animated/10007.gif")
    assert _pick(chooser, "giratina-origin", "game_front") == "pokeapi/sprites/pokemon/10007.png"  # no gen
    assert _pick(chooser, "giratina-origin", "game_front", 8) == "pokeapi/sprites/pokemon/10007.png"
    assert _pick(chooser, "giratina-origin", "game_front", 3) is None  # no rule, no file


def test_form_entry_shellos_east(chooser):
    # `for: pokemon` skips the PokéAPI sprite for a form entry at gen 8
    assert _pick(chooser, "shellos-east", "game_front", 8) == "showdown/dex/shellos-east.png"
    # its own home rule (Showdown only) replaces the global list
    assert _pick(chooser, "shellos-east", "home") == "showdown/home/shellos-east.png"
    assert _pick(chooser, "shellos-east", "icon") == "pokesprite/pokemon-gen8/regular/shellos-east.png"


def test_pin_beats_rules(chooser):
    choice = chooser.choose("xerneas", 6)["home"]
    assert choice.why == "pin" and choice.asset.path.endswith("716-active.png")


def test_gen_specific_pin_beats_every_gen_pin():
    prefs = Preferences(pins={"x": [Pin("home", "s", "every"), Pin("home", "s", "gen5", gen=5)]})
    assert prefs.pin("x", "home", 5).path == "gen5"
    assert prefs.pin("x", "home", 6).path == "every"
    assert prefs.pin("x", "home", None).path == "every"


def test_most_specific_file_wins(chooser):
    # 716.png also stands for Xerneas itself; 716-neutral.png is only Neutral
    assert _pick(chooser, "xerneas-neutral", "home").endswith("716-neutral.png")


def test_use_falls_back_to_another_field(chooser):
    choice = chooser.choose("giratina-origin", 5)["icon_shiny"]
    assert choice is None  # no shiny box icon and no shiny gen 5 sprite in this index
    # with a shiny gen 5 sprite, icon_shiny uses it
    conn = chooser.conn
    conn.execute("INSERT INTO asset VALUES (900, 'pokeapi', 'shiny5.gif', 'battle_front', 5, 'black-white',"
                 " 'animated', 1, 0, 0, 1, 1, 's', 1)")
    conn.execute("INSERT INTO asset_key VALUES (900, 'giratina-origin', 'auto')")
    choice = chooser.choose("giratina-origin", 5)["icon_shiny"]
    assert choice.asset.path == "shiny5.gif" and "use game_front_shiny" in choice.why


def test_authoritative_source_stops_the_search(chooser):
    # PokeSprite has Frillish (male) but no female icon under that key → stop,
    # even though PokéAPI has a (byte-identical) female icon
    assert _pick(chooser, "frillish-male", "icon_female") is None


def test_female_form_uses_female_art_as_its_regular_look(chooser):
    choices = chooser.choose("frillish-female", None)
    assert choices["icon"].asset.path == "pokemon-gen8/regular/female/frillish.png"
    assert choices["icon_female"] is None
    # the species' female HOME render, filed under Frillish
    assert choices["home"].asset.path == "sprites/pokemon/other/home/female/592.png"


def test_of_species_falls_back_to_the_species_icon(data):
    conn = connect(index_path(data.data_dir))
    conn.execute("INSERT INTO asset VALUES (901, 'pokesprite', 'pokemon-gen8/regular/unown.png', 'icon',"
                 " NULL, NULL, 'gen8', 0, 0, 0, 68, 56, 'u', 1)")
    conn.executemany("INSERT INTO asset_key VALUES (901, ?, 'auto')", [("unown",), ("unown-a",)])
    prefs = from_yaml("""
rules:
  icon:
    any:
    - {source: pokesprite, style: gen8}
    - {source: pokesprite, style: gen8, of: species}
""")
    ch = Chooser(conn, prefs)
    # unown-b has no icon of its own: the species' default Pokémon's
    choice = ch.choose("unown-b", None)["icon"]
    assert choice.asset.path == "pokemon-gen8/regular/unown.png" and choice.why == "icon.any[1]"
    # the species' own default finds it through its own files first
    assert ch.choose("unown", None)["icon"].why == "icon.any[0]"
    assert ch.choose("giratina-origin", None)["icon"].asset.path.endswith("giratina-origin.png")
    assert from_yaml(to_yaml(prefs)) == prefs
    with pytest.raises(PreferenceError, match="'of' must be"):
        from_yaml("rules: {icon: {any: [{source: a, of: genus}]}}")


def test_totem_uses_its_counterparts_answer(tmp_path):
    keys = [("mimikyu-disguised", 778, 1, 1), ("mimikyu-busted", 778, 1, 0),
            ("mimikyu-totem-busted", 778, 1, 0), ("marowak-alola", 105, 1, 0),
            ("marowak-totem", 105, 1, 0), ("marowak", 105, 1, 1)]
    assets = [
        _a("pokeapi", P + "versions/generation-vii/icons/10145.png", "icon", ["mimikyu-totem-busted"], gen=7),
        _a("koenig", "apps/pokemon-sprite/sprites/Mimikyu-Busted.png", "icon", ["mimikyu-busted"],
           style="default"),
        _a("pokesprite", "pokemon-gen8/regular/marowak-alola.png", "icon", ["marowak-alola"], style="gen8"),
        _a("pokesprite", "pokemon-gen8/regular/marowak.png", "icon", ["marowak"], style="gen8"),
    ]
    build_index(tmp_path, assets=assets, keys=keys)
    conn = connect(index_path(tmp_path))
    prefs = from_yaml("""
rules:
  icon:
    any:
    - {source: pokesprite, style: gen8}
    - {same_as: non-totem}
    - {source: pokeapi, gen: 7}
pokemon:
  mimikyu-busted:
    rules:
      icon:
        any:
        - {source: koenig}
""")
    ch = Chooser(conn, prefs)
    # the counterpart's own rules apply, ahead of the Totem's copied PokéAPI icon
    choice = ch.choose("mimikyu-totem-busted", None)["icon"]
    assert choice.asset.path.endswith("Mimikyu-Busted.png")
    assert choice.why == "icon.any[1] same as mimikyu-busted: mimikyu-busted: icon.any[0]"
    # Marowak's Totem is the Alolan one, which its name doesn't say
    assert ch.choose("marowak-totem", None)["icon"].asset.path.endswith("marowak-alola.png")
    # not a Totem: the candidate does nothing
    assert ch.choose("marowak", None)["icon"].asset.path.endswith("/marowak.png")
    assert from_yaml(to_yaml(prefs)) == prefs
    with pytest.raises(PreferenceError, match="'same_as' must be"):
        from_yaml("rules: {icon: {any: [{same_as: species}]}}")
    with pytest.raises(PreferenceError, match="exactly one of"):
        from_yaml("rules: {icon: {any: [{same_as: non-totem, source: koenig}]}}")


def test_distinct_skips_copies_of_the_species_file(tmp_path):
    keys = [("urshifu-single-strike", 892, 1, 1), ("urshifu-rapid-strike", 892, 1, 0)]
    swsh = P + "versions/generation-viii/sword-shield/icons/"
    assets = [
        _a("pokeapi", swsh + "892.png", "icon", ["urshifu-single-strike"], game="sword-shield"),
        _a("pokeapi", swsh + "10191.png", "icon", ["urshifu-rapid-strike"], game="sword-shield"),
        _a("koenig", "apps/pokemon-sprite/sprites/Urshifu-Rapid.png", "icon", ["urshifu-rapid-strike"],
           style="default"),
    ]
    build_index(tmp_path, assets=assets, keys=keys)
    conn = connect(index_path(tmp_path))
    conn.execute("UPDATE asset SET sha256 = 'same' WHERE path LIKE '%/892.png' OR path LIKE '%/10191.png'")
    prefs = from_yaml("""
rules:
  icon:
    any:
    - {source: pokeapi, game: sword-shield, distinct: true}
    - {source: koenig}
""")
    ch = Chooser(conn, prefs)
    # 10191.png is a copy of the species' 892.png: skipped for koenig's own
    assert ch.choose("urshifu-rapid-strike", None)["icon"].asset.path.endswith("Urshifu-Rapid.png")
    # the species' default Pokémon keeps its own file
    assert ch.choose("urshifu-single-strike", None)["icon"].asset.path.endswith("/892.png")
    # a file that differs from the species' is kept
    conn.execute("UPDATE asset SET sha256 = 'own' WHERE path LIKE '%/10191.png'")
    assert ch.choose("urshifu-rapid-strike", None)["icon"].asset.path.endswith("/10191.png")
    assert from_yaml(to_yaml(prefs)) == prefs


def test_bonus_art_is_never_chosen(chooser):
    assert _pick(chooser, "giratina-origin", "icon") == "pokesprite/pokemon-gen8/regular/giratina-origin.png"
    no_box = [a for a in chooser.assets("giratina-origin") if a.source != "pokesprite"]
    assert chooser.choose("giratina-origin", None, no_box)["icon"] is None


def test_outdated_index_is_reported(data):
    conn = connect(index_path(data.data_dir))
    conn.execute("UPDATE pokemon_key SET is_pokemon = NULL")
    with pytest.raises(IndexOutdated, match="rebuild"):
        Chooser(conn, from_yaml(RULES_YAML)).choose("giratina-origin", None)


def test_schema_1_index_is_migrated(tmp_path):
    path = index_path(tmp_path)
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO meta VALUES ('schema_version', '1');
        CREATE TABLE pokemon_key (key TEXT PRIMARY KEY, species_id INTEGER NOT NULL,
            pokemon_id INTEGER, form_id INTEGER, is_default INTEGER NOT NULL);
        INSERT INTO pokemon_key VALUES ('unown', 201, 201, NULL, 1);
    """)
    old.close()
    conn = connect(path)
    assert conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == str(SCHEMA_VERSION)
    assert conn.execute("SELECT is_pokemon FROM pokemon_key").fetchone()[0] is None  # until a rebuild
    assert prefs_mod.is_empty(conn)


# ── API ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def api(data) -> TestClient:
    conn = connect(index_path(data.data_dir))
    prefs_mod.save(conn, from_yaml(RULES_YAML))
    conn.close()
    return TestClient(create_app(data))


def test_resolved_endpoint(api):
    r = api.get("/v1/pokemon/giratina-origin/resolved", params={"gen": 5, "explain": True})
    assert r.status_code == 200
    body = r.json()
    assert body["sprite_urls"]["game_front"] == (
        "https://sprites.example.test/files/pokeapi/aaaaaaaaaaaa/"
        "sprites/pokemon/versions/generation-v/black-white/animated/10007.gif")
    assert body["sprite_urls"]["official_artwork"] is None
    assert len(body["sprite_urls"]) == 16
    assert body["why"]["game_front"] == "battle_front.5[0]"


def test_resolved_errors(api):
    assert api.get("/v1/pokemon/missingno/resolved").status_code == 404
    assert api.get("/v1/pokemon/giratina-origin/resolved", params={"gen": 10}).status_code == 422


def test_batch_resolve(api):
    r = api.post("/v1/resolve", json={"keys": ["shellos-east", "missingno", "shellos-east"], "gen": 8})
    assert r.status_code == 200
    results = r.json()["results"]
    assert list(results) == ["shellos-east", "missingno"]
    assert results["missingno"] is None
    assert results["shellos-east"]["game_front"].endswith("/files/showdown/2026-12-01/dex/shellos-east.png")
    assert api.post("/v1/resolve", json={"keys": []}).status_code == 422


def test_assets_endpoint_lists_everything(api):
    r = api.get("/v1/pokemon/giratina-origin/assets")
    body = r.json()
    assert r.status_code == 200 and body["count"] == 8
    assert set(body["sources"]) == {"pokeapi", "showdown", "pokesprite", "koenig"}
    assert body["sources"]["koenig"]["icon"][0]["bonus"] is True


def test_no_index_is_503(settings):
    assert TestClient(create_app(settings)).get("/v1/pokemon/pikachu/resolved").status_code == 503


def test_first_request_seeds_the_repo_preferences(data):
    client = TestClient(create_app(data))
    assert client.get("/v1/pokemon/xerneas/resolved").json()["sprite_urls"]["home"].endswith("716-active.png")


# ── snapshot ─────────────────────────────────────────────────────────────────


def test_snapshot_outcomes(chooser, tmp_path):
    up = "https://raw.githubusercontent.com/PokeAPI/sprites/master/" + P
    snap = tmp_path / "snap.json"
    snap.write_text(json.dumps({"entries": [
        {"key": "giratina-origin", "gen": 5, "sprite_urls": {
            "home": up + "other/home/10007.png",                                # same
            "game_front": up + "versions/generation-v/black-white/10007.png",   # broken (no such file)
            "home_shiny": None,                                                 # filled
        }},
        {"key": "xerneas", "gen": None, "sprite_urls": {"home": up + "other/home/716.png"}},  # pinned
        {"key": "frillish-male", "gen": None, "sprite_urls": {
            "icon_female": "https://raw.githubusercontent.com/msikma/pokesprite/abc123/"
                           "pokemon-gen8/regular/female/frillish.png"}},        # otherform
        {"key": "shellos-east", "gen": 8, "sprite_urls": {
            "game_front": up + "422-east.png"}},                                # differ
        {"key": "missingno", "gen": None, "sprite_urls": {}},
    ]}), encoding="utf-8")
    report = compare(chooser, snap)
    assert {(r.key, r.field): r.outcome for r in report.rows} == {
        ("giratina-origin", "home"): "same",
        ("giratina-origin", "game_front"): "broken",
        ("giratina-origin", "home_shiny"): "filled",
        ("xerneas", "home"): "pinned",
        ("frillish-male", "icon_female"): "otherform",
        ("shellos-east", "game_front"): "differ",
    }
    assert report.missing_keys == ["missingno"] and not report.ok


@pytest.mark.skipif(not os.environ.get("SPRITES_SNAPSHOT_DATA_DIR"),
                    reason="needs a real data folder: SPRITES_SNAPSHOT_DATA_DIR=<dir with index.sqlite>")
def test_real_snapshot():
    """Acceptance (#357): the seed preferences reproduce the backend's URLs
    except for deliberate, listed differences."""
    conn = connect(index_path(Path(os.environ["SPRITES_SNAPSHOT_DATA_DIR"])))
    seed = from_yaml(prefs_mod.DEFAULT_YAML.read_text(encoding="utf-8"))
    report = compare(Chooser(conn, seed))
    assert report.ok, "\n".join(r.line() for r in report.rows if r.outcome == "differ")


# ── CLI ──────────────────────────────────────────────────────────────────────


def test_cli_prefs_export_load_and_resolve(data, tmp_path, capsys):
    out = tmp_path / "prefs.yaml"
    assert lookup_main(["prefs", "export", str(out)], settings=data) == 0  # seeds first
    assert from_yaml(out.read_text(encoding="utf-8")) == from_yaml(
        prefs_mod.DEFAULT_YAML.read_text(encoding="utf-8"))
    custom = tmp_path / "custom.yaml"
    custom.write_text(RULES_YAML, encoding="utf-8")
    assert lookup_main(["prefs", "load", str(custom)], settings=data) == 0
    capsys.readouterr()
    assert lookup_main(["resolve", "shellos-east", "--gen", "8", "--explain"], settings=data) == 0
    line = next(l for l in capsys.readouterr().out.splitlines() if l.startswith("game_front "))
    assert "showdown/2026-12-01/dex/shellos-east.png" in line and "battle_front.8[1]" in line
    assert lookup_main(["resolve", "missingno"], settings=data) == 1


def test_cli_rejects_bad_yaml(data, tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("rules: {sprite: {}}", encoding="utf-8")
    assert lookup_main(["prefs", "load", str(bad)], settings=data) == 1
