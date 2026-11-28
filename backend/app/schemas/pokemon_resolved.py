from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator


def _coerce_to_list(v: object) -> object:
    """Smogon sometimes sends a bare string where a list is expected (e.g.
    teratypes: "Fire" instead of ["Fire"]).  Wrap it so Pydantic validation
    passes without raising."""
    if isinstance(v, str):
        return [v]
    return v


_StrOrList = Annotated[list[str] | None, BeforeValidator(_coerce_to_list)]


class AbilityInfo(BaseModel):
    name: str
    is_hidden: bool
    slot: int


class MoveLearnDetail(BaseModel):
    version_group: str
    method: str        # "level-up", "machine", "egg", "tutor", "event"
    level: int | None  # None for non-level-up methods
    via_prevo: bool = False   # move is inherited from a pre-evolution
    prevo: str | None = None  # PS ID of the pre-evolution that teaches it


class MoveSummary(BaseModel):
    name: str
    learn_details: list[MoveLearnDetail]


class FlavorTextEntry(BaseModel):
    text: str
    language: str
    version: str


class MovesResponse(BaseModel):
    pokemon_id: int
    name: str
    gen: int | None = None  # generation the moves were filtered to; None = all gens
    moves: dict[int, list[MoveSummary]]  # keyed by gen; single-key when gen is specified


class FlavorTextResponse(BaseModel):
    pokemon_id: int
    name: str
    flavor_text_entries: list[FlavorTextEntry]


class EventMove(BaseModel):
    """A move absent from PokéAPI's learnset that Showdown's data supplies.

    Covers event distributions (S), but also egg moves (E) and tutor moves (T)
    that PokéAPI is missing for older generations.
    """

    name: str
    display_name: str
    generations: list[int]
    methods: list[str]  # e.g. ["event"], ["egg"], ["tutor"], ["level", "event"]
    via_prevo: bool = False   # move is inherited from a pre-evolution
    prevo: str | None = None  # PS ID of the pre-evolution that teaches it


class SmogonSet(BaseModel):
    """One competitive set from Smogon (pkmn.github.io/smogon).

    Arrays in moves/ability/item/nature/evs represent slash options
    (e.g. ["Calm Mind", ["Moonblast", "Flamethrower"]] means the set
    can run Moonblast OR Flamethrower in that slot).
    """

    moves: list[str | list[str]]
    ability: str | list[str] | None = None
    item: str | list[str] | None = None
    nature: str | list[str] | None = None
    evs: dict[str, int] | list[dict[str, int]] | None = None
    ivs: dict[str, int] | None = None
    teratypes: _StrOrList = None
    level: int | list[int] | None = None
    description: str | None = None


class SmogonFormatData(BaseModel):
    """One competitive format's data from Smogon.

    Slim (default / no includes=smogon): format_id only — no sets.
    Full (?includes[]=smogon or /pokemon/smogon/{id}): sets populated.
    """

    format_id: str
    sets: dict[str, SmogonSet] | None = None  # None in slim response


class SpriteUrls(BaseModel):
    """Slim sprite set — returned in the base pokemon response always."""

    official_artwork: str | None = None
    home: str | None = None


class SpriteUrlsFull(BaseModel):
    """Full sprite set — returned for varieties/forms when included,
    and always for the base pokemon."""

    official_artwork: str | None = None
    official_artwork_shiny: str | None = None
    official_artwork_female: str | None = None
    official_artwork_female_shiny: str | None = None
    home: str | None = None
    home_shiny: str | None = None
    home_female: str | None = None
    home_female_shiny: str | None = None
    game_front: str | None = None
    game_front_shiny: str | None = None
    game_front_female: str | None = None
    game_front_female_shiny: str | None = None
    icon: str | None = None              # Gen-specific icon sprite (gen 8/7); plain front sprite for gen ≤ 6
    icon_shiny: str | None = None        # Shiny PokeSprite/bamq box icon, else game_front_shiny (#334)
    icon_female: str | None = None       # Female box icon; PokéAPI female icon only for names the box map lacks (#334)
    icon_female_shiny: str | None = None # Shiny female box icon, else None (#334)


