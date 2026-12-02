"""Sprite index tests (#356).

Names come from a trimmed copy of PokéAPI's own CSVs (tests/fixtures/
pokeapi_csv: 28 species with all their Pokémon and forms), so the
matchers are tested against real PokéAPI naming. No network.
"""

import json
import os
import struct
from pathlib import Path

import pytest

from app.config import Settings
from app.importers.revisions import RevisionStore
from app.index.__main__ import main as index_main
from app.index.build import IndexBuildError, build_index, coverage
from app.index.db import connect, index_path
from app.index.dex import GAMES, game_order
from app.index.imagesize import image_size
from app.index.matchers import (
    ARTWORK,
    FRONT,
    HOME,
    ICON,
    BoxIconMatcher,
    KoenigMatcher,
    PokeApiMatcher,
    ShowdownMatcher,
    parse_koenig_name,
)
from app.index.names import CSV_FILES, load_names, norm
from app.index.resolve import Resolver

FIXTURE_CSV = Path(__file__).parent / "fixtures" / "pokeapi_csv"


@pytest.fixture(scope="module")
def names():
    return load_names(FIXTURE_CSV)


@pytest.fixture(scope="module")
def resolver(names):
    return Resolver(names)


@pytest.fixture(scope="module")
def pokeapi(names, resolver, tmp_path_factory):
    return PokeApiMatcher(names, resolver, tmp_path_factory.mktemp("pa"))


@pytest.fixture(scope="module")
def showdown(names, resolver, tmp_path_factory):
    return ShowdownMatcher(names, resolver, tmp_path_factory.mktemp("sd"))


@pytest.fixture(scope="module")
def pokesprite(names, resolver, tmp_path_factory):
    return BoxIconMatcher(names, resolver, tmp_path_factory.mktemp("ps"), "pokesprite")


@pytest.fixture(scope="module")
def bamq(names, resolver, tmp_path_factory):
    return BoxIconMatcher(names, resolver, tmp_path_factory.mktemp("bq"), "bamq")


KOENIG_DATA = [
    {"id": 25, "species": "Pikachu", "icons": [
        {"regular": {"name": "Pikachu", "slug": "pikachu"}, "shiny": None},
        {"regular": {"name": "Pikachu-GO-Fall2019", "slug": "pikachu-fall2019", "categories": ["go"]},
         "shiny": None}]},
    {"id": 445, "species": "Garchomp", "icons": [
        {"regular": {"name": "Garchomp-Megaz-3DS", "slug": "garchomp-megaz", "modifiers": ["n3ds"]},
         "shiny": {"name": "Garchomp-Megaz-3DS-★", "slug": "garchomp-megaz",
                   "modifiers": ["n3ds", "shiny"]}}]},
    {"id": 1007, "species": "Koraidon", "icons": [
        {"regular": {"name": "Koraidon-Extra-GlidingBuild", "slug": "koraidon-gliding-build",
                     "categories": ["extra"]}, "shiny": None}]},
    {"id": 6, "species": "Charizard", "icons": [
        {"regular": {"name": "Charizard-Megax-Bonus-SmashBrawl", "slug": "x", "categories": ["bonus"]},
         "shiny": None}]},
    {"id": 1026, "species": "Browt", "icons": [
        {"regular": {"name": "Browt", "slug": "browt"}, "shiny": None}]},
    {"id": 9999, "species": "Egg", "icons": [
        {"regular": {"name": "Egg-2km", "slug": "egg-2km"}, "shiny": None}]},
]


@pytest.fixture(scope="module")
def koenig(names, resolver, tmp_path_factory):
    root = tmp_path_factory.mktemp("kg")
    data = root / "apps/pokemon-sprite/data.json"
    data.parent.mkdir(parents=True)
    data.write_text(json.dumps(KOENIG_DATA), encoding="utf-8")
    return KoenigMatcher(names, resolver, root)


def _keys(m):
    assert m is not None and m.keys, f"no match: {m}"
    return m.keys


KG = "apps/pokemon-sprite/sprites/"


# ── names and resolver ──────────────────────────────────────────────────────

