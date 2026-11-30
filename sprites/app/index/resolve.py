"""Turn a source's own name for a Pokémon into PokéAPI keys (#356).

Every source names files differently: Showdown ``mrmime-galar`` and
``indeedee-f``, koenig ``garchomp-megaz`` and ``meowstic-f-mega``, PokeSprite
``shellos-east``. They all reduce to "species + form words", so one resolver
handles them:

1. A per-source alias table (``aliases``) rewrites known oddities first.
2. An exact PokéAPI key, or a unique key with the same letters and digits
   (``mrmime`` = ``mr-mime``, ``garchompmegaz`` = ``garchomp-mega-z``).
3. Split off the species (longest run of leading words that spells a species
   name), then match the rest against that species' Pokémon and form names,
   also after the default Pokémon's name (``meowstic`` + ``mega`` →
   ``meowstic-male-mega``).
   A source name that is the start of exactly one of the species' names
   completes to it (``pikachu-alola`` → ``pikachu-alola-cap``,
   ``squawkabilly-blue`` → ``squawkabilly-blue-plumage``).
4. A female marker (``f``/``female``) becomes the separate female Pokémon or
   form when PokéAPI has one (``indeedee-female``), otherwise a ``female``
   flag on the plain key (Garchomp's female sprite is still ``garchomp``).
   A male marker (``m``/``male``) is the male form, or the plain key.

Nothing is guessed: no match returns ``None`` and the caller records the file
as unmatched with ``best_guess`` for the report.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.index.names import Names, Species, norm

FEMALE_WORDS = ("f", "female")
MALE_WORDS = ("m", "male")

# Alcremie: 9 creams × 7 sweets, which PokéAPI names
# alcremie-<cream>-<sweet>-sweet. Sources drop "-sweet", glue the words
# (caramelswirl), add "cream" (koenig: Caramelswirlcream-Berrysweet) or name
# only the cream (= the Strawberry Sweet, Showdown: alcremie-lemon).
_ALCREMIE_CREAMS = ("vanilla-cream", "ruby-cream", "matcha-cream", "mint-cream", "lemon-cream",
                    "salted-cream", "ruby-swirl", "caramel-swirl", "rainbow-swirl")
_ALCREMIE_SWEETS = ("strawberry", "berry", "love", "star", "clover", "flower", "ribbon")


def _alcremie_aliases(names: Names) -> dict[str, str]:
    out: dict[str, str] = {}
    shorts: dict[str, list[str]] = {}
    for cream in _ALCREMIE_CREAMS:
        c = norm(cream)
        spellings = {c, c if c.endswith("cream") else c + "cream"}
        short = c.removesuffix("cream").removesuffix("swirl")
        for sweet in _ALCREMIE_SWEETS:
            key = f"alcremie-{cream}-{sweet}-sweet"
            if not names.is_key(key):
                continue
            for sp in spellings:
                for tail in (sweet, sweet + "sweet"):
                    out["alcremie" + sp + tail] = key
                if sweet == "strawberry":
                    out["alcremie" + sp] = key
            if sweet == "strawberry":
                shorts.setdefault("alcremie" + short, []).append(key)
    # "ruby" alone could be Ruby Cream or Ruby Swirl: only unambiguous ones.
    out.update({s: keys[0] for s, keys in shorts.items() if len(keys) == 1 and s not in out})
    return out


@dataclass(frozen=True)
class Resolved:
    keys: tuple[str, ...]
    female: bool = False


class Resolver:
    def __init__(self, names: Names):
        self.names = names
        self._species_by_norm: dict[str, Species] = {norm(s.name): s for s in names.species.values()}
        self._species_keys: dict[int, list[str]] = {}
        for key in sorted(names.keys()):
            sp = names.species_of(key)
            if sp:
                self._species_keys.setdefault(sp.id, []).append(key)
        self._norm_aliases = _alcremie_aliases(names)

    def resolve(self, name: str, aliases: dict[str, str] | None = None) -> Resolved | None:
        name = name.lower()
        if aliases and name in aliases:
            name = aliases[name]
        aliased = self._norm_aliases.get(norm(name))
        if aliased:
            return Resolved(self.names.keys_for(aliased))
        # Whole names first, so a one-letter form isn't read as a gender
        # mark below: unown-f is form F, nidoran-f a species.
        found = self._whole(name)
        if found:
            return Resolved(found)
        words = name.split("-")
        for split in range(len(words), 0, -1):
            sp = self._species_by_norm.get(norm("-".join(words[:split])))
            if sp is not None:
                return self._in_species(sp, words[split:])
        return None

    def best_guess(self, name: str) -> str | None:
        """The species default key whose name starts ``name``, for the
        unmatched report. Never used as a match."""
        words = name.lower().split("-")
        for split in range(len(words), 0, -1):
            sp = self._species_by_norm.get(norm("-".join(words[:split])))
            if sp is not None:
                keys = self.names.species_default_keys(sp.id)
                return keys[0] if keys else sp.name
        return None

    # ── internals ───────────────────────────────────────────────────────────

    def _whole(self, name: str) -> tuple[str, ...]:
        if self.names.is_key(name):
            return self.names.keys_for(name)
        hits = self.names.by_norm.get(norm(name), set())
        if len(hits) == 1:
            return self.names.keys_for(next(iter(hits)))
        return ()

    def _in_species(self, sp: Species, rest: list[str]) -> Resolved | None:
        if not rest:
            keys = self.names.species_default_keys(sp.id)
            return Resolved(keys) if keys else None

        female_at = [i for i, w in enumerate(rest) if w in FEMALE_WORDS]
        if female_at:
            i = female_at[-1]
            # The female Pokémon/form itself: indeedee-f, meowstic-f-mega.
            as_female = rest[:i] + ["female"] + rest[i + 1:]
            keys = self._form(sp, as_female)
            if keys:
                return Resolved(keys)
            # Otherwise a gender difference of the plain form: garchomp-f,
            # garchomp-mega-f.
            others = rest[:i] + rest[i + 1:]
            keys = self._form(sp, others) if others else self.names.species_default_keys(sp.id)
            return Resolved(keys, female=True) if keys else None

        if rest[-1] in MALE_WORDS:
            keys = self._form(sp, rest[:-1] + ["male"])
            if not keys:
                keys = self._form(sp, rest[:-1]) if len(rest) > 1 else self.names.species_default_keys(sp.id)
            return Resolved(keys) if keys else None

        keys = self._form(sp, rest)
        return Resolved(keys) if keys else None

    def _form(self, sp: Species, rest: list[str]) -> tuple[str, ...]:
        suffix = "-".join(rest)
        key = self.names.form_of_species(sp.id, suffix)
        if key:
            return self.names.keys_for(key)
        bases = [sp.name]
        default = self.names.default_pokemon.get(sp.id)
        if default and default.name != sp.name:
            bases.append(default.name)
        wanted = {norm(f"{base}-{suffix}") for base in bases}
        species_keys = self._species_keys.get(sp.id, [])
        found = self._one([k for k in species_keys if norm(k) in wanted])
        if found:
            return found
        # Unique completion: pikachu-alola → pikachu-alola-cap.
        return self._one([k for k in species_keys if any(norm(k).startswith(w) for w in wanted)])

    def _one(self, hits: list[str]) -> tuple[str, ...]:
        if len(hits) == 1:
            return self.names.keys_for(hits[0])
        if len(hits) > 1:
            # A Pokémon and its default form can share a name (or a form only
            # extends it: koraidon-sprinting-build is a Pokémon and a form);
            # prefer the one Pokémon.
            pokemon = [k for k in hits if k in self.names.pokemon_by_name]
            if len(pokemon) == 1:
                return self.names.keys_for(pokemon[0])
        return ()
