# test/

Automated test suite. Three layers: unit, widget, and integration.

---

## Structure

```
test/
├── unit/                           # Pure Dart — no Flutter framework dependency
├── widget/                         # Flutter widget tests — in-memory Drift DB
├── integration/                    # Multi-layer tests against real Drift DB
├── services/pokemon_resolved/      # Backend-resolved Pokémon data layer tests
├── features/                       # Per-feature provider / widget tests
└── helpers/                        # Shared test utilities
```

---

## Running Tests

```bash
# All tests
flutter test

# By layer
flutter test test/unit/
flutter test test/widget/
flutter test test/integration/

# Single file
flutter test test/unit/stat_calculator_test.dart

# With coverage
flutter test --coverage
genhtml coverage/lcov.info -o coverage/html
```

---

## Unit Tests (`test/unit/`)

Pure logic tests — no Flutter, no Drift, no network.

| File | Tests | What it covers |
|------|-------|---------------|
| `stat_calculator_test.dart` | ~20 | Gen III+ stat formula for HP and non-HP stats; edge cases (min/max EVs, neutral/boosting/lowering natures) |
| `showdown_export_test.dart` | ~20 | `buildShowdownExport()` — Showdown text format, EV zero-omission, shiny flag, nickname handling, Happiness/Gigantamax/Tera Type lines |
| `ps_import_parser_test.dart` | ~15 | `parsePsTeam()` — nature line parsing (real PS syntax + legacy prefix), Gigantamax/Tera Type/Happiness parsing, period-stripping in species names |
| `sync_service_test.dart` | ~25 | Push drain (happy path, retry, discard after 5), pull merge (create/update/delete), conflict resolution (local newer / remote newer / remote deleted) |
| `format_models_test.dart` | ~20 | `GameFormat.fromJson()`, `GenerationMechanics.forGen()`, `PsMoveEntry`/`PsItemEntry`/`PsAbilityEntry` parsing |
| `form_filter_test.dart` | ~55 | `filterFormChips()` — regional variants, Mega, Gigantamax, alternate forms; `varietyNamesForFormChips()` — default-variety stand-in only when the source list doesn't already carry one |
| `dynamax_test.dart` | — | `resolveMaxMove()` — Max Move resolution |
| `z_moves_test.dart` | — | `resolveZMove()`, `gmaxMoveForSpecies()`, exclusive Z-move lookup |
| `pokemon_data_resolver_test.dart` | — | `PokemonDataResolver.resolveFormSprite()` — versioned/HOME sprite URL resolution per generation and form |
| `pokemon_data_registry_test.dart` | — | `PokemonDataRegistry.initialize()` — parses `shared/pokemon_registry.json` into the override maps and loads the `boxIcons` map (incl. the shiny female Indeedee icon, #334) |
| `sprite_resolver_test.dart` | — | Thin-wrapper passthrough to `PokemonDataResolver` |
| `resolved_pokemon_provider_test.dart` | — | `resolvedPokemonProvider` — Hive cache → backend → PokéAPI fallback ordering |
| `linkable_slots_provider_test.dart` | 4 | `linkableSlotsProvider` — regional-form (Alolan/Galarian/etc.) cross-species matching by suffix, single-form branch fallback, plain same-species linking |
| `icon_scale_test.dart` | 13 | Icon scale normalisation (#231, #333): `opaqueBounds()` alpha bounding box used to crop icon padding; `iconSourceOf()` classification (box icon / Sword/Shield / koenig / other, upstream and self-hosted #358); `IconLayout.destinationSize()` for fill, relative-fallback and Sword/Shield pixel-scale layouts; `IconLayout.cropTop` turning a koenig icon into a box icon |
| `fallback_network_image_web_render_test.dart` | 3 | Web loader per URL (#358 follow-up): `webRenderMethodFor()` picks `HttpGet` for `.gif` URLs (so animated front sprites keep their frames) and the `<img>` loader for everything else; `FallbackNetworkImage` passes it to each `CachedNetworkImage` |

---

## Widget Tests (`test/widget/`)

Flutter widget tests pumped via `pumpTestApp()`. Each test:
1. Opens a fresh in-memory Drift DB
2. Seeds required data
3. Pumps the screen under test inside a full ProviderScope + GoRouter
4. Asserts on the rendered widget tree

| File | Tests | What it covers |
|------|-------|---------------|
| `teams_screen_test.dart` | 7 | Empty state, FAB, folder name, team name, multiple teams, team under folder, offline indicator |
| `team_detail_screen_test.dart` | 4 | Team name in AppBar, empty team, format label, AppBar action icons |
| `pokemon_detail_screen_test.dart` | 4 | Renders without crash, Pokémon name, tab bar, stats section |
| `slot_config_ev_iv_test.dart` | 5 | Renders without crash, Save button, EV overflow snackbar, EV total display, IV defaults |

**Key helper**: `pumpTestApp(tester, screen, db: db, extraOverrides: [...])` in `helpers/test_app.dart` — wraps the screen in a minimal `ProviderScope` + `GoRouter` + `MaterialApp.router`.

**Timer cleanup pattern** — each test ends with:
```dart
await tester.pumpWidget(const SizedBox());
await tester.pump(const Duration(milliseconds: 1));
```
This disposes the Drift stream subscriptions during the test body (before `_verifyInvariants()` checks for pending timers).

---

## Integration Tests (`test/integration/`)

Tests that exercise multiple layers together against a real in-memory SQLite database.

| File | Tests | What it covers |
|------|-------|---------------|
| `crud_flow_test.dart` | ~15 | Create folder → team → slot; rename; soft-delete; cascade delete |
| `sync_conflict_test.dart` | ~12 | Last-write-wins (local newer wins, remote newer wins), remote delete propagation, folder cascade, instance chain updates |

---

## Services Tests (`test/services/pokemon_resolved/`)

Tests for the Flutter-side backend-resolved Pokémon data layer (see [`lib/services/README.md`](../lib/services/README.md#pokemon_resolved)).

| File | What it covers |
|------|---------------|
| `models_test.dart` | `AbilityInfo`, `MoveLearnDetail`, `MoveSummary`, `SpriteUrlsFull`, `PokemonResolvedBackendResponse` JSON parsing and `toPokemonEntry()`/`toPokemonSpeciesEntry()`/`toCosmeticForms()` conversion |
| `pokemon_backend_repository_test.dart` | HTTP calls to `GET /pokemon/{id}/resolved` and sub-endpoints |
| `self_hosted_sprites_test.dart` | Sprite service URLs (#358): `upstreamSpriteUrl()` for each git source (same commit) and Showdown, relative URLs, non-self-hosted URLs; `withUpstreamFallbacks()` order, upstream first while `SpriteHostHealth` has the host down and back after the cooldown |
| `sprite_url_builder_icon_test.dart` | Icon URL selection after the upstream removal of `generation-viii/icons` (#327): `iconUrlCandidates()` folder chain (incl. legacy-URL rewrite and `female/`), `buildIconUrl()`, `apiIconUrl()` preference order; box icons (#332): `BoxIconMap` lookup, priority over the PokéAPI icon for base/Mega/G-Max/variety/Gen 9/form-entry cosmetic, PokéAPI fallback for uncovered names (Z-A Mega, Unown-B); shiny/female box icons (#334): `BoxIconMap` variants, `iconShiny`/`iconFemale`/`iconFemaleShiny` from the map, PokéAPI female ignored for covered names, uncovered names keep PokéAPI female + shiny front sprite, form-entry shiny |
| `resolved_pokemon_provider_test.dart` | `resolvedPokemonProvider` overriding `pokemonResolvedCacheProvider`/`pokemonBackendRepositoryProvider` to exercise the PokéAPI fallback path without Hive or a live backend |

---

## Feature Tests (`test/features/`)

| File | What it covers |
|------|---------------|
| `abilities/abilities_provider_test.dart` | Abilities list provider |
| `items/items_provider_test.dart` | Items list provider |
| `moves/moves_provider_test.dart` | Moves list provider |
| `settings/credits_sheet_test.dart` | Credits list names every icon source and the trademark notice; every credit URL is https; `registerThirdPartyLicenses()` adds PokéSprite's MIT licence (#335) |

---

## Helpers (`test/helpers/`)

| File | Exports | Purpose |
|------|---------|---------|
| `test_app.dart` | `pumpTestApp()` | Minimal widget harness: ProviderScope with DB + auth + connectivity overrides, GoRouter with stub routes |
| `test_database.dart` | `openTestDatabase()` | Returns `AppDatabase(NativeDatabase.memory())` — fully isolated, no file system |

### pumpTestApp signature

```dart
Future<void> pumpTestApp(
  WidgetTester tester,
  Widget screen, {
  required AppDatabase db,
  String? authToken,           // null = logged out
  List<dynamic> extraOverrides = const [],
})
```

Standard overrides always applied:
- `appDatabaseProvider` → the provided in-memory DB
- `authTokenProvider` → `authToken` (null by default)
- `isOnlineProvider` → `Stream.value(false)` (offline by default)
