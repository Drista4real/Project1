import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/onboarding/cubit/monthly_setup_cubit.dart';
import 'package:project_one/shared/formatters/currency_formatter.dart';
import 'package:project_one/shared/formatters/vnd_input_formatter.dart';

import 'setup_breakdown.dart';
import 'setup_components.dart';

class SavingsStep extends StatefulWidget {
  const SavingsStep({super.key, required this.state});

  final MonthlySetupState state;

  @override
  State<SavingsStep> createState() => _SavingsStepState();
}

class _SavingsStepState extends State<SavingsStep> {
  Timer? _debounce;

  @override
  void dispose() {
    _debounce?.cancel();
    super.dispose();
  }

  void _typed(String text) {
    final cubit = context.read<MonthlySetupCubit>();
    cubit.setCustomSavings(parseVndInput(text) ?? 0);
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 600), cubit.refreshPreview);
  }

  @override
  Widget build(BuildContext context) {
    final cubit = context.read<MonthlySetupCubit>();
    final theme = Theme.of(context);
    final state = widget.state;
    final percent = state.savingsPercent;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final value in savingsPercents)
              ChoiceChip(
                label: Text('$value%'),
                selected: percent == value,
                onSelected: (_) => cubit.setSavingsPercent(value),
              ),
            ChoiceChip(
              label: const Text('Tự nhập'),
              selected: percent == null,
              onSelected: (_) => cubit.setCustomSavings(state.customSavings),
            ),
          ],
        ),
        if (percent == null) ...[
          const SizedBox(height: 12),
          TextFormField(
            key: const ValueKey('setup-custom-savings'),
            initialValue: initialSetupAmount(state.customSavings),
            keyboardType: TextInputType.number,
            inputFormatters: vndInputFormatters(),
            onChanged: _typed,
            decoration: const InputDecoration(
              labelText: 'Số tiền để dành',
              suffixText: '₫',
              border: OutlineInputBorder(),
            ),
          ),
        ],
        const SizedBox(height: 16),
        Container(
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            color: theme.colorScheme.surface,
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: theme.colorScheme.outlineVariant),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                'Để dành trong kỳ',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              const SizedBox(height: 4),
              Text(
                formatVnd(state.savingsTarget),
                style: theme.textTheme.headlineSmall?.copyWith(
                  color: AppTheme.incomeEmerald,
                  fontWeight: FontWeight.w800,
                ),
              ),
              Text(
                percent == null
                    ? 'Số bạn tự nhập'
                    : '$percent% của ${formatVnd(state.amount)}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 16),
        SetupBreakdown(state: state, title: 'TẠM TÍNH'),
      ],
    );
  }
}
