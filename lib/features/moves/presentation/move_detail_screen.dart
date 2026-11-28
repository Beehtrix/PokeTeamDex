import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:poke_team_dex/data/pokemon_data_resolver.dart';
import 'package:poke_team_dex/features/moves/providers/moves_provider.dart'
    show catalogMoveProvider, contestEffectProvider, machineProvider, superContestEffectProvider;
import 'package:poke_team_dex/features/pokedex/providers/pokemon_detail_provider.dart';
import 'package:poke_team_dex/features/pokedex/providers/resolved_pokemon_provider.dart';
import 'package:poke_team_dex/services/pokeapi/models/move_entry.dart';
import 'package:poke_team_dex/shared/theme/pokemon_type_colors.dart';
import 'package:poke_team_dex/shared/widgets/async_value_states.dart';
import 'package:poke_team_dex/shared/widgets/connectivity_status_button.dart';
import 'package:poke_team_dex/shared/widgets/move_type_chip.dart';
import 'package:poke_team_dex/shared/widgets/settings_button.dart';
import 'package:poke_team_dex/shared/widgets/skeleton_box.dart';
import 'package:poke_team_dex/shared/widgets/type_badge.dart';
import 'package:poke_team_dex/shared/widgets/fallback_network_image.dart';
import 'package:poke_team_dex/services/pokemon_resolved/sprite_url_builder.dart'
    show iconUrlCandidates;

class MoveDetailScreen extends ConsumerWidget {
  final String moveName;
  const MoveDetailScreen({super.key, required this.moveName});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final catalogAsync = ref.watch(catalogMoveProvider(moveName));
    // Use the PokéAPI numeric ID when available — some moves (e.g. universal
    // Z-moves) 404 by name but are always reachable by ID.
    final pokeApiKey = catalogAsync.asData?.value.pokeApiId?.toString() ?? moveName;
    final moveAsync = ref.watch(moveProvider(pokeApiKey));

    return moveAsync.when(
      loading: () => Scaffold(
        appBar: AppBar(title: Text(_fmt(moveName))),
        body: const LoadingState(),
      ),
      error: (e, _) => Scaffold(
        appBar: AppBar(title: Text(_fmt(moveName))),
        body: ErrorState(
          error: e,
          onRetry: () {
            ref.invalidate(catalogMoveProvider(moveName));
            ref.invalidate(moveProvider(pokeApiKey));
          },
        ),
      ),
      data: (move) => _MoveDetailBody(move: move, moveName: moveName),
    );
  }
}

// ── Body ──────────────────────────────────────────────────────────────────────

class _MoveDetailBody extends ConsumerWidget {
  final MoveEntry move;
  final String moveName;
  const _MoveDetailBody({required this.move, required this.moveName});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colorScheme = Theme.of(context).colorScheme;
    final typeColor = move.typeName != null
        ? (PokemonTypeColors.colors[move.typeName] ?? colorScheme.primary)
        : colorScheme.primary;
    final displayName = ref
            .watch(catalogMoveProvider(moveName))
            .asData
            ?.value
            .displayName ??
        _fmt(moveName);

    return Scaffold(
      appBar: AppBar(
        title: Text(displayName),
        backgroundColor: typeColor.withValues(alpha: 0.15),
        actions: [const ConnectivityStatusButton(), const SettingsButton()],
      ),
      body: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _Header(move: move, typeColor: typeColor, moveName: moveName),
            _Section(title: 'Stats', child: _StatsCard(move: move)),
            if (move.meta != null && move.meta!.hasNonTrivialData)
              _Section(
                  title: 'Battle Data', child: _MetaCard(meta: move.meta!)),
            if (move.shortEffect != null)
              _Section(
                title: 'Effect',
                child: Text(move.shortEffect!,
                    style: Theme.of(context).textTheme.bodyMedium),
              ),
            if (move.flavorTextEntries.isNotEmpty)
              _FlavorSection(entries: move.flavorTextEntries),
            if (move.pastValues.isNotEmpty)
              _Section(
                title: 'Past Values',
                child: _PastValuesCard(pastValues: move.pastValues),
              ),
            if (move.contestTypeName != null ||
                move.contestEffectUrl != null ||
                (move.contestCombos != null && move.contestCombos!.hasAny))
              _Section(
                  title: 'Contest', child: _ContestCard(move: move)),
            if (move.machines.isNotEmpty)
              _Section(
                title: 'TM / HM / TR',
                child: _MachinesCard(machines: move.machines),
              ),
            if (move.learnedByPokemon.isNotEmpty)
              _Section(
                title: 'Learned by (${move.learnedByPokemon.length})',
                child: _LearnedByGrid(pokemon: move.learnedByPokemon),
              ),
            const SizedBox(height: 32),
          ],
        ),
      ),
    );
  }
}

