import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/onboarding/cubit/monthly_setup_cubit.dart';
import 'package:project_one/features/plan/widgets/plan_widgets.dart';

import 'setup_components.dart';

class StyleStep extends StatelessWidget {
  const StyleStep({super.key, required this.state});

  final MonthlySetupState state;

  @override
  Widget build(BuildContext context) {
    final cubit = context.read<MonthlySetupCubit>();
    return Column(
      children: [
        for (final style in SpendingStyle.values) ...[
          SetupOptionCard(
            icon: style.icon,
            title: style.label,
            subtitle: style.description,
            selected: state.style == style,
            onTap: () => cubit.setStyle(style),
            footer: _RatioBar(style: style),
          ),
          const SizedBox(height: 10),
        ],
      ],
    );
  }
}

class _RatioBar extends StatelessWidget {
  const _RatioBar({required this.style});

  final SpendingStyle style;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final parts = [
      ('food', style.food, theme.colorScheme.primary),
      ('transport', style.transport, AppTheme.expenseCoral),
      ('lifestyle', style.lifestyle, AppTheme.incomeEmerald),
    ];
    // One box with hard gradient stops draws the three shares as segments.
    final colors = <Color>[];
    final stops = <double>[];
    var start = 0.0;
    for (final (_, share, color) in parts) {
      final end = start + share / 100;
      colors.addAll([color, color]);
      stops.addAll([start, end]);
      start = end;
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          key: ValueKey('ratio-bar-${style.name}'),
          width: double.infinity,
          height: 8,
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(4),
            gradient: LinearGradient(colors: colors, stops: stops),
          ),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 12,
          children: [
            for (final (key, share, _) in parts)
              Text(
                '${planGroupLabels[key]} $share%',
                style: theme.textTheme.labelSmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
          ],
        ),
      ],
    );
  }
}