def test_keys_widen_a_pokemon_to_its_default_form(names):
    assert names.keys_for_pokemon(422) == ("shellos", "shellos-west")
    assert names.keys_for_pokemon(201) == ("unown", "unown-a")
    # Pokémon and form numbering are separate: Pokémon 10034 is a Mega.
    assert names.keys_for_pokemon(10034) == ("charizard-mega-x",)
    assert names.forms[10034].name == "burmy-sandy"


def test_norm_drops_separators_and_accents():
    assert norm("mr-mime") == norm("mrmime") == "mrmime"
    assert norm("Flabébé") == "flabebe"


def test_resolver_rules(resolver):
    r = resolver.resolve
    assert r("mrmime").keys == ("mr-mime",)                       # glued words
    assert r("giratina").keys == ("giratina-altered",)            # bare species → default
    assert r("indeedee-f").keys == ("indeedee-female",)           # separate female Pokémon
    g = r("garchomp-f")                                           # gender difference only
    assert g.keys == ("garchomp",) and g.female
    assert r("garchomp-mega-f").keys == ("garchomp-mega",) and r("garchomp-mega-f").female
    assert r("unown-f").keys == ("unown-f",) and not r("unown-f").female  # form F, not female
    assert r("meowstic-f-mega").keys == ("meowstic-female-mega",)
    assert r("meowstic-mega").keys == ("meowstic-male-mega",)     # via the default Pokémon's name
    assert r("pikachu-alola").keys == ("pikachu-alola-cap",)      # unique completion
    assert r("nidoran-f").keys == ("nidoran-f",)                  # a species, not a female mark
    assert r("charizard-mega") is None                            # ambiguous: X or Y
    assert r("pikachu-notaform") is None


def test_resolver_alcremie_spellings(resolver):
    for name in ("alcremie-caramel-swirl-berry", "alcremie-caramelswirl-berry",
                 "alcremie-caramelswirlcream-berrysweet"):
        assert resolver.resolve(name).keys == ("alcremie-caramel-swirl-berry-sweet",)
    # Cream only = the Strawberry Sweet.
    assert resolver.resolve("alcremie-lemon").keys == ("alcremie-lemon-cream-strawberry-sweet",)


def test_best_guess_is_a_hint_only(resolver):
    assert resolver.best_guess("pikachu-notaform") == "pikachu"
    assert resolver.best_guess("syclant") is None


# ── the six cases from the issue, across sources ────────────────────────────

def test_variety_giratina_origin(pokeapi, showdown, pokesprite, koenig):
    assert _keys(pokeapi.match("sprites/pokemon/other/official-artwork/10007.png")) == ("giratina-origin",)
    assert _keys(showdown.match("home/giratina-origin.png")) == ("giratina-origin",)
    assert _keys(pokesprite.match("pokemon-gen8/regular/giratina-origin.png")) == ("giratina-origin",)
    assert _keys(koenig.match(KG + "Giratina-Origin.png")) == ("giratina-origin",)


def test_form_entry_cosmetic_shellos_east(pokeapi, showdown, pokesprite, koenig):
    assert _keys(pokeapi.match("sprites/pokemon/other/home/422-east.png")) == ("shellos-east",)
    assert _keys(pokeapi.match("sprites/pokemon/versions/generation-iv/platinum/422-e.png")) == ("shellos-east",)
    assert _keys(showdown.match("gen5/shellos-east.png")) == ("shellos-east",)
    assert _keys(pokesprite.match("pokemon-gen8/regular/shellos-east.png")) == ("shellos-east",)
    assert _keys(koenig.match(KG + "Shellos-East.png")) == ("shellos-east",)
    # The plain file is the default (West) form.
    assert _keys(showdown.match("gen5/shellos.png")) == ("shellos", "shellos-west")