// ── Header ────────────────────────────────────────────────────────────────────

class _Header extends ConsumerWidget {
  final MoveEntry move;
  final Color typeColor;
  final String moveName;
  const _Header({required this.move, required this.typeColor, required this.moveName});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final textTheme = Theme.of(context).textTheme;
    final colorScheme = Theme.of(context).colorScheme;

    // Use moveName (the catalog key) not move.name (PokéAPI slug with --physical suffix).
    final catalogEntry = ref.watch(catalogMoveProvider(moveName)).asData?.value;
    final special = classifyMoveType(catalogEntry);
    final catalogDamageClass = catalogEntry?.damageClass;
    final displayName = catalogEntry?.displayName ?? _fmt(moveName);
    final effectiveDamageClass = (catalogDamageClass != null &&
            catalogDamageClass.isNotEmpty)
        ? catalogDamageClass
        : move.damageClass;
    final categoryIcon = _categoryIconFor(effectiveDamageClass);

    return Container(
      width: double.infinity,
      color: typeColor.withValues(alpha: 0.12),
      padding: const EdgeInsets.fromLTRB(20, 20, 20, 24),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: 60,
            height: 60,
            decoration: BoxDecoration(
              color: typeColor.withValues(alpha: 0.2),
              shape: BoxShape.circle,
            ),
            child: Center(
              child: Text(categoryIcon,
                  style:
                      textTheme.headlineSmall?.copyWith(color: typeColor)),
            ),
          ),
          const SizedBox(width: 16),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(displayName,
                    style: textTheme.headlineMedium
                        ?.copyWith(fontWeight: FontWeight.bold)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 6,
                  runSpacing: 4,
                  children: [
                    if (move.typeName != null)
                      TypeBadge(type: move.typeName!),
                    if (special != null) MoveTypeChip(type: special),
                    _InfoBadge(
                      label: _categoryLabel(effectiveDamageClass),
                      color: colorScheme.surfaceContainerHighest,
                      textColor: colorScheme.onSurfaceVariant,
                    ),
                    if (move.generationName != null)
                      _InfoBadge(
                        label: _genLabel(move.generationName!),
                        color: colorScheme.secondaryContainer,
                        textColor: colorScheme.onSecondaryContainer,
                      ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

// ── Stats card ────────────────────────────────────────────────────────────────

class _StatsCard extends StatelessWidget {
  final MoveEntry move;
  const _StatsCard({required this.move});

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        _StatRow('Power',
            move.power?.toString() ?? '—'),
        _StatRow('Accuracy',
            move.accuracy != null ? '${move.accuracy}%' : 'Always hits'),
        _StatRow('PP', move.pp?.toString() ?? '—'),
        _StatRow('Priority',
            move.priority == 0 ? '0 (normal)' : '${move.priority > 0 ? '+' : ''}${move.priority}'),
        if (move.targetName != null)
          _StatRow('Target', _targetLabel(move.targetName!)),
        if (move.meta?.categoryName != null)
          _StatRow('Category', _fmt(move.meta!.categoryName!)),
      ],
    );
  }
}

// ── Meta / battle data ────────────────────────────────────────────────────────

class _MetaCard extends StatelessWidget {
  final MoveMeta meta;
  const _MetaCard({required this.meta});

