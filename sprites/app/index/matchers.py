"""Per-source matchers: a published file path → what it shows (#356).

Each matcher reads one source's folder layout (kind, generation, game, style,
shiny, female) and file name, and resolves the name to PokéAPI keys with
``Resolver``. A file it can't map gets no keys plus a ``reason`` and a
``guess``, and ends up in the unmatched report; a ``known`` reason marks
files that are expected to have no key (eggs, a CAP Pokémon, a costume).

Name rules carried over from the code that built URLs before the index:
``_SPRITE_SUFFIX_REMAP`` / ``_to_showdown_name`` / ``psFormExceptions`` in
``backend/app/services/pokemon_resolver.py`` and the suffix overrides in
``scripts/build_icon_map.py``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path

from app.index.names import Names
from app.index.resolve import Resolved, Resolver

IMAGE_EXTS = frozenset({".png", ".gif", ".webp", ".svg", ".jpg", ".jpeg"})

# Kinds the lookup API (#357) chooses between.
ICON, FRONT, HOME, ARTWORK, DREAM_WORLD, OTHER = (
    "icon", "battle_front", "home", "artwork", "dream_world", "other")

_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9}


@dataclass(frozen=True)
class Match:
    kind: str
    gen: int | None = None
    game: str | None = None
    style: str = ""
    shiny: bool = False
    female: bool = False
    # Cosmetic extra (koenig Bonus/GO icons, PokeAPI beta sprites): indexed
    # under its Pokémon, never chosen as a default.
    bonus: bool = False
    keys: tuple[str, ...] = ()
    reason: str | None = None  # why there are no keys
    guess: str | None = None
    known: bool = False  # the file is expected to have no key


def _split(path: str) -> tuple[list[str], str, str]:
    parts = path.split("/")
    name = parts[-1]
    stem, dot, ext = name.rpartition(".")
    return parts[:-1], (stem if dot else name), ("." + ext.lower() if dot else "")


def _apply(m: Match, found: Resolved | None, name: str, resolver: Resolver,
           *, female: bool = False) -> Match:
    if found is None:
        return replace(m, reason=f"no PokéAPI name for {name!r}", guess=resolver.best_guess(name))
    return replace(m, keys=found.keys, female=m.female or found.female or female)


def _resolve_female(resolver: Resolver, name: str, aliases: dict[str, str]) -> Resolved | None:
    """A file in a female/ folder: the separate female Pokémon/form when
    PokéAPI has one (female/indeedee → indeedee-female), else the plain
    name with the female flag."""
    base = aliases.get(name, name)
    return resolver.resolve(f"{base}-female") or resolver.resolve(name, aliases)


# Last words of art that shows a Pokémon in a look PokéAPI has no form for.
# The file is indexed under the rest of the name as a bonus: never a default.
BONUS_WORDS: dict[str, str] = {
    "beta": "pre-release (beta) sprite",
    "noble": "Hisuian noble (Legends: Arceus)",
    "nomask": "Ogerpon without its mask",
    "tera": "Terastallized Ogerpon",
    "plain": "Alcremie with no sweet",
    "shadow": "Shadow Pokémon (Colosseum/XD)",
    "gen7": "older Gen 7 icon",
    "old": "older sprite",
    "front": "front-facing variant",
    "blank": "Spinda without spots",
    "filled": "Spinda with full spots",
}


def _resolve_bonus(resolver: Resolver, name: str, aliases: dict[str, str]) -> Resolved | None:
    """``name`` minus a trailing bonus word, or None."""
    words = aliases.get(name, name).split("-")
    if len(words) > 1 and words[-1] in BONUS_WORDS:
        return resolver.resolve("-".join(words[:-1]), aliases)
    return None


def _named(m: Match, resolver: Resolver, name: str, aliases: dict[str, str],
           extras: dict[str, str], *, female: bool = False) -> Match:
    """Resolve a source name: known extra, PokéAPI keys, keys + bonus, or unmatched."""
    if name in extras:
        return replace(m, reason=extras[name], known=True)
    found = (_resolve_female(resolver, name, aliases) if female
             else resolver.resolve(name, aliases))
    if found is None:
        bonus = _resolve_bonus(resolver, name, aliases)
        if bonus:
            return replace(m, keys=bonus.keys, female=m.female or bonus.female or female, bonus=True)
    return _apply(m, found, name, resolver, female=female)


# ── PokeAPI/sprites ─────────────────────────────────────────────────────────

# File suffix → PokéAPI form identifier, where the repo's spelling differs
# (the reverse of the backend's _SPRITE_SUFFIX_REMAP is already covered:
# PokéAPI's own form identifiers are the short ones, e.g. shellos "east").
POKEAPI_SUFFIX_ALIASES: dict[str, str] = {
    "archipalego": "archipelago",  # 666-archipalego.png: typo upstream
    "sprint": "spring",             # 585-sprint / 586-sprint: typo upstream
    "eternalflower": "eternal",     # 670-eternalflower: AZ's Floette
}

# Whole file names, for aliases that only hold for one species
# ("e" is East for Shellos/Gastrodon but form E for Unown).
POKEAPI_STEM_ALIASES: dict[str, str] = {
    "422-e": "422-east",
    "423-e": "423-east",
}

POKEAPI_EXTRAS: dict[str, str] = {
    "0": "placeholder (no Pokémon)",
    "egg": "egg sprite",
    "egg-manaphy": "Manaphy egg sprite",
    "substitute": "Substitute doll",
}

# Whole file names of art that shows a Pokémon in a look PokéAPI has no form
# for: (Pokémon ID, why). Indexed as a bonus of that Pokémon.
POKEAPI_BONUS_STEMS: dict[str, tuple[int, str]] = {
    "775-form-1": (775, "Komala in another pose"),
}


class PokeApiMatcher:
    source = "pokeapi"

    def __init__(self, names: Names, resolver: Resolver, root: Path):
        self.names, self.resolver = names, resolver
        self.max_pokemon = max(names.pokemon, default=0)

    def match(self, path: str) -> Match | None:
        dirs, stem, ext = _split(path)
        if ext not in IMAGE_EXTS or dirs[:2] != ["sprites", "pokemon"]:
            return None
        base = self._layout(dirs[2:])
        if stem in POKEAPI_EXTRAS:
            return replace(base, reason=POKEAPI_EXTRAS[stem], known=True)
        if stem in POKEAPI_BONUS_STEMS:
            keys = self.names.keys_for_pokemon(POKEAPI_BONUS_STEMS[stem][0])
            if keys:
                return replace(base, keys=keys, bonus=True)
        return self._stem(base, POKEAPI_STEM_ALIASES.get(stem, stem))

    def _layout(self, dirs: list[str]) -> Match:
        shiny, female = "shiny" in dirs, "female" in dirs
        rest = [d for d in dirs if d not in ("shiny", "female")]
        m = Match(OTHER, shiny=shiny, female=female)
        if not rest:
            return replace(m, kind=FRONT, style="default")
        if rest[0] == "other" and len(rest) >= 2:
            kind = {"home": HOME, "official-artwork": ARTWORK, "dream-world": DREAM_WORLD}.get(rest[1], OTHER)
            m = replace(m, kind=kind)
            # other/official-artwork/versions/generation-i/red-and-blue/
            if rest[2:3] == ["versions"] and len(rest) >= 5:
                m = replace(m, gen=_gen(rest[3]), game=rest[4], style="/".join(rest[5:]))
            return m
        if rest[0] == "versions" and len(rest) >= 3:
            gen = _gen(rest[1])
            if rest[2] == "icons":  # versions/generation-v/icons/animated/
                return replace(m, kind=ICON, gen=gen, style="/".join(rest[3:]))
            game = rest[2]
            if rest[3:4] == ["icons"]:  # versions/generation-ix/scarlet-violet/icons/
                return replace(m, kind=ICON, gen=gen, game=game, style="/".join(rest[4:]))
            return replace(m, kind=FRONT, gen=gen, game=game, style="/".join(rest[3:]))
        return m

    def _stem(self, m: Match, stem: str) -> Match:
        hit = re.fullmatch(r"(\d+)(?:-(.+))?", stem)
        if not hit:
            return replace(m, reason=f"file name {stem!r} isn't <id> or <id>-<form>",
                           guess=self.resolver.best_guess(stem))
        num, suffix = int(hit.group(1)), hit.group(2)
        if suffix is None:
            keys = self.names.keys_for_pokemon(num)
            if not keys and num > self.max_pokemon and num in self.names.forms:
                # Scarlet/Violet icons for form-only entries are numbered by
                # form ID (10344 = sinistea-antique). Only above the highest
                # Pokémon ID, where the two numberings can't be confused.
                keys = (self.names.forms[num].name,)
            return replace(m, keys=keys) if keys else replace(m, reason=f"no PokéAPI Pokémon {num}")

        suffix = POKEAPI_SUFFIX_ALIASES.get(suffix, suffix)
        pokemon = self.names.pokemon.get(num)
        species = self.names.species.get(num)
        if suffix in BONUS_WORDS:
            keys = self.names.keys_for_pokemon(num)
            if keys:
                return replace(m, keys=keys, bonus=True)
        # <species id>-<form>: 422-east, 201-b, 869-ruby-cream-star-sweet.
        if species is not None:
            found = self.resolver.resolve(f"{species.name}-{suffix}")
            if found:
                return _apply(m, found, stem, self.resolver)
        # <pokemon id>-<form>: a variety's own form, e.g. 10269-drive-mode.
        if pokemon is not None:
            if pokemon.name.endswith(f"-{suffix}"):
                return replace(m, keys=self.names.keys_for_pokemon(num))
            found = self.resolver.resolve(f"{pokemon.name}-{suffix}")
            if found:
                return _apply(m, found, stem, self.resolver)
        base = species.name if species else pokemon.name if pokemon else str(num)
        return replace(m, reason=f"no PokéAPI form {suffix!r} for {base} ({num})",
                       guess=self.resolver.best_guess(base))


def _gen(folder: str) -> int | None:
    return _ROMAN.get(folder.removeprefix("generation-"))


# ── Pokémon Showdown ────────────────────────────────────────────────────────

# Showdown sprite id (toID(species)-toID(forme)) → PokéAPI name, where the
# letters differ. Includes the reverse of the backend's psFormExceptions.
SHOWDOWN_ALIASES: dict[str, str] = {
    # A bare Showdown name is the species' baseForme, which differs from
    # PokéAPI's default form for these (checked against Showdown's pokedex).
    "maushold": "maushold-family-of-three",
    "minior": "minior-red",          # Red Core; minior-meteor is the meteor
    "xerneas": "xerneas-active",     # PokéAPI's default Xerneas is Neutral
    "ogerpon-teal": "ogerpon",
    "ogerpon-wellspring": "ogerpon-wellspring-mask",
    "ogerpon-hearthflame": "ogerpon-hearthflame-mask",
    "ogerpon-cornerstone": "ogerpon-cornerstone-mask",
    "ogerpon-tealtera": "ogerpon-tera",
    "ogerpon-wellspringtera": "ogerpon-wellspring-mask-tera",
    "ogerpon-hearthflametera": "ogerpon-hearthflame-mask-tera",
    "ogerpon-cornerstonetera": "ogerpon-cornerstone-mask-tera",
    "necrozma-dawnwings": "necrozma-dawn",
    "necrozma-duskmane": "necrozma-dusk",
    "darmanitan-galar": "darmanitan-galar-standard",
    "greninja-bond": "greninja-battle-bond",
    "rockruff-dusk": "rockruff-own-tempo",
    "maushold-four": "maushold-family-of-four",
    "minior-meteor": "minior-red-meteor",
    "floette-az": "floette-eternal",
    "pikachu-kantocap": "pikachu-original-cap",
    "meowstic-fmega": "meowstic-female-mega",
    "meowstic-mmega": "meowstic-male-mega",
    "unown-em": "unown-exclamation",
    "unown-qm": "unown-question",
    # Old one-letter Rotom forms.
    "rotom-h": "rotom-heat", "rotom-w": "rotom-wash", "rotom-m": "rotom-mow", "rotom-s": "rotom-fan",
    # Totems: PokéAPI puts -totem before the form.
    "raticate-alola-totem": "raticate-totem-alola", "raticate-alolatotem": "raticate-totem-alola",
    "raticate-totem": "raticate-totem-alola", "raticate-totem-a": "raticate-totem-alola",
    "marowak-alolatotem": "marowak-totem",
    "mimikyu-totem": "mimikyu-totem-disguised",
    "mimikyu-busted-totem": "mimikyu-totem-busted", "mimikyu-bustedtotem": "mimikyu-totem-busted",
    # Typos upstream.
    "deerling-sprint": "deerling-spring", "sawsbuck-sprint": "sawsbuck-spring",
    "rowlett": "rowlet", "sinsitcha": "sinistcha", "sinsitcha-masterpiece": "sinistcha-masterpiece",
    "siilvally-rock": "silvally-rock", "camperupt-mega": "camerupt-mega",
    "shapedo-mega": "sharpedo-mega",
}

# Showdown sprites with no PokéAPI Pokémon: Create-A-Pokémon (CAP) fakemon,
# Pokéstar Studios props, MissingNo., and Showdown-only joke forms. A new
# CAP shows up as unmatched until it's added here.
SHOWDOWN_CAP = frozenset("""
    argalis arghonaut astrolotl aurumoth barboarch brattler breezi caimanoe caribolt carkoal
    cawdet cawmodore chromera chuggalong chuggon colossoil coribalis cresceidon crucibelle
    cupra cyclohm dorsoil draggalong duohm electrelk embirch equilibra fawnifer fidgit flarelm
    floatoy flox hemogoblin jumbao justyke kerfluffle kitsunoh krilowatt malaconda miasmaw
    miasmite mollux monohm mumbao naviathan necturine necturna nohface obliteryx pajantom
    plasmanta pluffle privatyke protowatt pyroak ramnarok rebble revenankh saharaja saharascal
    scattervein scratchet shox smogecko smoguana smokomodo snaelstrom snornut snugglow solotl
    stratagem swirlpool syclant syclar tactite tomohawk tyrantum venomicon volkraken
    volkritter voodoll voodoom ababo eldagoss scraptor farghonaut