def test_female_form_indeedee_f(pokeapi, showdown, pokesprite, koenig):
    assert _keys(pokeapi.match("sprites/pokemon/other/home/10186.png")) == ("indeedee-female",)
    assert _keys(showdown.match("home/indeedee-f.png")) == ("indeedee-female",)
    assert _keys(pokesprite.match("pokemon-gen8/regular/female/indeedee.png")) == ("indeedee-female",)
    assert _keys(koenig.match(KG + "Indeedee-F.png")) == ("indeedee-female",)


def test_gender_difference_is_a_flag(pokeapi, showdown, pokesprite):
    m = pokeapi.match("sprites/pokemon/female/445.png")
    assert m.keys == ("garchomp",) and m.female
    m = showdown.match("gen5/garchomp-f.png")
    assert m.keys == ("garchomp",) and m.female
    m = pokesprite.match("pokemon-gen8/shiny/female/pyroar.png")
    assert m.keys == ("pyroar-female",) and m.shiny  # Pyroar's female is a PokéAPI form


def test_mega_charizard_x(pokeapi, showdown, koenig):
    assert _keys(pokeapi.match("sprites/pokemon/other/home/10034.png")) == ("charizard-mega-x",)
    assert _keys(showdown.match("dex/charizard-megax.png")) == ("charizard-mega-x",)
    assert _keys(koenig.match(KG + "Charizard-Megax.png")) == ("charizard-mega-x",)


def test_za_mega_garchomp_z(pokeapi, showdown, koenig):
    assert _keys(pokeapi.match("sprites/pokemon/other/official-artwork/10309.png")) == ("garchomp-mega-z",)
    assert _keys(showdown.match("home/garchomp-megaz.png")) == ("garchomp-mega-z",)
    m = koenig.match(KG + "Garchomp-Megaz-3DS-★.png")
    assert m.keys == ("garchomp-mega-z",) and m.shiny and m.style == "3ds" and not m.bonus


def test_gen9_sprigatito(pokeapi, bamq, showdown):
    m = pokeapi.match("sprites/pokemon/versions/generation-ix/scarlet-violet/906.png")
    assert m.keys == ("sprigatito",) and m.kind == FRONT and m.gen == 9 and m.game == "scarlet-violet"
    m = bamq.match("pokemon/shiny/sprigatito.png")
    assert m.keys == ("sprigatito",) and m.kind == ICON and m.shiny and m.style == "gen9"
    assert _keys(showdown.match("dex/sprigatito.png")) == ("sprigatito",)


# ── source layouts and quirks ───────────────────────────────────────────────

def test_pokeapi_layout(pokeapi):
    m = pokeapi.match("sprites/pokemon/versions/generation-v/black-white/animated/shiny/female/445.gif")
    assert (m.kind, m.gen, m.game, m.style, m.shiny, m.female) == (FRONT, 5, "black-white", "animated", True, True)
    m = pokeapi.match("sprites/pokemon/versions/generation-viii/sword-shield/icons/female/445.png")
    assert (m.kind, m.gen, m.game, m.female) == (ICON, 8, "sword-shield", True)
    m = pokeapi.match("sprites/pokemon/versions/generation-v/icons/animated/25.png")
    assert (m.kind, m.gen, m.game, m.style) == (ICON, 5, None, "animated")
    m = pokeapi.match("sprites/pokemon/other/official-artwork/versions/generation-i/red-and-blue/6.png")
    assert (m.kind, m.gen, m.game) == (ARTWORK, 1, "red-and-blue")
    m = pokeapi.match("sprites/pokemon/25.png")
    assert (m.kind, m.style) == (FRONT, "default")
    assert pokeapi.match("sprites/pokemon/README.md") is None


def test_pokeapi_quirks(pokeapi):
    # "e" means East only for Shellos/Gastrodon.
    assert _keys(pokeapi.match("sprites/pokemon/201-e.png")) == ("unown-e",)
    # Scarlet/Violet icons above the last Pokémon ID use form IDs.
    assert _keys(pokeapi.match(
        "sprites/pokemon/versions/generation-ix/scarlet-violet/icons/10344.png")) == ("sinistea-antique",)
    # A Pokémon's own form name after its ID.
    assert _keys(pokeapi.match("sprites/pokemon/1007-sprinting.png")) == ("koraidon-sprinting-build",)
    m = pokeapi.match("sprites/pokemon/412-beta.png")
    assert m.keys == ("burmy", "burmy-plant") and m.bonus
    m = pokeapi.match("sprites/pokemon/egg.png")
    assert not m.keys and m.known
    m = pokeapi.match("sprites/pokemon/shiny/775-form-1.png")  # Komala, another pose
    assert m.bonus and m.shiny and m.keys and m.keys[0] == "komala"


