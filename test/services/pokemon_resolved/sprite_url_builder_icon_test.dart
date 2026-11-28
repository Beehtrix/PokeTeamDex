import 'package:flutter_test/flutter_test.dart';
import 'package:poke_team_dex/services/pokemon_resolved/sprite_url_builder.dart';
import 'package:poke_team_dex/services/pokemon_resolved/models.dart' show SpriteUrlsFull;

// Icon URL selection after PokeAPI/sprites removed generation-viii/icons (#327).
const _v =
    'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/versions';
const _swsh = '$_v/generation-viii/sword-shield/icons';
const _gen7 = '$_v/generation-vii/icons';
const _sv = '$_v/generation-ix/scarlet-violet/icons';

void main() {
  group('iconUrlCandidates', () {
    test('rewrites a deleted generation-viii/icons URL into the full chain', () {
      expect(iconUrlCandidates('$_v/generation-viii/icons/10033.png'), [
        '$_swsh/10033.png',
        '$_gen7/10033.png',
        '$_sv/10033.png',
      ]);
    });

    test('keeps the female/ prefix', () {
      expect(iconUrlCandidates('$_v/generation-viii/icons/female/876.png'), [
        '$_swsh/female/876.png',
        '$_gen7/female/876.png',
        '$_sv/female/876.png',
      ]);
    });

    test('tries the given live folder first, then the rest in order', () {
      expect(iconUrlCandidates('$_sv/1025.png'), [
        '$_sv/1025.png',
        '$_swsh/1025.png',
        '$_gen7/1025.png',
      ]);
    });

    test('passes non-icon URLs through unchanged', () {
      const front =
          'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/25.png';
      expect(iconUrlCandidates(front), [front]);
      expect(iconUrlCandidates('$_v/generation-v/icons/25.png'),
          ['$_v/generation-v/icons/25.png']);
    });

    test('drops null and empty input', () {
      expect(iconUrlCandidates(null), isEmpty);
      expect(iconUrlCandidates(''), isEmpty);
    });
  });

  group('genderedIconUrlCandidates', () {
    test('tries female then male within each folder (Ambipom case)', () {
      // Backend gives Ambipom: icon = gen VII (no Sword/Shield icon at all),
      // iconFemale = Scarlet/Violet (the only female icon). The pixel gen VII
      // male icon must come before the HD Scarlet/Violet female one.
      final urls = genderedIconUrlCandidates(
        female: '$_sv/female/424.png',
        male: '$_gen7/424.png',
      );
      expect(urls, [
        '$_swsh/female/424.png',
        '$_swsh/424.png',
        '$_gen7/female/424.png',
        '$_gen7/424.png',
        '$_sv/female/424.png',
        '$_sv/424.png',
      ]);
    });

    test('without a female icon it is just the male chain', () {
      expect(genderedIconUrlCandidates(male: '$_gen7/424.png'),
          iconUrlCandidates('$_gen7/424.png').toSet().toList()
            ..sort((a, b) => _order(a).compareTo(_order(b))));
    });

    test('non-icon URLs are kept after the icon chain', () {
      const front =
          'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/424.png';
      expect(genderedIconUrlCandidates(male: front), [front]);
    });
  });

  group('buildIconUrl', () {
    test('gen 8+ and no-gen use Sword/Shield icons', () {
      expect(buildIconUrl(25, null), '$_swsh/25.png');
      expect(buildIconUrl(25, 9), '$_swsh/25.png');
      expect(buildIconUrl(876, 8, female: true), '$_swsh/female/876.png');
    });

    test('gen 7 still uses generation-vii/icons', () {
      expect(buildIconUrl(25, 7), '$_gen7/25.png');
    });
  });

  group('apiIconUrl', () {
    Map<String, dynamic> sprites({String? swsh, String? gen7, String? sv}) => {
          'versions': {
            'generation-vii': {
              'icons': {'front_default': gen7},
            },
            'generation-viii': {
              'sword-shield': {
                'icons': {'front_default': swsh},
              },
            },
            'generation-ix': {
              'scarlet-violet': {
                'icons': {'front_default': sv},
              },
            },
          },
        };

    test('prefers Sword/Shield, then gen VII, then Scarlet/Violet', () {
      expect(apiIconUrl(sprites(swsh: 'a', gen7: 'b', sv: 'c')), 'a');
      expect(apiIconUrl(sprites(gen7: 'b', sv: 'c')), 'b'); // Megas
      expect(apiIconUrl(sprites(sv: 'c')), 'c'); // Gen 9
    });

    test('returns null when the response has no icons', () {
      expect(apiIconUrl(sprites()), isNull);
      expect(apiIconUrl(const {}), isNull);
    });

    test('ignores the removed generation-viii.icons key', () {
      expect(
        apiIconUrl({
          'versions': {
            'generation-viii': {
              'icons': {'front_default': '$_v/generation-viii/icons/25.png'},
            },
          },
        }),
        isNull,
      );
    });
  });

  // PokeSprite / bamq box icons take priority over the PokéAPI chain (#231, #332).
  group('box icons', () {
    const ps = 'https://raw.githubusercontent.com/msikma/pokesprite/abc/pokemon-gen8';
    const bq = 'https://raw.githubusercontent.com/bamq/pokemon-sprites/def/pokemon';
    final boxIcons = BoxIconMap.fromJson({
      'sources': {
        'ps': {'base': ps},
        'bq': {'base': bq},
      },
      'icons': {
        'pikachu': {'src': 'ps', 'slug': 'pikachu', 'female': true, 'shiny': true},
        'charizard-mega-x': {'src': 'ps', 'slug': 'charizard-mega-x', 'female': false, 'shiny': true},
        'toxtricity-amped-gmax': {'src': 'ps', 'slug': 'toxtricity-gmax', 'female': false, 'shiny': true},
        'calyrex-ice': {'src': 'ps', 'slug': 'calyrex-ice-rider', 'female': false, 'shiny': true},
        'shellos-east': {'src': 'ps', 'slug': 'shellos-east', 'female': false, 'shiny': true},
        'indeedee-female': {'src': 'ps', 'slug': 'female/indeedee', 'female': false, 'shiny': true},
        'sprigatito': {'src': 'bq', 'slug': 'sprigatito', 'female': false, 'shiny': true},
      },
    });

    Map<String, dynamic> sprites({String? swsh, String? gen7, String? sv, String? swshFemale}) => {
          'versions': {
            'generation-vii': {'icons': {'front_default': gen7}},
            'generation-viii': {
              'sword-shield': {
                'icons': {'front_default': swsh, 'front_female': swshFemale},
              },
            },
            'generation-ix': {
              'scarlet-violet': {'icons': {'front_default': sv}},
            },
          },
        };

    test('BoxIconMap builds pinned regular paths, null when uncovered', () {
      expect(boxIcons.urlFor('pikachu'), '$ps/regular/pikachu.png');
      expect(boxIcons.urlFor('sprigatito'), '$bq/regular/sprigatito.png');
      expect(boxIcons.urlFor('indeedee-female'), '$ps/regular/female/indeedee.png');
      expect(boxIcons.urlFor('garchomp-mega-z'), isNull);
      expect(boxIcons.urlFor(''), isNull);
      expect(boxIcons.urlFor(null), isNull);
      expect(BoxIconMap.empty.urlFor('pikachu'), isNull);
    });

    test('base Pokémon prefers the box icon over the PokéAPI icon', () {
      final urls = buildVarietySpriteUrls(
        sprites: sprites(swsh: '$_swsh/25.png'),
        psName: 'pikachu',
        varietyId: 25,
        gen: null,
        varietyName: 'pikachu',
        boxIcons: boxIcons,
      );
      expect(urls.icon, '$ps/regular/pikachu.png');
    });

    test('Mega, G-Max, variety (Calyrex-Ice) and Gen 9 use box icons', () {
      String? icon(String name, int id, Map<String, dynamic> s) => buildVarietySpriteUrls(
            sprites: s,
            psName: name,
            varietyId: id,
            gen: null,
            varietyName: name,
            boxIcons: boxIcons,
          ).icon;
      expect(icon('charizard-mega-x', 10034, sprites(gen7: 'g7')),
          '$ps/regular/charizard-mega-x.png');
      expect(icon('toxtricity-amped-gmax', 10219, sprites(swsh: 's')),
          '$ps/regular/toxtricity-gmax.png');
      expect(icon('calyrex-ice', 10193, sprites(swsh: 's')),
          '$ps/regular/calyrex-ice-rider.png');
      expect(icon('sprigatito', 906, sprites(sv: 'sv')), '$bq/regular/sprigatito.png');
    });

    test('uncovered variety (Z-A Mega) falls back to the PokéAPI chain', () {
      final withApi = buildVarietySpriteUrls(
        sprites: sprites(sv: 'sv-url'),
        psName: 'garchomp-megaz',
        varietyId: 10300,
        gen: null,
        varietyName: 'garchomp-mega-z',
        boxIcons: boxIcons,
      );
      final withoutApi = buildVarietySpriteUrls(
        sprites: const {},
        psName: 'garchomp-megaz',
        varietyId: 10300,
        gen: null,
        varietyName: 'garchomp-mega-z',
        boxIcons: boxIcons,
      );
      expect(withApi.icon, 'sv-url');
      expect(withoutApi.icon, buildIconUrl(10300, null));
    });

    test('form-entry cosmetic (Shellos-East) uses its box icon', () {
      final urls = buildFormSpriteUrls(
        formName: 'shellos-east',
        baseId: 422,
        speciesName: 'shellos',
        psName: 'shellos-east',
        gen: 9,
        boxIcons: boxIcons,
      );
      expect(urls.icon, '$ps/regular/shellos-east.png');
    });

    test('uncovered form entry keeps the PokéAPI path', () {
      final urls = buildFormSpriteUrls(
        formName: 'unown-b',
        baseId: 201,
        speciesName: 'unown',
        psName: 'unown-b',
        gen: 9,
        boxIcons: boxIcons,
      );
      expect(urls.icon, buildIconUrl('201-b', 9));
    });

    // ── Shiny + female box icons (#334) ──────────────────────────────────

    test('BoxIconMap builds shiny and female variants, null when missing', () {
      expect(boxIcons.urlFor('pikachu', shiny: true), '$ps/shiny/pikachu.png');
      expect(boxIcons.urlFor('pikachu', female: true), '$ps/regular/female/pikachu.png');
      expect(boxIcons.urlFor('pikachu', shiny: true, female: true),
          '$ps/shiny/female/pikachu.png');
      expect(boxIcons.urlFor('indeedee-female', shiny: true),
          '$ps/shiny/female/indeedee.png');
      expect(boxIcons.urlFor('charizard-mega-x', female: true), isNull);
      expect(boxIcons.contains('pikachu'), isTrue);
      expect(boxIcons.contains('garchomp-mega-z'), isFalse);
    });

    test('variety shiny/female icons come from the box-icon map', () {
      final urls = buildVarietySpriteUrls(
        sprites: sprites(swsh: 's', swshFemale: 'api-female'),
        psName: 'pikachu',
        varietyId: 25,
        gen: null,
        varietyName: 'pikachu',
        boxIcons: boxIcons,
      );
      expect(urls.iconShiny, '$ps/shiny/pikachu.png');
      expect(urls.iconFemale, '$ps/regular/female/pikachu.png');
      expect(urls.iconFemaleShiny, '$ps/shiny/female/pikachu.png');
    });

    test('covered name without a female box icon ignores PokéAPI female', () {
      final urls = buildVarietySpriteUrls(
        sprites: sprites(swsh: 's', swshFemale: 'api-female'),
        psName: 'charizard-megax',
        varietyId: 10034,
        gen: null,
        varietyName: 'charizard-mega-x',
        boxIcons: boxIcons,
      );
      expect(urls.iconFemale, isNull);
      expect(urls.iconFemaleShiny, isNull);
      expect(urls.iconShiny, '$ps/shiny/charizard-mega-x.png');
    });

    test('uncovered name keeps PokéAPI female and the shiny front sprite', () {
      final urls = buildVarietySpriteUrls(
        sprites: {
          ...sprites(sv: 'sv-url', swshFemale: 'api-female'),
          'front_shiny': 'front-shiny',
        },
        psName: 'garchomp-megaz',
        varietyId: 10300,
        gen: null,
        varietyName: 'garchomp-mega-z',
        boxIcons: boxIcons,
      );
      expect(urls.iconFemale, 'api-female');
      expect(urls.iconShiny, 'front-shiny');
      expect(urls.iconFemaleShiny, isNull);
    });

    test('form-entry cosmetic shiny uses its box icon; uncovered keeps front', () {
      SpriteUrlsFull form(String name, String species, int id) => buildFormSpriteUrls(
            formName: name,
            baseId: id,
            speciesName: species,
            psName: name,
            gen: 9,
            boxIcons: boxIcons,
          );
      expect(form('shellos-east', 'shellos', 422).iconShiny, '$ps/shiny/shellos-east.png');
      final unown = form('unown-b', 'unown', 201);
      expect(unown.iconShiny, unown.gameFrontShiny);
    });

    test('box-icon URLs pass through the fallback helpers unchanged', () {
      const url = '$ps/regular/pikachu.png';
      expect(iconUrlCandidates(url), [url]);
      expect(genderedIconUrlCandidates(male: url), [url]);
      // Gender-diff female box icon is tried before the male one.
      const female = '$ps/regular/female/indeedee.png';
      const male = '$ps/regular/indeedee.png';
      expect(genderedIconUrlCandidates(female: female, male: male), [female, male]);
    });
  });
}

int _order(String url) =>
    kIconFolders.indexWhere((f) => url.contains('/versions/$f/'));
