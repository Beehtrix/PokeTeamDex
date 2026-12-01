import 'package:flutter_test/flutter_test.dart';
import 'package:poke_team_dex/services/pokemon_resolved/self_hosted_sprites.dart';

const _host = 'https://sprites.poketeamdex.duckdns.org/files';

void main() {
  tearDown(() {
    SpriteHostHealth.reset();
    SpriteHostHealth.now = DateTime.now;
  });

  group('upstreamSpriteUrl (#358)', () {
    test('git sources: the same file on GitHub at the same commit', () {
      expect(
        upstreamSpriteUrl('$_host/pokeapi/97d1af6e69e0/sprites/pokemon/other/home/445.png'),
        'https://raw.githubusercontent.com/PokeAPI/sprites/97d1af6e69e0/sprites/pokemon/other/home/445.png',
      );
      expect(
        upstreamSpriteUrl('$_host/pokesprite/c5aaa610ff2a/pokemon-gen8/shiny/female/indeedee.png'),
        'https://raw.githubusercontent.com/msikma/pokesprite/c5aaa610ff2a/pokemon-gen8/shiny/female/indeedee.png',
      );
      expect(
        upstreamSpriteUrl('$_host/bamq/c1958e7260a4/pokemon/regular/sprigatito.png'),
        'https://raw.githubusercontent.com/bamq/pokemon-sprites/c1958e7260a4/pokemon/regular/sprigatito.png',
      );
      expect(
        upstreamSpriteUrl('$_host/koenig/8ab6ff333757/apps/pokemon-sprite/sprites/Garchomp-Megaz-★.png'),
        'https://raw.githubusercontent.com/koenigderluegner/pokemon-sprites/8ab6ff333757/apps/pokemon-sprite/sprites/Garchomp-Megaz-★.png',
      );
    });

    test('Showdown: the file on Showdown (its revision is an import date)', () {
      expect(
        upstreamSpriteUrl('$_host/showdown/2026-11-30/home-shiny/garchomp-megaz.png'),
        'https://play.pokemonshowdown.com/sprites/home-shiny/garchomp-megaz.png',
      );
    });

    test('relative URLs (no PUBLIC_BASE_URL) map too', () {
      expect(
        upstreamSpriteUrl('/files/pokeapi/97d1af6e69e0/sprites/pokemon/25.png'),
        'https://raw.githubusercontent.com/PokeAPI/sprites/97d1af6e69e0/sprites/pokemon/25.png',
      );
    });

    test('anything else has no upstream copy', () {
      for (final url in [
        'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/25.png',
        'https://play.pokemonshowdown.com/sprites/home/pikachu.png',
        '$_host/pokeapi-data/de6760be38b6/data/v2/csv/pokemon.csv',
        '$_host/unknown/r1/x.png',
      ]) {
        expect(upstreamSpriteUrl(url), isNull, reason: url);
      }
    });
  });

  group('withUpstreamFallbacks', () {
    const self = '$_host/pokeapi/97d1af6e69e0/sprites/pokemon/other/home/25.png';
    const up = 'https://raw.githubusercontent.com/PokeAPI/sprites/97d1af6e69e0/sprites/pokemon/other/home/25.png';
    const other = 'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/25.png';

    test('each self-hosted URL is followed by its upstream copy', () {
      expect(withUpstreamFallbacks([self, null, '', other]), [self, up, other]);
    });

    test('while the sprite host is down, upstream goes first, for a minute', () {
      var t = DateTime(2026, 12, 1, 12);
      SpriteHostHealth.now = () => t;
      SpriteHostHealth.reportFailure(self);
      expect(withUpstreamFallbacks([self]), [up, self]);
      // Another file on the same host is affected too.
      const icon = '$_host/pokesprite/c5aaa610ff2a/pokemon-gen8/regular/pikachu.png';
      expect(withUpstreamFallbacks([icon]).first, startsWith('https://raw.githubusercontent.com/msikma/'));

      t = t.add(SpriteHostHealth.cooldown);
      expect(withUpstreamFallbacks([self]), [self, up]);
    });

    test('failures of upstream URLs are not tracked', () {
      SpriteHostHealth.reportFailure(other);
      expect(SpriteHostHealth.isDown(other), isFalse);
    });
  });
}