  @override
  Widget build(BuildContext context) {
    final rows = <Widget>[];
    if (meta.ailmentName != null && meta.ailmentName != 'none') {
      rows.add(_StatRow('Ailment', _fmt(meta.ailmentName!)));
    }
    if (meta.ailmentChance > 0) {
      rows.add(_StatRow('Ailment chance', '${meta.ailmentChance}%'));
    }
    if (meta.flinchChance > 0) {
      rows.add(_StatRow('Flinch chance', '${meta.flinchChance}%'));
    }
    if (meta.critRate > 0) {
      rows.add(_StatRow('Crit stage', '+${meta.critRate}'));
    }
    if (meta.drain != 0) {
      rows.add(_StatRow('Drain', '${meta.drain}%'));
    }
    if (meta.healing != 0) {
      rows.add(_StatRow('Healing', '${meta.healing}%'));
    }
    if (meta.statChance > 0) {
      rows.add(_StatRow('Stat change', '${meta.statChance}%'));
    }
    if (meta.minHits != null && meta.maxHits != null) {
      rows.add(_StatRow('Hits',
          meta.minHits == meta.maxHits
              ? '${meta.minHits}'
              : '${meta.minHits}–${meta.maxHits}'));
    }
    if (meta.minTurns != null && meta.maxTurns != null) {
      rows.add(_StatRow('Duration', '${meta.minTurns}–${meta.maxTurns} turns'));
    }
    return Column(children: rows);
  }
}

// ── Flavor text ───────────────────────────────────────────────────────────────

class _FlavorSection extends StatefulWidget {
  final List<MoveFlavorText> entries;
  const _FlavorSection({required this.entries});

  @override
  State<_FlavorSection> createState() => _FlavorSectionState();
}

class _FlavorSectionState extends State<_FlavorSection> {
  String? _selectedVg;

  @override
  void initState() {
    super.initState();
    if (widget.entries.isNotEmpty) {
      _selectedVg = widget.entries.last.versionGroupName;
    }
  }

  @override
  Widget build(BuildContext context) {
    final textTheme = Theme.of(context).textTheme;
    final entry = widget.entries
        .where((e) => e.versionGroupName == _selectedVg)
        .firstOrNull;

    return _Section(
      title: 'Flavor Text',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            height: 36,
            child: ListView(
              scrollDirection: Axis.horizontal,
              children: widget.entries.map((e) {
                return Padding(
                  padding: const EdgeInsets.only(right: 6),
                  child: ChoiceChip(
                    label: Text(_vgLabel(e.versionGroupName),
                        style: const TextStyle(fontSize: 11)),
                    selected: _selectedVg == e.versionGroupName,
                    onSelected: (_) =>
                        setState(() => _selectedVg = e.versionGroupName),
                    visualDensity: VisualDensity.compact,
                    padding: EdgeInsets.zero,
                  ),
                );
              }).toList(),
            ),
          ),
          if (entry != null) ...[
            const SizedBox(height: 10),
            Text(entry.text, style: textTheme.bodyMedium),
          ],
        ],
      ),
    );
  }
}

// ── Past values ───────────────────────────────────────────────────────────────

class _PastValuesCard extends StatelessWidget {
  final List<MovePastValue> pastValues;
  const _PastValuesCard({required this.pastValues});

  @override
  Widget build(BuildContext context) {
    final textTheme = Theme.of(context).textTheme;
    final colorScheme = Theme.of(context).colorScheme;
    return Column(
      children: pastValues.map((pv) {
        final parts = <String>[];
        if (pv.power != null) parts.add('Power: ${pv.power}');
        if (pv.accuracy != null) parts.add('Acc: ${pv.accuracy}%');
        if (pv.pp != null) parts.add('PP: ${pv.pp}');
        if (pv.typeName != null) parts.add('Type: ${_fmt(pv.typeName!)}');
        if (pv.effect != null) parts.add(pv.effect!);
        return Padding(
          padding: const EdgeInsets.symmetric(vertical: 4),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              SizedBox(
                width: 110,
                child: Text(_vgLabel(pv.versionGroupName),
                    style: textTheme.bodySmall?.copyWith(
                        color: colorScheme.onSurfaceVariant)),
              ),
              Expanded(
                child: Text(
                  parts.isEmpty ? '—' : parts.join('  ·  '),
                  style: textTheme.bodySmall,
                ),
              ),
            ],
          ),
        );
      }).toList(),
    );
  }
}

// ── Contest ───────────────────────────────────────────────────────────────────

const _contestTypeColors = {
  'cool':      Color(0xFFE53935),
  'beautiful': Color(0xFF1E88E5),
  'cute':      Color(0xFFE91E63),
  'clever':    Color(0xFF43A047),
  'tough':     Color(0xFF795548),
};

