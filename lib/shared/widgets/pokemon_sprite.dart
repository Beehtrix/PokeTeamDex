import 'package:flutter/material.dart';
import 'package:poke_team_dex/shared/widgets/fallback_network_image.dart';

/// Displays a Pokémon sprite or official artwork.
/// Supports a [shiny] toggle that swaps to the shiny URL when true.
/// Falls back to a Poké Ball placeholder on load and an error icon on failure.
class PokemonSprite extends StatelessWidget {
  final String? defaultUrl;
  final String? shinyUrl;
  /// First fallback shown when [defaultUrl] fails (e.g. gen default when gen
  /// female sprite 404s).
  final String? fallbackUrl;
  /// Second fallback shown when both [defaultUrl] and [fallbackUrl] fail
  /// (e.g. HOME sprite as the final safety net).
  final String? fallbackUrl2;
  final bool shiny;
  final double size;
  final BoxFit fit;

  const PokemonSprite({
    super.key,
    required this.defaultUrl,
    this.shinyUrl,
    this.fallbackUrl,
    this.fallbackUrl2,
    this.shiny = false,
    this.size = 96,
    this.fit = BoxFit.contain,
  });

  String? get _resolvedUrl => (shiny && shinyUrl != null) ? shinyUrl : defaultUrl;

  @override
  Widget build(BuildContext context) {
    final url = _resolvedUrl;
    if (url == null || url.isEmpty) {
      return _placeholder(size);
    }
    // Constrain the in-memory decoded cache to the display size (scaled for
    // device pixel ratio) instead of decoding at the source's native
    // resolution — HOME artwork is ~215-475px while most tiles render this
    // at 40-80px, so uncapped decoding wastes memory and CPU across the
    // hundreds of sprites in scrolling lists/grids.
    final cacheSize = (size * MediaQuery.devicePixelRatioOf(context)).round();
    // Each URL in turn, and each self-hosted URL's upstream copy after it
    // (#358), until one loads.
    return FallbackNetworkImage(
      urls: [url, ?fallbackUrl, ?fallbackUrl2],
      width: size,
      height: size,
      fit: fit,
      memCacheWidth: cacheSize,
      memCacheHeight: cacheSize,
      placeholder: (_) => _placeholder(size),
      errorWidget: (_) => _broken(size),
    );
  }

  static Widget _broken(double size) => SizedBox(
        width: size,
        height: size,
        child: const Icon(Icons.broken_image_outlined),
      );

  static Widget _placeholder(double size) => SizedBox(
        width: size,
        height: size,
        child: const Icon(Icons.catching_pokemon, color: Color(0xFFBDBDBD)),
      );
}

// Helper — build a PokéAPI HOME artwork URL from a numeric Pokémon id.
// HOME sprites have higher quality than official artwork for most Pokémon.
String pokemonHomeUrl(int id) =>
    'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/home/$id.png';

String pokemonHomeShinyUrl(int id) =>
    'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/home/shiny/$id.png';

String pokemonHomeFemaleUrl(int id) =>
    'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/home/female/$id.png';

String pokemonHomeShinyFemaleUrl(int id) =>
    'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/home/shiny/female/$id.png';

// Helper — build a PokéAPI HOME artwork URL for a cosmetic `pokemon-form`
// (Burmy's cloaks, Shellos' seas, Cherrim's Sunshine Form, …). These forms
// share their base species' `/pokemon` resource and so have no extended
// Pokédex id of their own — unlike variety-based forms (Rotom, Aegislash),
// their HOME artwork is filed under "{baseSpeciesId}-{nameSuffix}.png",
// mirroring the raw front-sprite naming (e.g. Burmy Sandy Cloak's HOME
// artwork is "412-sandy.png", base id 412 + suffix "sandy").
String cosmeticFormHomeUrl(int baseSpeciesId, String nameSuffix) =>
    'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/home/$baseSpeciesId-$nameSuffix.png';

String cosmeticFormHomeShinyUrl(int baseSpeciesId, String nameSuffix) =>
    'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/home/shiny/$baseSpeciesId-$nameSuffix.png';
