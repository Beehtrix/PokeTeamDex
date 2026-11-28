import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

/// One third-party source credited in Settings → About (#335).
class Credit {
  final String name;
  final String url;
  final String usage;

  /// Licence / ownership note shown under [usage], if any.
  final String? note;

  const Credit({
    required this.name,
    required this.url,
    required this.usage,
    this.note,
  });
}

/// Data and image sources the app uses. Keep in sync with the "Data Sources"
/// table in the root README.
const List<Credit> kCredits = [
  Credit(
    name: 'PokéAPI',
    url: 'https://pokeapi.co',
    usage: 'Pokédex data: species, stats, types, abilities, moves, '
        'evolutions and locations',
  ),
  Credit(
    name: 'PokéAPI Sprites',
    url: 'https://github.com/PokeAPI/sprites',
    usage: 'Sprites, official artwork, and fallback icons',
  ),
  Credit(
    name: 'PokéSprite',
    url: 'https://github.com/msikma/pokesprite',
    usage: 'Box icons for Generations 1–8, including shiny icons',
    note: 'Sprite images © Nintendo/Creatures Inc./GAME FREAK Inc.; shiny '
        'box icons are community-made. Code and data under the MIT License.',
  ),
  Credit(
    name: 'bamq/pokemon-sprites',
    url: 'https://github.com/bamq/pokemon-sprites',
    usage: 'Box icons for Generation 9',
    note: 'Icons from the National Pokédex Version Delta Icon Dex by '
        'mbcmechachu and its contributors.',
  ),
  Credit(
    name: 'National Pokédex Version Delta Icon Dex',
    url: 'https://www.deviantart.com/mbcmechachu/art/National-Pokedex-Icon-Dex-824897934',
    usage: 'Original artwork for the Generation 9 box icons',
  ),
  Credit(
    name: 'Pokémon Showdown',
    url: 'https://github.com/smogon/pokemon-showdown',
    usage: 'Learnsets, move/item/ability data and competitive formats',
  ),
  Credit(
    name: 'Smogon Sprites',
    url: 'https://github.com/smogon/sprites',
    usage: 'Animated and generation-specific sprites',
  ),
  Credit(
    name: 'pkmn/smogon',
    url: 'https://github.com/pkmn/smogon',
    usage: 'Smogon competitive sets and analyses',
  ),
];

/// PokéSprite's licence (`license.md` at the pinned commit). The bundled
/// `shared/pokesprite_icons.json` is derived from its `data/pokemon.json`,
/// so the notice ships with the app.
const String _kPokeSpriteMitLicense = '''
The MIT License (MIT)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.''';

/// Adds non-package licences to Flutter's licence page. Call once from
/// `main()` before `runApp`.
void registerThirdPartyLicenses() {
  LicenseRegistry.addLicense(() async* {
    yield const LicenseEntryWithLineBreaks(
      ['PokéSprite (msikma/pokesprite)'],
      _kPokeSpriteMitLicense,
    );
  });
}

/// Opens the credits list as a scrollable bottom sheet.
Future<void> showCreditsSheet(BuildContext context, {String? appVersion}) =>
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (_) => DraggableScrollableSheet(
        expand: false,
        initialChildSize: 0.7,
        maxChildSize: 0.95,
        builder: (context, controller) =>
            CreditsList(controller: controller, appVersion: appVersion),
      ),
    );

/// Credits for every data/image source, a trademark notice, and a link to
/// Flutter's licence page.
class CreditsList extends StatelessWidget {
  final ScrollController? controller;
  final String? appVersion;

  const CreditsList({super.key, this.controller, this.appVersion});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    return ListView(
      controller: controller,
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 24),
      children: [
        Text('Credits & data sources', style: theme.textTheme.titleLarge),
        const SizedBox(height: 8),
        for (final c in kCredits)
          ListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(c.name),
            subtitle: Text(c.note == null ? c.usage : '${c.usage}\n${c.note}'),
            isThreeLine: c.note != null,
            trailing: const Icon(Icons.open_in_new, size: 18),
            onTap: () => launchUrl(Uri.parse(c.url)),
          ),
        const SizedBox(height: 12),
        Text(
          'Pokémon and Pokémon character names are trademarks of Nintendo, '
          'Creatures Inc. and GAME FREAK Inc. PokeTeamDex is an unofficial '
          'fan project and is not affiliated with or endorsed by them.',
          style: theme.textTheme.bodySmall?.copyWith(color: muted),
        ),
        const SizedBox(height: 12),
        Align(
          alignment: Alignment.centerLeft,
          child: OutlinedButton.icon(
            onPressed: () => showLicensePage(
              context: context,
              applicationName: 'PokeTeamDex',
              applicationVersion: appVersion,
            ),
            icon: const Icon(Icons.description_outlined),
            label: const Text('Open-source licences'),
          ),
        ),
      ],
    );
  }
}