def test_showdown_folders_and_base_formes(showdown):
    m = showdown.match("gen5ani-shiny/pikachu.gif")
    assert (m.kind, m.gen, m.style, m.shiny) == (FRONT, 5, "animated", True)
    assert showdown.match("ani/pikachu.gif").style == "animated-3d"
    assert showdown.match("home-shiny/pikachu.png").kind == HOME
    # Showdown's bare names are its base formes, not PokéAPI's defaults.
    assert _keys(showdown.match("home/xerneas.png")) == ("xerneas-active",)
    assert _keys(showdown.match("home/maushold.png")) == ("maushold-family-of-three",)
    assert _keys(showdown.match("home/minior.png")) == ("minior-red",)
    assert _keys(showdown.match("gen4/rotom-m.png")) == ("rotom-mow",)
    assert _keys(showdown.match("dex/ogerpon-wellspring.png")) == ("ogerpon-wellspring-mask",)
    m = showdown.match("dex/ogerpon-tealtera.png")
    assert m.keys == ("ogerpon",) and m.bonus


def test_showdown_extras_are_known_not_guessed(showdown):
    for path in ("gen5/syclant.png", "gen5/pokestarufo.png", "gen1/missingno.png", "dex/egg.png"):
        m = showdown.match(path)
        assert not m.keys and m.known, path
    # Misnamed sprites of real Pokémon are bonus art, not extras.
    m = showdown.match("gen5ani/swepa.gif")
    assert m.keys == ("spewpa", "spewpa-icy-snow") and m.bonus  # + its default form
    m = showdown.match("dex/english.png")
    assert m.keys == ("grovyle",) and m.bonus
    m = showdown.match("gen5/pikachu-notaform.png")
    assert not m.keys and not m.known and m.guess == "pikachu"
    assert "pikachu-notaform" in m.reason


def test_box_icon_layout(pokesprite):
    m = pokesprite.match("pokemon-gen7x/regular/right/unown-b.png")
    assert m.keys == ("unown-b",) and m.style == "gen7x-right"
    m = pokesprite.match("pokemon-gen8/regular/egg.png")
    assert m.known and not m.keys


def test_koenig_names(koenig):
    assert parse_koenig_name("Blaziken-F-3DS-ORAS-★") == (["Blaziken", "F"], "3ds-oras", True)
    assert parse_koenig_name("Scyther-Switch-LGPE-F") == (["Scyther", "F"], "switch-lgpe", False)
    assert parse_koenig_name("Nidoran♀") == (["Nidoran", "f"], "default", False)
    assert _keys(koenig.match(KG + "Nidoran♀-3DS.png")) == ("nidoran-f",)
    assert _keys(koenig.match(KG + "Minior-Core-Blue.png")) == ("minior-blue",)


def test_koenig_mega_stone_icons_are_the_regular_pokemon(koenig):
    # Let's Go / Sword-Shield have no Mega icons: these show the regular
    # Pokémon with its Mega Stone, so they're a bonus of that Pokémon.
    for name, key in (("Garchomp-Megaz-Switch-SwSh", "garchomp"),
                      ("Meowstic-Mega-F-Switch-SwSh-★", "meowstic-female"),
                      ("Charizard-Megax-Switch-LGPE", "charizard")):
        m = koenig.match(KG + name + ".png")
        assert key in _keys(m) and m.bonus, name
    # the plain names are the Megas themselves
    assert _keys(koenig.match(KG + "Meowstic-F-Mega.png")) == ("meowstic-female-mega",)
    m = koenig.match(KG + "Garchomp-Megaz.png")
    assert _keys(m) == ("garchomp-mega-z",) and not m.bonus


