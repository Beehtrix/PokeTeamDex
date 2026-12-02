"""Sprite sources and what is imported from each: the git-hosted ones (#354)
and Pokémon Showdown's published sprite folders (#355).

Folder selection is a list of path rules. Each rule is a repo-relative folder
(ending in "/") or file. The longest rule that matches a path decides, so an
excluded folder can have a re-included subfolder (e.g. a 3D game folder is
skipped but its small icons/ folder is kept). ``exclude_names`` drops
folders with a given name at any depth (PokeAPI: every back/ folder).

Any field can be overridden on the server, without rebuilding the image, in
<DATA_DIR>/sources.toml:

    [pokeapi]
    ref = "0123abcd..."                 # pin a commit instead of tracking master
    exclude_extra = ["sprites/pokemon/other/dream-world/"]
    exclude_names = []                  # import back sprites again

    [koenig]
    enabled = false

    [showdown]
    folders_extra = ["itemicons"]       # mirror another Showdown folder too
    request_interval = 0.5              # seconds between requests
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

_PA = "sprites/pokemon/"
_PA_V = _PA + "versions/"


@dataclass(frozen=True)
class GitSource:
    name: str
    repo: str
    # Branch name (tracked: each import takes its latest commit) or a full
    # 40-character commit SHA (pinned).
    ref: str
    include: tuple[str, ...]
    exclude: tuple[str, ...] = ()
    # Folder names skipped at any depth, overriding every include rule
    # (e.g. "back" drops back sprites from every game folder).
    exclude_names: tuple[str, ...] = ()
    enabled: bool = True
    description: str = ""

    @property
    def pinned(self) -> bool:
        return is_full_sha(self.ref)

    def rules(self) -> list[tuple[str, bool]]:
        """(prefix, included) pairs, shortest first (so later ones win)."""
        rules = [(p, True) for p in self.include] + [(p, False) for p in self.exclude]
        return sorted(rules, key=lambda r: len(r[0]))

    def selects(self, path: str) -> bool:
        """Whether a repo-relative file path is imported."""
        if any(part in self.exclude_names for part in path.split("/")[:-1]):
            return False
        decision = False
        for prefix, included in self.rules():
            if _matches(path, prefix):
                decision = included
        return decision

    def sparse_patterns(self) -> list[str]:
        """Non-cone sparse-checkout patterns equivalent to ``selects``.

        Git applies them in order and the last match wins, the same as the
        longest-prefix rule above; the name exclusions come last so they
        always win. ``selects`` still filters the checkout, so the published
        files never depend on git's matching alone.
        """
        patterns = [("" if included else "!") + "/" + prefix for prefix, included in self.rules()]
        # No leading slash: gitignore syntax for "a folder with this name anywhere".
        return patterns + [f"!{name}/" for name in self.exclude_names]


@dataclass(frozen=True)
class ShowdownSource:
    """Pokémon Showdown's published sprites, mirrored over HTTP (#355).

    The sprites root does list its folders, but it also lists dozens we don't
    use (back sprites, per-game variants, trainers, AFD), so the folders to
    mirror are named here. Each folder's directory listing is the source of
    truth: its file names, sizes and modification times.
    """

    name: str
    base_url: str
    folders: tuple[str, ...]
    # Minimum seconds between two requests (listings and files alike).
    request_interval: float = 0.2
    user_agent: str = "PokeTeamDex-sprite-mirror/1.0"
    enabled: bool = True
    description: str = ""

    def folder_url(self, folder: str) -> str:
        return f"{self.base_url.rstrip('/')}/{folder}/"


Source = GitSource | ShowdownSource


def _matches(path: str, prefix: str) -> bool:
    return path.startswith(prefix) if prefix.endswith("/") else path == prefix


def is_full_sha(ref: str) -> bool:
    return len(ref) == 40 and all(c in "0123456789abcdef" for c in ref.lower())


SHOWDOWN_FOLDERS: tuple[str, ...] = (
    # Per-generation battle sprites. Gen 1 has no shiny folder, and there is
    # no gen6-shiny (both 404 upstream).
    "gen1",
    "gen2", "gen2-shiny",
    "gen3", "gen3-shiny",
    "gen4", "gen4-shiny",
    "gen5", "gen5-shiny",
    "gen6",
    # Animated: Black/White style (Gen 1-5) and the 3D models (all gens).
    "gen5ani", "gen5ani-shiny",
    "ani", "ani-shiny",
    # Static renders for gens without a battle sprite folder, and HOME.
    "dex", "dex-shiny",
    "home", "home-shiny",
)

DEFAULT_SOURCES: dict[str, Source] = {
    s.name: s
    for s in [
        GitSource(
            name="pokeapi",
            repo="https://github.com/PokeAPI/sprites.git",
            ref="master",  # the backend links to master today
            # Everything the app uses (~5.4 GB, 52k files): root front/shiny/
            # female, HOME, official artwork, dream world, Gen 1-6 game folders,
            # Gen 7 Ultra Sun/Ultra Moon, Gen 9 Scarlet/Violet, and every icons/
            # folder. No back sprites anywhere (unused; 3.8 GB in the 3D folders).
            include=(
                _PA,
                _PA_V + "generation-vii/lets-go-pikachu-lets-go-eevee/icons/",
                _PA_V + "generation-viii/brilliant-diamond-shining-pearl/icons/",
                _PA_V + "generation-viii/legends-arceus/icons/",
                _PA_V + "generation-viii/sword-shield/icons/",
                _PA_V + "generation-ix/champions/icons/",
                _PA_V + "generation-ix/legends-za/icons/",
            ),
            # Unused 3D render folders (~19 GB), and PokeAPI's Showdown copy
            # (the Showdown importer, #355, mirrors the original).
            exclude=(
                _PA + "other/showdown/",
                _PA_V + "generation-vii/lets-go-pikachu-lets-go-eevee/",
                _PA_V + "generation-viii/brilliant-diamond-shining-pearl/",
                _PA_V + "generation-viii/legends-arceus/",
                _PA_V + "generation-viii/sword-shield/",
                _PA_V + "generation-ix/champions/",
                _PA_V + "generation-ix/legends-za/",
            ),
            exclude_names=("back",),
            description="PokeAPI/sprites: game sprites, HOME, official artwork, icons",
        ),
        GitSource(
            name="pokesprite",
            repo="https://github.com/msikma/pokesprite.git",
            # Same pin as scripts/build_icon_map.py, so self-hosted icons match
            # shared/pokesprite_icons.json.
            ref="c5aaa610ff2acdf7fd8e2dccd181bca8be9fcb3e",
            include=("pokemon-gen7x/", "pokemon-gen8/"),
            description="msikma/pokesprite: Gen 1-8 box icons",
        ),
        GitSource(
            name="bamq",
            repo="https://github.com/bamq/pokemon-sprites.git",
            ref="c1958e7260a4bce93bd104e79966a27fb333c7aa",  # build_icon_map.py pin
            include=("pokemon/",),
            description="bamq/pokemon-sprites: Gen 9 box icons in PokeSprite style",
        ),
        GitSource(
            name="koenig",
            repo="https://github.com/koenigderluegner/pokemon-sprites.git",
            ref="main",
            # data.json: species number, style and category of every icon,
            # read by the index (#356).
            include=("apps/pokemon-sprite/sprites/", "apps/pokemon-sprite/data.json"),
            description="koenigderluegner/pokemon-sprites: menu icons incl. Legends Z-A Megas",
        ),
        GitSource(
            # Not images: PokéAPI's own Pokémon, form and species tables, the
            # names every indexed file is matched to (#356). ~170 KB.
            name="pokeapi-data",
            repo="https://github.com/PokeAPI/pokeapi.git",
            ref="master",
            # The type and dex tables feed the admin UI's list filters (#359).
            include=tuple(f"data/v2/csv/{f}" for f in
                          ("pokemon_species.csv", "pokemon.csv", "pokemon_forms.csv",
                           "types.csv", "pokemon_types.csv", "pokemon_form_types.csv",
                           "pokedexes.csv", "pokemon_dex_numbers.csv")),
            description="PokeAPI/pokeapi: Pokémon/form/species names and types, regional dexes (CSV) for the index",
        ),
        ShowdownSource(
            name="showdown",
            base_url="https://play.pokemonshowdown.com/sprites",
            folders=SHOWDOWN_FOLDERS,
            description="Pokémon Showdown: battle sprites per gen, animated, dex and HOME renders",
        ),
    ]
}


@dataclass
class _Override:
    ref: str | None = None
    repo: str | None = None
    enabled: bool | None = None
    include: list[str] | None = None
    exclude: list[str] | None = None
    include_extra: list[str] = field(default_factory=list)
    exclude_extra: list[str] = field(default_factory=list)
    exclude_names: list[str] | None = None


@dataclass
class _ShowdownOverride:
    base_url: str | None = None
    enabled: bool | None = None
    folders: list[str] | None = None
    folders_extra: list[str] = field(default_factory=list)
    request_interval: float | None = None
    user_agent: str | None = None


def load_sources(data_dir: Path) -> dict[str, Source]:
    """Defaults merged with <data_dir>/sources.toml, if present."""
    path = data_dir / "sources.toml"
    if not path.is_file():
        return dict(DEFAULT_SOURCES)
    with path.open("rb") as f:
        raw = tomllib.load(f)

    sources = dict(DEFAULT_SOURCES)
    for name, values in raw.items():
        if name not in sources:
            raise ValueError(f"{path}: unknown source [{name}] (known: {', '.join(sources)})")
        base = sources[name]
        if isinstance(base, ShowdownSource):
            sources[name] = _apply_showdown(path, base, values)
            continue
        try:
            o = _Override(**values)
        except TypeError as exc:
            raise ValueError(f"{path}: [{name}]: {exc}") from None
        sources[name] = replace(
            base,
            ref=o.ref or base.ref,
            repo=o.repo or base.repo,
            enabled=base.enabled if o.enabled is None else o.enabled,
            include=tuple(o.include if o.include is not None else base.include) + tuple(o.include_extra),
            exclude=tuple(o.exclude if o.exclude is not None else base.exclude) + tuple(o.exclude_extra),
            exclude_names=tuple(o.exclude_names if o.exclude_names is not None else base.exclude_names),
        )
    return sources


def _apply_showdown(path: Path, base: ShowdownSource, values: dict) -> ShowdownSource:
    try:
        o = _ShowdownOverride(**values)
    except TypeError as exc:
        raise ValueError(f"{path}: [{base.name}]: {exc}") from None
    folders = tuple(o.folders if o.folders is not None else base.folders) + tuple(o.folders_extra)
    for folder in folders:
        # One path segment: the importer joins it into URLs and file paths.
        if not folder or folder in (".", "..") or any(c in folder for c in "/\\?#%"):
            raise ValueError(f"{path}: [{base.name}]: bad folder name {folder!r}")
    if len(set(folders)) != len(folders):
        raise ValueError(f"{path}: [{base.name}]: folders are listed twice")
    if o.request_interval is not None and o.request_interval < 0:
        raise ValueError(f"{path}: [{base.name}]: request_interval must be >= 0")
    return replace(
        base,
        base_url=o.base_url or base.base_url,
        enabled=base.enabled if o.enabled is None else o.enabled,
        folders=folders,
        request_interval=base.request_interval if o.request_interval is None else o.request_interval,
        user_agent=o.user_agent or base.user_agent,
    )