class _ContestCard extends ConsumerWidget {
  final MoveEntry move;
  const _ContestCard({required this.move});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colorScheme = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    final contestType = move.contestTypeName;
    final typeColor = contestType != null
        ? (_contestTypeColors[contestType] ?? colorScheme.primary)
        : colorScheme.primary;

    final effectAsync = move.contestEffectUrl != null
        ? ref.watch(contestEffectProvider(move.contestEffectUrl!))
        : null;
    final superAsync = move.superContestEffectUrl != null
        ? ref.watch(superContestEffectProvider(move.superContestEffectUrl!))
        : null;

    final combos = move.contestCombos;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        // Contest type badge
        if (contestType != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 12),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(
                color: typeColor,
                borderRadius: BorderRadius.circular(6),
              ),
              child: Text(
                '${contestType[0].toUpperCase()}${contestType.substring(1)}',
                style: textTheme.labelMedium?.copyWith(
                  color: Colors.white,
                  fontWeight: FontWeight.bold,
                ),
              ),
            ),
          ),

        // Regular contest (Gen III)
        if (effectAsync != null) ...[
          Text('Regular Contest (Gen III)',
              style: textTheme.labelMedium
                  ?.copyWith(color: colorScheme.onSurfaceVariant)),
          const SizedBox(height: 6),
          effectAsync.when(
            loading: () => const _HeartBarSkeleton(),
            error: (_, _) => const SizedBox.shrink(),
            data: (e) => Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                _HeartBarRow(
                    label: 'Appeal', filled: e.appeal, total: 8,
                    color: Colors.red),
                if (e.jam > 0) ...[
                  const SizedBox(height: 4),
                  _HeartBarRow(
                      label: 'Jam', filled: e.jam, total: 4,
                      color: Colors.black87),
                ],
                if (e.shortEffect != null &&
                    e.shortEffect != 'No additional effect.') ...[
                  const SizedBox(height: 4),
                  Text(e.shortEffect!,
                      style: textTheme.bodySmall
                          ?.copyWith(color: colorScheme.onSurfaceVariant)),
                ],
              ],
            ),
          ),
          const SizedBox(height: 12),
        ],

        // Super contest (Gen IV)
        if (superAsync != null) ...[
          Text('Super Contest (Gen IV)',
              style: textTheme.labelMedium
                  ?.copyWith(color: colorScheme.onSurfaceVariant)),
          const SizedBox(height: 6),
          superAsync.when(
            loading: () => const _HeartBarSkeleton(),
            error: (_, _) => const SizedBox.shrink(),
            data: (s) => _HeartBarRow(
                label: 'Appeal', filled: s.appeal, total: 6,
                color: Colors.red),
          ),
          const SizedBox(height: 12),
        ],

        // Combos
        if (combos != null) ...[
          if (combos.normalUseBefore.isNotEmpty)
            _StatRow('Use before', combos.normalUseBefore.map(_fmt).join(', ')),
          if (combos.normalUseAfter.isNotEmpty)
            _StatRow('Use after', combos.normalUseAfter.map(_fmt).join(', ')),
          if (combos.superUseBefore.isNotEmpty)
            _StatRow('Super — use before',
                combos.superUseBefore.map(_fmt).join(', ')),
          if (combos.superUseAfter.isNotEmpty)
            _StatRow('Super — use after',
                combos.superUseAfter.map(_fmt).join(', ')),
        ],
      ],
    );
  }
}

class _HeartBarRow extends StatelessWidget {
  final String label;
  final int filled;
  final int total;
  final Color color;
  const _HeartBarRow(
      {required this.label,
      required this.filled,
      required this.total,
      required this.color});

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        SizedBox(
          width: 56,
          child: Text(label,
              style: Theme.of(context).textTheme.bodySmall?.copyWith(
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  )),
        ),
        ...List.generate(
          total,
          (i) => Icon(
            i < filled ? Icons.favorite_rounded : Icons.favorite_border_rounded,
            size: 16,
            color: i < filled
                ? color
                : Theme.of(context)
                    .colorScheme
                    .onSurfaceVariant
                    .withValues(alpha: 0.25),
          ),
        ),
        const SizedBox(width: 6),
        Text(
          '$filled / $total',
          style: Theme.of(context).textTheme.labelSmall?.copyWith(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
              ),
        ),
      ],
    );
  }
}

