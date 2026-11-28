import 'dart:typed_data';
import 'dart:ui';

import 'package:flutter_test/flutter_test.dart';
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
}
