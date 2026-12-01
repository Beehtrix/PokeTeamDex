import 'dart:typed_data';
import 'dart:ui';

import 'package:flutter/painting.dart' show BoxFit, applyBoxFit;

import 'package:flutter_test/flutter_test.dart';
import 'package:poke_team_dex/services/pokemon_resolved/sprite_url_builder.dart';
import 'package:poke_team_dex/shared/widgets/fallback_network_image.dart';

/// [w]×[h] RGBA buffer with the given pixels set to [alpha].
Uint8List _rgba(int w, int h, List<(int, int)> pixels, {int alpha = 255}) {
  final b = Uint8List(w * h * 4);
  for (final (x, y) in pixels) {
    b[(y * w + x) * 4 + 3] = alpha;
  }
  return b;
}

void main() {
  group('opaqueBounds (team-row icon fill, #231)', () {
    test('crops to the opaque pixels of a padded icon', () {
      // A 68×56 box icon with the subject at (20,30)–(39,49).
      final rgba = _rgba(68, 56, [(20, 30), (39, 49), (25, 40)]);
      expect(opaqueBounds(rgba, 68, 56), const Rect.fromLTRB(20, 30, 40, 50));
    });

    test('includes pixels on the canvas edges', () {
      final rgba = _rgba(10, 8, [(0, 0), (9, 7)]);
      expect(opaqueBounds(rgba, 10, 8), const Rect.fromLTRB(0, 0, 10, 8));
    });

    test('ignores near-transparent anti-aliasing noise', () {
      final rgba = _rgba(10, 8, [(5, 5)], alpha: 8);
      expect(opaqueBounds(rgba, 10, 8), isNull);
    });

    test('returns null for a fully transparent image', () {
      expect(opaqueBounds(Uint8List(10 * 8 * 4), 10, 8), isNull);
    });
  });

  group('iconSourceOf (#333)', () {
    test('PokeSprite and bamq URLs are box icons', () {
      expect(
        iconSourceOf(
          'https://raw.githubusercontent.com/msikma/pokesprite/abc/pokemon-gen8/regular/pikachu.png',
        ),
        IconSource.boxIcon,
      );
      expect(
        iconSourceOf(
          'https://raw.githubusercontent.com/bamq/pokemon-sprites/abc/pokemon/regular/sprigatito.png',
        ),
        IconSource.boxIcon,
      );
    });

    test('Sword/Shield icons are drawn at box-icon pixel scale', () {
      expect(
        iconSourceOf(
          'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/versions/generation-viii/sword-shield/icons/10217.png',
        ),
        IconSource.swshIcon,
      );
    });

    test('self-hosted copies classify like their sources (#358)', () {
      const host = 'https://sprites.example.test/files';
      expect(
        iconSourceOf('$host/pokesprite/c5aaa610ff2a/pokemon-gen8/regular/pikachu.png'),
        IconSource.boxIcon,
      );
      expect(
        iconSourceOf('$host/bamq/c1958e7260a4/pokemon/regular/sprigatito.png'),
        IconSource.boxIcon,
      );
      expect(
        iconSourceOf(
          '$host/pokeapi/97d1af6e69e0/sprites/pokemon/versions/generation-viii/sword-shield/icons/445.png',
        ),
        IconSource.swshIcon,
      );
      expect(
        iconSourceOf('$host/pokeapi/97d1af6e69e0/sprites/pokemon/other/home/445.png'),
        IconSource.other,
      );
    });

    test('koenig menu icons, self-hosted or upstream (#358)', () {
      expect(
        iconSourceOf(
          'https://sprites.example.test/files/koenig/8ab6ff333757/apps/pokemon-sprite/sprites/Garchomp-Megaz.png',
        ),
        IconSource.koenigIcon,
      );
      expect(
        iconSourceOf(
          'https://raw.githubusercontent.com/koenigderluegner/pokemon-sprites/8ab6ff333757/apps/pokemon-sprite/sprites/Garchomp-Megaz.png',
        ),
        IconSource.koenigIcon,
      );
    });

    test('front sprites, Scarlet/Violet and gen VII icons are "other"', () {
      for (final path in [
        'sprites/pokemon/10278.png',
        'sprites/pokemon/versions/generation-ix/scarlet-violet/icons/10264.png',
        'sprites/pokemon/versions/generation-vii/icons/6.png',
      ]) {
        expect(
          iconSourceOf(
            'https://raw.githubusercontent.com/PokeAPI/sprites/master/$path',
          ),
          IconSource.other,
          reason: path,
        );
      }
    });
  });

  group('IconLayout.destinationSize (#333)', () {
    const slot = Size(60, 50);

    test('fill: cropped subject fills the box', () {
      // Sunflora's 19×21 subject → height-bound in a 60×50 slot.
      final d = const IconLayout.trim(
        1,
      ).destinationSize(const Size(19, 21), slot, BoxFit.contain);
      expect(d.height, closeTo(50, 0.01));
    });

    test('relative fallback: fitted to kFallbackIconFill of the box', () {
      // A Z-A Mega front sprite cropped to 60×70 → half-box height.
      final d = const IconLayout.trim(
        kFallbackIconFill,
      ).destinationSize(const Size(60, 70), slot, BoxFit.contain);
      expect(d.height, closeTo(25, 0.01));
    });

    test('koenig icon: its top 12 rows dropped, drawn exactly like a box icon (#358)', () {
      const layout = IconLayout.cropTop(kKoenigTopPadding);
      expect(layout.trims, isFalse);
      final src = layout.sourceRect(68, 68);
      expect(src, const Rect.fromLTRB(0, 12, 68, 68));
      expect(src.size, kBoxIconCanvas);
      // Same destination as a 68×56 box icon fitted to the slot.
      expect(
        layout.destinationSize(src.size, slot, BoxFit.contain),
        applyBoxFit(BoxFit.contain, kBoxIconCanvas, slot).destination,
      );
      // An image too small to crop is drawn whole.
      expect(layout.sourceRect(10, 8), const Rect.fromLTWH(0, 0, 10, 8));
      expect(layout, const IconLayout.cropTop(kKoenigTopPadding));
      expect(layout == const IconLayout.trim(1), isFalse);
    });

    test('Sword/Shield icon: same pixel scale as a 68×56 box icon', () {
      // Box icon scale in a 60×50 slot is min(60/68, 50/56) = 60/68.
      final d = const IconLayout.pixelScale(
        kBoxIconCanvas,
      ).destinationSize(const Size(68, 68), slot, BoxFit.contain);
      expect(d.width, closeTo(60, 0.01));
      expect(d.height, closeTo(60, 0.01)); // padding overflows; clipped
    });
  });
}