class _HeartBarSkeleton extends StatelessWidget {
  const _HeartBarSkeleton();
  @override
  Widget build(BuildContext context) => const SizedBox(height: 20);
}

// ── Machines ──────────────────────────────────────────────────────────────────

class _MachinesCard extends ConsumerWidget {
  final List<MoveMachineRef> machines;
  const _MachinesCard({required this.machines});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Column(
      children: machines.map((m) => _MachineTile(machine: m)).toList(),
    );
  }
}

class _MachineTile extends ConsumerWidget {
  final MoveMachineRef machine;
  const _MachineTile({required this.machine});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final machineAsync = ref.watch(machineProvider(machine.machineUrl));
    final textTheme = Theme.of(context).textTheme;
    final colorScheme = Theme.of(context).colorScheme;

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(
        children: [
          SizedBox(
            width: 130,
            child: Text(_vgLabel(machine.versionGroupName),
                style: textTheme.bodySmall
                    ?.copyWith(color: colorScheme.onSurfaceVariant)),
          ),
          machineAsync.when(
            loading: () => const SkeletonBox(width: 80, height: 12),
            error: (_, _) => Text('—', style: textTheme.bodySmall),
            data: (item) => GestureDetector(
              onTap: () => context.push('/items/${item['name']}'),
              child: Text(
                _fmt(item['name']!).toUpperCase(),
                style: textTheme.bodySmall?.copyWith(
                  color: colorScheme.primary,
                  fontWeight: FontWeight.bold,
                  decoration: TextDecoration.underline,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

// ── Learned by Pokémon ────────────────────────────────────────────────────────

class _LearnedByGrid extends StatefulWidget {
  final List<MovePokemonRef> pokemon;
  const _LearnedByGrid({required this.pokemon});

  @override
  State<_LearnedByGrid> createState() => _LearnedByGridState();
}

class _LearnedByGridState extends State<_LearnedByGrid> {
  static const _pageSize = 30;
  int _shown = _pageSize;

  @override
  Widget build(BuildContext context) {
    final visible = widget.pokemon.take(_shown).toList();
    final remaining = widget.pokemon.length - _shown;

    return Column(
      children: [
        ListView.builder(
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          itemCount: visible.length,
          itemBuilder: (_, i) => _PokemonListTile(pokemon: visible[i]),
        ),
        if (remaining > 0) ...[
          const SizedBox(height: 4),
          TextButton(
            onPressed: () => setState(() =>
                _shown = (_shown + _pageSize).clamp(0, widget.pokemon.length)),
            child: Text('Show more ($remaining remaining)'),
          ),
        ],
      ],
    );
  }
}

class _PokemonListTile extends ConsumerWidget {
  final MovePokemonRef pokemon;
  const _PokemonListTile({required this.pokemon});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colorScheme = Theme.of(context).colorScheme;
    final sprites = ref
        .watch(resolvedPokemonProvider((id: pokemon.id, gen: null)))
        .asData
        ?.value
        .spriteUrls;
    final iconUrl = sprites?.icon ?? sprites?.gameFront ??
        PokemonDataResolver.iconFallbackUrl(pokemon.id);

    return ListTile(
      dense: true,
      contentPadding: const EdgeInsets.symmetric(horizontal: 0, vertical: 0),
      leading: FallbackNetworkImage(
        // Icon URLs expand to every PokeAPI icon folder (#327).
        urls: [
          ...iconUrlCandidates(iconUrl),
          if (sprites?.gameFront != null) sprites!.gameFront!,
        ],
        width: 40,
        height: 30,
        fit: BoxFit.contain,
        scale: IconScale.relative,
        errorWidget: (_) => Icon(
          Icons.catching_pokemon,
          size: 28,
          color: colorScheme.onSurfaceVariant.withValues(alpha: 0.4),
        ),
      ),
      title: Text(pokemon.displayName),
      trailing: const Icon(Icons.chevron_right, size: 18),
      onTap: () => context.push('/pokedex/${pokemon.id}'),
    );
  }
}

// ── Shared layout widgets ─────────────────────────────────────────────────────

class _Section extends StatelessWidget {
  final String title;
  final Widget child;
  const _Section({required this.title, required this.child});

  @override
  Widget build(BuildContext context) {
    final textTheme = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 20, 16, 0),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title,
              style: textTheme.titleMedium
                  ?.copyWith(fontWeight: FontWeight.bold)),
          const SizedBox(height: 8),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: SizedBox(width: double.infinity, child: child),
            ),
          ),
        ],
      ),
    );
  }
}

