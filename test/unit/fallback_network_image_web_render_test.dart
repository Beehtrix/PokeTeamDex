import 'package:cached_network_image/cached_network_image.dart';
import 'package:cached_network_image_platform_interface/cached_network_image_platform_interface.dart'
    show ImageRenderMethodForWeb;
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:poke_team_dex/shared/widgets/fallback_network_image.dart';

// On web, CachedNetworkImage's default HtmlImage loader decodes through an
// <img> element into a single frame, so an animated GIF (gen 2 Crystal, gen 5
// Black/White front sprites) shows one still frame. GIFs must be fetched and
// decoded as bytes (HttpGet) to keep their frames.
void main() {
  group('webRenderMethodFor', () {
    test('GIFs are fetched as bytes so they animate', () {
      for (final url in [
        'http://localhost:8010/files/pokeapi/97d1af6e69e0/sprites/pokemon/versions/generation-ii/crystal/animated/152.gif',
        'https://raw.githubusercontent.com/PokeAPI/sprites/97d1af6e69e0/sprites/pokemon/versions/generation-v/black-white/animated/shiny/6.GIF',
        'https://play.pokemonshowdown.com/sprites/ani/pikachu.gif?v=2',
      ]) {
        expect(webRenderMethodFor(url), ImageRenderMethodForWeb.HttpGet, reason: url);
      }
    });

    test('everything else keeps the <img> loader', () {
      for (final url in [
        'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/152.png',
        'https://example.com/gif/152.png',
        'https://example.com/152.gif.png',
      ]) {
        expect(webRenderMethodFor(url), ImageRenderMethodForWeb.HtmlImage, reason: url);
      }
    });
  });

  testWidgets('FallbackNetworkImage passes the render method per URL', (tester) async {
    const gif = 'https://example.com/a.gif';
    const png = 'https://example.com/b.png';
    await tester.pumpWidget(
      MaterialApp(
        home: Column(
          children: [
            FallbackNetworkImage(urls: const [gif], errorWidget: (_) => const SizedBox()),
            FallbackNetworkImage(urls: const [png], errorWidget: (_) => const SizedBox()),
          ],
        ),
      ),
    );
    // CachedNetworkImage keeps the setting on its provider.
    final providers = tester
        .widgetList<Image>(find.byType(Image))
        .map((i) => i.image)
        .whereType<CachedNetworkImageProvider>();
    expect(
      {for (final p in providers) p.url: p.imageRenderMethodForWeb},
      {gif: ImageRenderMethodForWeb.HttpGet, png: ImageRenderMethodForWeb.HtmlImage},
    );
  });
}