def test_koenig_extras_are_bonus_never_default(koenig):
    m = koenig.match(KG + "Pikachu-GO-Fall2019.png")
    assert m.keys == ("pikachu",) and m.bonus
    m = koenig.match(KG + "Charizard-Megax-Bonus-SmashBrawl.png")
    assert m.keys == ("charizard-mega-x",) and m.bonus
    # "Extra" icons can be real forms.
    m = koenig.match(KG + "Koraidon-Extra-GlidingBuild.png")
    assert m.keys == ("koraidon-gliding-build",) and not m.bonus
    m = koenig.match(KG + "Browt.png")
    assert m.known and "isn't in PokéAPI" in m.reason
    assert koenig.match(KG + "Egg-2km.png").reason == "egg icon"
    assert koenig.match("apps/pokemon-sprite/data.json") is None


# ── image sizes ─────────────────────────────────────────────────────────────

def png(w: int, h: int, tag: bytes = b"") -> bytes:
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", w, h) + b"\x08\x06\x00\x00\x00" + tag


def test_image_size_formats(tmp_path):
    cases = {
        "a.png": png(96, 64),
        "b.gif": b"GIF89a" + struct.pack("<HH", 40, 30) + b"\x00" * 8,
        "c.webp": b"RIFF\x00\x00\x00\x00WEBPVP8X" + b"\x00" * 8 + (99).to_bytes(3, "little")
                  + (140).to_bytes(3, "little"),
        "d.webp": b"RIFF\x00\x00\x00\x00WEBPVP8L\x00\x00\x00\x00\x2f"
                  + ((128 - 1) | ((64 - 1) << 14)).to_bytes(4, "little"),
        "e.svg": b'<?xml version="1.0"?><svg xmlns="x" viewBox="0 0 300 200"></svg>',
        "f.svg": b'<svg width="48px" height="32" viewBox="0 0 1 1"></svg>',
        "g.png": b"not an image",
    }
    want = {"a.png": (96, 64), "b.gif": (40, 30), "c.webp": (100, 141), "d.webp": (128, 64),
            "e.svg": (300, 200), "f.svg": (48, 32), "g.png": None}
    for name, data in cases.items():
        (tmp_path / name).write_bytes(data)
        assert image_size(tmp_path / name) == want[name], name


# ── building the index ──────────────────────────────────────────────────────

def _publish(settings: Settings, source: str, files: dict[str, bytes], revision: str = "r1") -> None:
    root = settings.data_dir / "upstream" / source / revision
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    RevisionStore(settings, source).publish(revision, f"{source}@{revision}", root, list(files))


def _names_files() -> dict[str, bytes]:
    return {f"data/v2/csv/{p.name}": p.read_bytes() for p in FIXTURE_CSV.glob("*.csv")}


@pytest.fixture
def data(tmp_path) -> Settings:
    s = Settings(data_dir=tmp_path / "data")
    _publish(s, "pokeapi-data", _names_files())
    _publish(s, "pokeapi", {
        "sprites/pokemon/487.png": png(96, 96, b"a"),
        "sprites/pokemon/other/home/10007.png": png(512, 512, b"b"),
        "sprites/pokemon/other/official-artwork/10007.png": png(475, 475, b"c"),
        "sprites/pokemon/versions/generation-viii/sword-shield/icons/10007.png": png(68, 68, b"d"),
        "sprites/pokemon/egg.png": png(40, 40, b"e"),
        "sprites/pokemon/201-zzz.png": png(40, 40, b"f"),
    })
    _publish(s, "showdown", {"home/giratina-origin.png": png(192, 192, b"g")}, revision="2026-11-30")
    return s


def _quiet(*_a, **_k):
    pass