class _StatRow extends StatelessWidget {
  final String label;
  final String value;
  const _StatRow(this.label, this.value);

  @override
  Widget build(BuildContext context) {
    final textTheme = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 5),
      child: Row(
        children: [
          SizedBox(
            width: 110,
            child: Text(label,
                style: textTheme.bodySmall?.copyWith(
                    color:
                        Theme.of(context).colorScheme.onSurfaceVariant)),
          ),
          Expanded(child: Text(value, style: textTheme.bodyMedium)),
        ],
      ),
    );
  }
}

class _InfoBadge extends StatelessWidget {
  final String label;
  final Color color;
  final Color textColor;
  const _InfoBadge(
      {required this.label,
      required this.color,
      required this.textColor});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(
          color: color, borderRadius: BorderRadius.circular(6)),
      child: Text(label,
          style: Theme.of(context).textTheme.labelSmall?.copyWith(
              color: textColor, fontWeight: FontWeight.bold)),
    );
  }
}

// ── Display helpers ───────────────────────────────────────────────────────────

String _fmt(String s) => s
    .split('-')
    .map((p) => p.isEmpty ? '' : '${p[0].toUpperCase()}${p.substring(1)}')
    .join(' ');

String _categoryLabel(String? cat) => cat == null ? '—' : _fmt(cat);

String _categoryIconFor(String? damageClass) => switch (damageClass) {
      'physical' => '⚔',
      'special'  => '✨',
      'status'   => '●',
      'varies'   => '↕',
      _          => '—',
    };

String _genLabel(String gen) {
  const m = {
    'generation-i': 'Gen I', 'generation-ii': 'Gen II',
    'generation-iii': 'Gen III', 'generation-iv': 'Gen IV',
    'generation-v': 'Gen V', 'generation-vi': 'Gen VI',
    'generation-vii': 'Gen VII', 'generation-viii': 'Gen VIII',
    'generation-ix': 'Gen IX',
  };
  return m[gen] ?? _fmt(gen);
}

String _targetLabel(String t) {
  const m = {
    'selected-pokemon': 'Selected Pokémon',
    'specific-move': 'Specific move',
    'ally': 'Ally',
    'users-field': "User's field",
    'user-or-ally': 'User or ally',
    'opponents-field': "Opponent's field",
    'user': 'User',
    'random-opponent': 'Random opponent',
    'all-other-pokemon': 'All others',
    'all-opponents': 'All opponents',
    'entire-field': 'Entire field',
    'user-and-allies': 'User and allies',
    'all-pokemon': 'All Pokémon',
    'all-allies': 'All allies',
    'fainting-pokemon': 'Fainting Pokémon',
  };
  return m[t] ?? _fmt(t);
}

String _vgLabel(String vg) {
  const m = {
    'red-blue': 'Red/Blue', 'yellow': 'Yellow',
    'gold-silver': 'Gold/Silver', 'crystal': 'Crystal',
    'ruby-sapphire': 'Ruby/Sapphire', 'emerald': 'Emerald',
    'firered-leafgreen': 'FR/LG',
    'diamond-pearl': 'Diamond/Pearl', 'platinum': 'Platinum',
    'heartgold-soulsilver': 'HG/SS',
    'black-white': 'Black/White', 'black-2-white-2': 'B2/W2',
    'x-y': 'X/Y', 'omega-ruby-alpha-sapphire': 'OR/AS',
    'sun-moon': 'Sun/Moon', 'ultra-sun-ultra-moon': 'US/UM',
    'sword-shield': 'Sword/Shield',
    'brilliant-diamond-and-shining-pearl': 'BD/SP',
    'legends-arceus': 'Legends: Arceus',
    'scarlet-violet': 'Scarlet/Violet',
  };
  return m[vg] ?? _fmt(vg);
}