class VarietyData(BaseModel):
    """A species variant with its own /pokemon resource (Mega, regional, Gmax, etc.).

    Slim (default): name, pokemon_id, is_default, resolved_url.
    Full (?includes[]=varieties): adds types, base_stats, abilities, sprite_urls.

    resolved_url is always present — it points to the variety's own resolved
    endpoint so the client can fetch full data without knowing the numeric ID.
    """

    name: str
    pokemon_id: int
    is_default: bool
    resolved_url: str | None = None  # /pokemon/{pokemon_id}/resolved (None in stale cached rows)
    types: list[str] | None = None
    base_stats: dict[str, int] | None = None
    abilities: dict[str, str] | None = None
    sprite_urls: SpriteUrlsFull | None = None
    # Form classification flags
    is_mega: bool = False
    is_battle_only: bool = False
    is_gmax: bool = False
    # Trigger for activating this variety (at most one is non-null per variety)
    associated_item: str | None = None   # e.g. "charizardite-x"
    associated_move: str | None = None   # e.g. "dragon-ascent" (Rayquaza)
    associated_ability: str | None = None  # e.g. "stance-change" (Aegislash)


class FormData(BaseModel):
    """A cosmetic form-entry variant — no separate /pokemon resource.
    Same types/stats/abilities as the base; only sprites differ.

    Slim (default): name + front_sprite_url (constructed without an API call).
    Full (?includes[]=forms): adds the complete sprite_urls set.

    front_sprite_url is always present so the client can render a form chip
    without requesting the full forms endpoint.
    """

    name: str
    form_id: int | None = None
    is_default: bool = False
    front_sprite_url: str | None = None  # always set from sprites.front_default
    sprite_urls: SpriteUrlsFull | None = None


class SmogonResponse(BaseModel):
    """Full Smogon analyses for a single Pokémon, across all loaded formats.

    gen is null when no generation filter was applied (all formats returned).
    """

    pokemon_id: int
    gen: int | None  # null = all generations; int = filtered to that gen
    name: str
    smogon_analyses: list[SmogonFormatData] | None  # null while background load runs


class VarietiesResponse(BaseModel):
    """All non-default varieties of a base Pokémon species, always fully expanded."""

    pokemon_id: int
    gen: int
    name: str
    varieties: list[VarietyData]


class FormsResponse(BaseModel):
    """All cosmetic form-entries of a base Pokémon, always fully expanded with sprites."""

    pokemon_id: int
    gen: int
    name: str
    forms: list[FormData]


class PokemonResolvedResponse(BaseModel):
    """Aggregated Pokémon data from PokéAPI + Showdown + Smogon.

    `gen` reflects the generation the data was resolved for.
    `types` and `base_stats` are gen-accurate (e.g. Clefairy is Normal in gen ≤ 5).
    Supplement moves (event distributions, egg/tutor moves missing from PokéAPI)
    are merged directly into `moves` per gen rather than stored separately.
    `smogon_analyses` is null while the background load is in progress or when
    no Smogon data exists for this Pokémon.
    `varieties` and `forms` are slim by default; use ?includes[]=varieties,forms
    for full embedded data.
    """

    pokemon_id: int
    gen: int
    name: str
    # pokemon detail
    types: list[str]
    base_stats: dict[str, int]
    abilities: list[AbilityInfo]          # changed from dict[str, str]
    height: int = 0
    weight: int = 0
    base_experience: int | None = None
    species_name: str | None = None
    form_names: list[str] = []            # reserved; not currently populated by resolve()
    moves: dict[int, list[MoveSummary]] = {}  # slim: {}; full via ?includes[]=moves; keyed by gen
    moves_url: str | None = None          # /pokemon/moves/{pokemon_id}
    smogon_analyses: list[SmogonFormatData] | None
    smogon_url: str | None = None          # /pokemon/smogon/{pokemon_id}
    varieties: list[VarietyData]
    varieties_url: str | None = None       # /pokemon/varieties/{pokemon_id}
    forms: list[FormData]
    forms_url: str | None = None           # /pokemon/forms/{pokemon_id}
    sprite_urls: SpriteUrlsFull
    resolved_at: datetime
    # species detail
    genus: str | None = None
    generation_name: str = "generation-ix"
    gender_rate: int | None = None
    capture_rate: int | None = None
    base_happiness: int | None = None
    hatch_counter: int | None = None
    growth_rate: str | None = None
    egg_groups: list[str] = []
    flavor_text_entries: list[FlavorTextEntry] = []  # slim: []; full via ?includes[]=flavor
    flavor_text_url: str | None = None     # /pokemon/flavor-text/{pokemon_id}
    is_baby: bool = False
    is_legendary: bool = False
    is_mythical: bool = False
    # Form classification flags (mirrors VarietyData fields for variety pokemon)
    is_mega: bool = False
    is_battle_only: bool = False
    is_gmax: bool = False
    associated_item: str | None = None
    associated_move: str | None = None
    associated_ability: str | None = None
    evolution_chain_id: int | None = None