def test_build_indexes_every_image(data):
    result = build_index(data, log=_quiet)
    assert result.sources["pokeapi"].assets == 6
    assert result.sources["pokeapi"].matched == 4
    assert result.sources["pokeapi"].known == 1 and result.sources["pokeapi"].unmatched == 1
    assert {"pokesprite", "bamq", "koenig"} <= set(result.skipped)

    conn = connect(index_path(data.data_dir))
    rows = conn.execute(
        "SELECT a.source_id, a.path, a.kind, a.width, a.height, s.revision FROM asset a"
        " JOIN asset_key k ON k.asset_id = a.id JOIN source s ON s.id = a.source_id"
        " WHERE k.pokemon_key = 'giratina-origin' ORDER BY a.source_id, a.path").fetchall()
    assert [(r[0], r[2], r[3], r[4], r[5]) for r in rows] == [
        ("pokeapi", "home", 512, 512, "r1"),
        ("pokeapi", "artwork", 475, 475, "r1"),
        ("pokeapi", "icon", 68, 68, "r1"),
        ("showdown", "home", 192, 192, "2026-11-30"),
    ]
    un = conn.execute("SELECT a.path, u.reason, u.guess, u.known FROM unmatched u"
                      " JOIN asset a ON a.id = u.asset_id ORDER BY a.path").fetchall()
    assert [tuple(r) for r in un] == [
        ("sprites/pokemon/201-zzz.png", "no PokéAPI form 'zzz' for unown (201)", "unown", 0),
        ("sprites/pokemon/egg.png", "egg sprite", None, 1),
    ]
    # Giratina (default Altered) has a front sprite but nothing else here.
    assert coverage(conn)[487] == [ICON, HOME, ARTWORK]


def test_build_writes_dex_data_for_the_admin_list(data):
    build_index(data, log=_quiet)
    conn = connect(index_path(data.data_dir))
    assert tuple(conn.execute("SELECT name, generation FROM species WHERE id = 487").fetchone()) == ("giratina", 4)
    types = conn.execute("SELECT type FROM pokemon_type WHERE pokemon_id = 6 ORDER BY slot").fetchall()
    assert [t[0] for t in types] == ["fire", "flying"]
    # Only the regional dexes a game uses (kGameToPokedexNames); not "national".
    dexes = {r[0] for r in conn.execute("SELECT DISTINCT pokedex FROM dex_number")}
    assert "kanto" in dexes and "national" not in dexes
    assert game_order(conn, "rb")[25] == 25 and game_order(conn, "nope") is None
    # X/Y: three sub-dexes merged in order, each numbered after the last.
    xy = game_order(conn, "xy")
    central = dict(conn.execute("SELECT species_id, number FROM dex_number WHERE pokedex = 'kalos-central'"))
    assert all(xy[sp] == n for sp, n in central.items())
    assert min(n for sp, n in xy.items() if sp not in central) > max(central.values())


def test_build_without_dex_csvs_writes_species_only(tmp_path):
    s = Settings(data_dir=tmp_path / "data")
    _publish(s, "pokeapi-data", {k: v for k, v in _names_files().items() if k.split("/")[-1] in CSV_FILES})
    lines = []
    build_index(s, log=lines.append)
    conn = connect(index_path(s.data_dir))
    assert conn.execute("SELECT COUNT(*) FROM species").fetchone()[0] == 28
    assert conn.execute("SELECT COUNT(*) FROM pokemon_type").fetchone()[0] == 0
    assert any("no type/dex data yet" in line for line in lines)


def test_rebuild_reuses_sizes_and_keeps_manual_matches(data):
    build_index(data, log=_quiet)
    conn = connect(index_path(data.data_dir))
    conn.execute("INSERT INTO manual_key VALUES ('pokeapi', 'sprites/pokemon/201-zzz.png', 'unown-z')")
    conn.close()

    result = build_index(data, log=_quiet)
    assert sum(s.sized for s in result.sources.values()) == 0  # every size reused
    conn = connect(index_path(data.data_dir))
    row = conn.execute("SELECT k.pokemon_key, k.match FROM asset_key k JOIN asset a ON a.id = k.asset_id"
                       " WHERE a.path = 'sprites/pokemon/201-zzz.png'").fetchone()
    assert tuple(row) == ("unown-z", "manual")
    assert conn.execute("SELECT COUNT(*) FROM unmatched WHERE known = 0").fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_rebuild_follows_a_new_revision(data):
    build_index(data, log=_quiet)
    _publish(data, "showdown", {"home/giratina-origin.png": png(192, 192, b"g"),
                                "home/shellos-east.png": png(192, 192, b"h")}, revision="2026-12-01")
    build_index(data, log=_quiet)
    conn = connect(index_path(data.data_dir))
    assert tuple(conn.execute("SELECT revision, asset_count FROM source WHERE id = 'showdown'").fetchone()) \
        == ("2026-12-01", 2)