""".split())

SHOWDOWN_EXTRAS: dict[str, str] = {
    "0": "placeholder (no Pokémon)",
    "egg": "egg sprite",
    "egg-manaphy": "Manaphy egg sprite",
    "substitute": "Substitute doll",
    "nidoran": "Nidoran with no gender: PokéAPI has only nidoran-f / nidoran-m",
    "hoopa-mega": "Showdown-only Mega (no PokéAPI form)",
}


# Misnamed or variant Showdown sprites of a real Pokémon (checked by eye):
# name → (PokéAPI name, why). Indexed as a bonus, so the regular file of the
# same folder stays the default.
SHOWDOWN_BONUS: dict[str, tuple[str, str]] = {
    "swepa": ("spewpa", "older Spewpa animation, misnamed upstream"),
    "english": ("grovyle", "Grovyle variant, misnamed upstream"),
    "floette-eternal-l": ("floette-eternal", "larger Eternal Floette animation"),
}


def _showdown_extra(stem: str) -> str | None:
    if stem in SHOWDOWN_EXTRAS:
        return SHOWDOWN_EXTRAS[stem]
    base = stem.removeprefix("frontshiny-").split("-")[0]
    if base in SHOWDOWN_CAP:
        return "Create-A-Pokémon (CAP), not a PokéAPI Pokémon"
    if base.startswith("pokestar"):
        return "Pokéstar Studios prop, not a PokéAPI Pokémon"
    if base.startswith("missingno"):
        return "MissingNo., not a PokéAPI Pokémon"
    return None

_SHOWDOWN_FOLDER = re.compile(r"(gen[1-6]|gen5ani|ani|dex|home)(-shiny)?")


class ShowdownMatcher:
    source = "showdown"

    def __init__(self, names: Names, resolver: Resolver, root: Path):
        self.resolver = resolver

    def match(self, path: str) -> Match | None:
        dirs, stem, ext = _split(path)
        if ext not in IMAGE_EXTS:
            return None
        folder = _SHOWDOWN_FOLDER.fullmatch(dirs[0]) if len(dirs) == 1 else None
        if folder is None:
            return Match(OTHER, reason=f"unknown Showdown folder {'/'.join(dirs)!r}")
        name, shiny = folder.group(1), bool(folder.group(2))
        if name == "home":
            m = Match(HOME, shiny=shiny)
        elif name == "gen5ani":
            m = Match(FRONT, gen=5, style="animated", shiny=shiny)
        elif name == "ani":
            m = Match(FRONT, style="animated-3d", shiny=shiny)
        elif name == "dex":
            m = Match(FRONT, style="dex", shiny=shiny)
        else:
            m = Match(FRONT, gen=int(name[3:]), shiny=shiny)
        if stem in SHOWDOWN_BONUS:
            found = self.resolver.resolve(SHOWDOWN_BONUS[stem][0])
            if found:
                return replace(m, keys=found.keys, bonus=True)
        extra = _showdown_extra(stem)
        if extra:
            return replace(m, reason=extra, known=True)
        return _named(m, self.resolver, stem, SHOWDOWN_ALIASES, {})


# ── PokeSprite and bamq (box icons) ─────────────────────────────────────────

# Icon slug → PokéAPI name, where the icon repos spell a form differently
# (the reverse of build_icon_map.py's SPECIES_SUFFIX_OVERRIDES).
POKESPRITE_ALIASES: dict[str, str] = {
    "calyrex-ice-rider": "calyrex-ice",
    "calyrex-shadow-rider": "calyrex-shadow",
    "darmanitan-galar": "darmanitan-galar-standard",
    "genesect-standard": "genesect",
    "ogerpon-teal-mask": "ogerpon",  # bamq: PokéAPI's default Ogerpon has no mask suffix
    "maushold": "maushold-family-of-three",  # bamq's bare Maushold (build_icon_map.py)
}

BOX_ICON_EXTRAS: dict[str, str] = {
    "egg": "egg icon",
    "egg-manaphy": "Manaphy egg icon",
    "unknown": "unknown-Pokémon icon",
    "unknown-gen5": "unknown-Pokémon icon (Gen 5 style)",
    "mega": "Mega Evolution badge, not a Pokémon",
}


class BoxIconMatcher:
    """``<set>/{regular,shiny}/[female/|right/]<slug>.png``: PokeSprite
    (pokemon-gen8, pokemon-gen7x) and bamq (pokemon)."""

    def __init__(self, names: Names, resolver: Resolver, root: Path, source: str):
        self.resolver, self.source = resolver, source

    def match(self, path: str) -> Match | None:
        dirs, stem, ext = _split(path)
        if ext not in IMAGE_EXTS or not dirs:
            return None
        icon_set = dirs[0]
        style = icon_set.removeprefix("pokemon-") if icon_set != "pokemon" else "gen9"
        rest = dirs[1:]
        if not rest:
            if stem in BOX_ICON_EXTRAS:
                return Match(ICON, style=style, reason=BOX_ICON_EXTRAS[stem], known=True)
            return Match(ICON, style=style, reason=f"icon outside regular/ and shiny/: {stem!r}")
        shiny = rest[0] == "shiny"
        female = "female" in rest[1:]
        if "right" in rest[1:]:
            style += "-right"
        m = Match(ICON, style=style, shiny=shiny)
        return _named(m, self.resolver, stem, POKESPRITE_ALIASES, BOX_ICON_EXTRAS, female=female)


# ── koenigderluegner/pokemon-sprites ────────────────────────────────────────

KOENIG_DATA = "apps/pokemon-sprite/data.json"
KOENIG_SPRITES = "apps/pokemon-sprite/sprites/"

_ARCEUS_PLATES = {
    "draco": "dragon", "dread": "dark", "earth": "ground", "fist": "fighting", "flame": "fire",
    "icicle": "ice", "insect": "bug", "iron": "steel", "meadow": "grass", "mind": "psychic",
    "pixie": "fairy", "sky": "flying", "splash": "water", "spooky": "ghost", "stone": "rock",
    "toxic": "poison", "zap": "electric",
}

# koenig name (lower case, style and shiny marks removed) → PokéAPI name.
KOENIG_ALIASES: dict[str, str] = {
    **{f"arceus-{plate}plate": f"arceus-{t}" for plate, t in _ARCEUS_PLATES.items()},
    "calyrex-icerider": "calyrex-ice",
    "calyrex-shadowrider": "calyrex-shadow",
    "darmanitan-galar": "darmanitan-galar-standard",
    "floette-eternal-mega": "floette-mega",  # Z-A's Mega Floette is AZ's Eternal Floette
    "magearna-presentday": "magearna",
    "magearna-presentday-mega": "magearna-mega",
    "magearna-originallivery": "magearna-original",
    "magearna-originallivery-mega": "magearna-original-mega",
    "minior-meteor": "minior-red-meteor",
    "necrozma-dawnwings": "necrozma-dawn",
    "necrozma-duskmane": "necrozma-dusk",
    "ogerpon-teal": "ogerpon",
    "oricorio-baille": "oricorio-baile",  # typo upstream
    "vivillon-icywind": "vivillon-icy-snow",  # typo upstream
    "pikachu-cosplay-belle": "pikachu-belle",
    "pikachu-cosplay-libre": "pikachu-libre",
    "pikachu-cosplay-phd": "pikachu-phd",
    "pikachu-cosplay-popstar": "pikachu-pop-star",
    "pikachu-cosplay-rockstar": "pikachu-rock-star",
    "tauros-paldea": "tauros-paldea-combat-breed",
    "terapagos-normal": "terapagos",
    "zacian-hero": "zacian",
    "zamazenta-hero": "zamazenta",
    "urshifu-rapid": "urshifu-rapid-strike",
    "urshifu-rapid-gmax": "urshifu-rapid-strike-gmax",
    "urshifu-single": "urshifu-single-strike",
    "urshifu-single-gmax": "urshifu-single-strike-gmax",
    **{f"minior-core-{c}": f"minior-{c}"
       for c in ("red", "orange", "yellow", "green", "blue", "indigo", "violet")},
    **{f"silvally-{t}memory": f"silvally-{t}"
       for t in ("bug", "dark", "dragon", "electric", "fairy", "fighting", "fire", "flying", "ghost",
                 "grass", "ground", "ice", "poison", "psychic", "rock", "steel", "water")},
}

# Misspelled species in koenig file names (first word, lower case).
KOENIG_SPECIES_TYPOS: dict[str, str] = {
    "amhparos": "ampharos",
}

KOENIG_BONUS_WORDS: dict[str, str] = {
    "typeless": "Arceus with no type",
    "cloakless": "Burmy without a cloak",
    "surfing": "Surfing Pikachu",
    "drone": "Rotom Drone",
}

# Words that start a koenig style when they come without 3DS/Switch.
_KOENIG_STYLE_WORDS = {"3DS": "3ds", "Switch": "switch", "SwSh": "swsh", "LGPE": "lgpe",
                       "Optional": "optional"}

KOENIG_EXTRAS: dict[str, str] = {
    "blank": "blank icon", "darkrust": "fan-made design, not a PokéAPI Pokémon", "placeholder": "placeholder icon",
    "placeholder-empty": "placeholder icon", "placeholder-gba": "placeholder icon",
    "substitute": "Substitute doll", "zygarde-cell": "Zygarde Cell, not a form",
    "zygarde-core": "Zygarde Core, not a form", "lavendertownghost": "Lavender Town ghost",
    "lavendertownghost-frlg": "Lavender Town ghost", "lavendertownghost-lgpe": "Lavender Town ghost",
    "lavendertownghost-lgpe-angry": "Lavender Town ghost", "lavendertownghost-rgby": "Lavender Town ghost",
}

KOENIG_EGG_ID = 9999  # data.json files its egg icons under this species number

# Name words that start a koenig cosmetic extra: <Pokémon>-Bonus-…, -GO-…, -Extra-…
_KOENIG_MARKERS = ("Bonus", "GO", "Extra", "Anime")

# koenig's Switch-style (Let's Go, Sword/Shield) icons named after a Mega
# (Absol-Mega-Switch-LGPE, Garchomp-Megaz-Switch-SwSh, Meowstic-Mega-F-
# Switch-SwSh) show the regular Pokémon with its Mega Stone beside it, not
# the Mega: those games have no Mega icons. The Mega's own icon is the
# plain name (Garchomp-Megaz, Meowstic-F-Mega).
_KOENIG_MEGA_STONE_STYLES = ("switch-lgpe", "switch-swsh")


def _is_mega_word(word: str) -> bool:
    return word.lower() in ("mega", "megax", "megay", "megaz")


@dataclass(frozen=True)
class _KoenigIcon:
    species_id: int
    categories: tuple[str, ...]


def parse_koenig_name(name: str) -> tuple[list[str], str, bool]:
    """``Garchomp-Megaz-F-3DS-★`` → (["Garchomp", "Megaz", "F"], "3ds", shiny).

    Style words start at 3DS or Switch (``Blaziken-3DS-ORAS`` → "3ds-oras",
    ``Salamence-Mega-Switch-SwSh-Optional1`` → "switch-swsh-optional1"); an
    F after them is the female mark and moves back to the name."""
    # Nidoran♀ / Nidoran♂ are PokéAPI's nidoran-f / nidoran-m.
    name = name.strip().replace("♀", "-f").replace("♂", "-m")
    words = [w for w in name.split("-") if w]
    shiny = bool(words) and words[-1] == "★"
    if shiny:
        words.pop()
    if words and words[0].lower() in KOENIG_SPECIES_TYPOS:
        words[0] = KOENIG_SPECIES_TYPOS[words[0].lower()]
    style = "default"
    for i, w in enumerate(words):
        if i > 0 and w in _KOENIG_STYLE_WORDS:
            tail = words[i:]
            words = words[:i]
            if "F" in tail:
                tail.remove("F")
                words.append("F")
            style = "-".join(t.lower() for t in tail)
            break
    return words, style, shiny


class KoenigMatcher:
    """Style, shiny and female come from the file name; koenig's data.json
    (when the revision has it) gives the species number and whether an icon
    is a cosmetic extra (Bonus, GO costume, Extra)."""

    source = "koenig"

    def __init__(self, names: Names, resolver: Resolver, root: Path):
        self.names, self.resolver = names, resolver
        self.max_species = max(names.species, default=0)
        self.icons: dict[str, _KoenigIcon] = {}
        data = root / KOENIG_DATA
        if data.is_file():
            for entry in json.loads(data.read_text(encoding="utf-8")):
                for pair in entry["icons"]:
                    for icon in (pair.get("regular"), pair.get("shiny")):
                        if icon:
                            self.icons[icon["name"].strip()] = _KoenigIcon(
                                entry["id"], tuple(icon.get("categories", ())))

    def match(self, path: str) -> Match | None:
        dirs, stem, ext = _split(path)
        if ext not in IMAGE_EXTS or not path.startswith(KOENIG_SPRITES):
            return None
        words, style, shiny = parse_koenig_name(stem)
        m = Match(ICON, style=style, shiny=shiny)
        icon = self.icons.get(stem.strip())
        name = "-".join(words).lower()

        if icon and icon.species_id == KOENIG_EGG_ID:
            return replace(m, reason="egg icon", known=True)
        if icon and icon.species_id > self.max_species:
            return replace(m, reason=f"species #{icon.species_id} isn't in PokéAPI's data yet", known=True)
        marker = next((i for i, w in enumerate(words) if w in _KOENIG_MARKERS), None)
        core_name = "-".join(words[:marker]).lower() if marker is not None else name
        if name in KOENIG_EXTRAS or core_name in KOENIG_EXTRAS:
            return replace(m, reason=KOENIG_EXTRAS.get(name) or KOENIG_EXTRAS[core_name], known=True)
        if marker is not None or (icon and icon.categories):
            return self._extra(m, words, marker, icon)

        if style.startswith(_KOENIG_MEGA_STONE_STYLES) and any(_is_mega_word(w) for w in words):
            # The regular Pokémon holding its Mega Stone: a bonus of that Pokémon.
            base = [w for w in words if not _is_mega_word(w)]
            found = self.resolver.resolve("-".join(base).lower(), KOENIG_ALIASES)
            if found:
                return self._checked(replace(m, keys=found.keys, female=found.female, bonus=True), icon)
            return replace(m, reason=f"no PokéAPI name for {'-'.join(base)!r} (Mega Stone icon)",
                           guess=self.resolver.best_guess("-".join(base)))

        plain = [w for w in words if w != "F"]
        if plain and plain[-1].lower() in KOENIG_BONUS_WORDS:
            found = self.resolver.resolve("-".join(plain[:-1]).lower(), KOENIG_ALIASES)
            if found:
                return replace(m, keys=found.keys, female=found.female or "F" in words, bonus=True)
        return self._checked(_named(m, self.resolver, name, KOENIG_ALIASES, {}), icon)

    def _extra(self, m: Match, words: list[str], marker: int | None, icon: _KoenigIcon | None) -> Match:
        """A cosmetic extra: its Pokémon/form (the words before the marker),
        as a bonus. "Extra" icons can be real forms (Koraidon-Extra-
        GlidingBuild = koraidon-gliding-build), so those are tried whole."""
        if marker is not None and words[marker] == "Extra":
            whole = [w for w in words if w != "Extra"]
            found = self.resolver.resolve("-".join(whole).lower(), KOENIG_ALIASES)
            if found and found.keys != self.names.keys_for((self.resolver.resolve(
                    "-".join(words[:marker]).lower(), KOENIG_ALIASES) or found).keys[0]):
                return self._checked(replace(m, keys=found.keys, female=found.female), icon)
        core = words[:marker] if marker is not None else words
        # The female mark can follow the extra's own words (…-Poikken-F).
        female = "F" in words[(marker or 0):]
        found = self.resolver.resolve("-".join(core).lower(), KOENIG_ALIASES) if core else None
        if found:
            return self._checked(replace(m, keys=found.keys, female=found.female or female, bonus=True), icon)
        if icon:
            keys = self.names.species_default_keys(icon.species_id)
            if keys:
                return replace(m, keys=keys, female=female, bonus=True)
        name = "-".join(words)
        return replace(m, reason=f"no PokéAPI name for {name!r}", guess=self.resolver.best_guess(name))

    def _checked(self, m: Match, icon: _KoenigIcon | None) -> Match:
        """Reject a match whose species disagrees with data.json's number."""
        if not m.keys or icon is None:
            return m
        sp = self.names.species_of(m.keys[0])
        if sp is None or sp.id != icon.species_id:
            return replace(m, keys=(), bonus=False, guess=m.keys[0],
                           reason=f"matched {m.keys[0]}, but data.json says species {icon.species_id}")
        return m


def matcher_for(source: str, names: Names, resolver: Resolver, root: Path):
    if source == "pokeapi":
        return PokeApiMatcher(names, resolver, root)
    if source == "showdown":
        return ShowdownMatcher(names, resolver, root)
    if source in ("pokesprite", "bamq"):
        return BoxIconMatcher(names, resolver, root, source)
    if source == "koenig":
        return KoenigMatcher(names, resolver, root)
    return None
