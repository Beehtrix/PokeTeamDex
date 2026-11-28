import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:poke_team_dex/features/settings/presentation/credits_sheet.dart';

void main() {
  testWidgets('credits list names every icon source (#335)', (tester) async {
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: CreditsList())));

    for (final name in ['PokéAPI', 'PokéSprite', 'bamq/pokemon-sprites']) {
      expect(find.text(name), findsOneWidget, reason: name);
    }
    await tester.scrollUntilVisible(find.text('Open-source licences'), 200);
    expect(find.textContaining('not affiliated'), findsOneWidget);
    expect(find.text('Open-source licences'), findsOneWidget);
  });

  test('every credit has an https URL', () {
    for (final c in kCredits) {
      expect(Uri.parse(c.url).scheme, 'https', reason: c.name);
    }
  });

  test('registerThirdPartyLicenses adds the PokéSprite MIT licence', () async {
    registerThirdPartyLicenses();
    final entries = await LicenseRegistry.licenses.toList();
    final pokesprite = entries.where(
        (e) => e.packages.contains('PokéSprite (msikma/pokesprite)'));
    expect(pokesprite, isNotEmpty);
    expect(
      pokesprite.first.paragraphs.map((p) => p.text).join('\n'),
      contains('The MIT License (MIT)'),
    );
  });
}
