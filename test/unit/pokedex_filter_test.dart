import 'package:flutter_test/flutter_test.dart';
import 'package:poke_team_dex/features/pokedex/models/pokedex_filter.dart';

/// PokéAPI regional dex names that currently exist for the games we map.
/// Kept in sync with `data/v2/csv/pokedexes.csv` / sprite admin `GAMES`.
const _kKnownPokedexNames = {
  'kanto',
  'original-johto',
  'hoenn',
  'original-sinnoh',
  'extended-sinnoh',
  'updated-johto',
  'original-unova',
  'updated-unova',
  'kalos-central',
  'kalos-coastal',
  'kalos-mountain',
  'updated-hoenn',
  'original-alola',
  'updated-alola',
  'galar',
  'hisui',
  'paldea',
};

void main() {
  group('kGameToPokedexNames', () {
    test('bdsp maps to original-sinnoh (PokéAPI has no updated-sinnoh)', () {
      expect(kGameToPokedexNames['bdsp'], ['original-sinnoh']);
    });

    test('sinnoh games use original-sinnoh / extended-sinnoh only', () {
      expect(kGameToPokedexNames['dp'], ['original-sinnoh']);
      expect(kGameToPokedexNames['platinum'], ['extended-sinnoh']);
      expect(kGameToPokedexNames['bdsp'], ['original-sinnoh']);
      for (final game in ['dp', 'platinum', 'bdsp']) {
        for (final name in kGameToPokedexNames[game]!) {
          expect(
            name,
            anyOf('original-sinnoh', 'extended-sinnoh'),
            reason: '$game must not reference nonexistent Sinnoh dex names',
          );
        }
      }
    });

    test('every mapped pokedex name is a known PokéAPI dex', () {
      for (final entry in kGameToPokedexNames.entries) {
        for (final name in entry.value) {
          expect(
            _kKnownPokedexNames,
            contains(name),
            reason: '${entry.key} → $name is not in the known PokéAPI dex set',
          );
        }
      }
    });
  });
}