def test_build_needs_the_names_source(tmp_path):
    with pytest.raises(IndexBuildError, match="import pokeapi-data"):
        build_index(Settings(data_dir=tmp_path), log=_quiet)


@pytest.mark.skipif(os.name == "nt", reason="flock lock is Linux-only (the container)")
def test_one_build_at_a_time(data):
    from app.importers.common import SourceImportError, lock, lock_path

    with lock(lock_path(data, "index")):
        with pytest.raises(SourceImportError, match="already running"):
            build_index(data, log=_quiet)


def test_cli(data, capsys):
    assert index_main(["unmatched"], settings=data) == 1  # no index yet
    assert index_main(["build"], settings=data) == 0
    assert index_main(["unmatched"], settings=data) == 1
    out = capsys.readouterr().out
    assert "201-zzz.png" in out and "(guess: unown)" in out and "1 unmatched" in out
    assert index_main(["unmatched", "--known"], settings=data) == 1
    assert "egg sprite" in capsys.readouterr().out
    assert index_main(["show", "giratina-origin"], settings=data) == 0
    assert "4 files for giratina-origin" in capsys.readouterr().out
    assert index_main(["coverage"], settings=data) == 1  # gaps in a 7-file data set
    assert "undocumented gap" in capsys.readouterr().out


def test_importer_cli_rebuilds_the_index(data, capsys, monkeypatch):
    from app.importers.__main__ import main as importers_main
    from app.importers.common import ImportResult

    def fake_import(settings, source, **_kw):
        _publish(settings, "showdown", {"home/shellos-east.png": png(192, 192, b"x")}, revision="2026-12-02")
        return ImportResult("showdown", "imported", RevisionStore(settings, "showdown").load_state().current)

    monkeypatch.setattr("app.importers.showdown_import.import_showdown", fake_import)
    assert importers_main(["import", "showdown"], settings=data) == 0
    assert "index: showdown: 1 images" in capsys.readouterr().out
    assert importers_main(["import", "showdown", "--no-index"], settings=data) == 0
    assert "index:" not in capsys.readouterr().out


def test_importer_cli_warns_when_names_are_missing(tmp_path, capsys, monkeypatch):
    from app.importers.__main__ import main as importers_main
    from app.importers.common import ImportResult

    settings = Settings(data_dir=tmp_path)

    def fake_import(settings, source, **_kw):
        _publish(settings, "showdown", {"home/pikachu.png": png(1, 1)}, revision="2026-12-02")
        return ImportResult("showdown", "imported", RevisionStore(settings, "showdown").load_state().current)

    monkeypatch.setattr("app.importers.showdown_import.import_showdown", fake_import)
    assert importers_main(["import", "showdown"], settings=settings) == 0  # the import succeeded
    assert "warning: index: no PokéAPI names yet" in capsys.readouterr().err


def test_games_match_the_apps_pokedex_filter():
    """Same game ids, names and gens as the app's formats.json, so both
    Pokédex filters offer the same games."""
    formats = Path(__file__).resolve().parents[2] / "assets" / "data" / "ps" / "formats.json"
    if not formats.is_file():
        pytest.skip("needs the whole repo checked out")
    raw = json.loads(formats.read_text(encoding="utf-8"))
    items = raw if isinstance(raw, list) else raw.get("formats", raw)
    app_games = [(f["id"], f["name"], f["gen"]) for f in items if isinstance(f, dict) and f.get("type") == "game"]
    assert [(g, label, gen) for g, label, gen, _ in GAMES] == app_games
