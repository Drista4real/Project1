import 'package:flutter/material.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/onboarding/cubit/monthly_setup_cubit.dart';
import 'package:project_one/shared/formatters/currency_formatter.dart';

/// The arithmetic behind a plan: the user's inputs and the engine's result.
class SetupBreakdown extends StatelessWidget {
  const SetupBreakdown({
    super.key,
    required this.state,
    this.title,
    this.showDays = false,
  });

  final MonthlySetupState state;
  final String? title;
  final bool showDays;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final preview = state.preview;
    final percent = state.savingsPercent;
    Widget line(String label, Widget value, {bool strong = false}) => Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(
        children: [
          Expanded(
            child: Text(
              label,
              style: theme.textTheme.bodyMedium?.copyWith(
                color: strong ? null : theme.colorScheme.onSurfaceVariant,
                fontWeight: strong ? FontWeight.w700 : null,
              ),
            ),
          ),
          value,
        ],
      ),
    );
    Text amount(num value, {Color? color, bool strong = false}) => Text(
      formatVnd(value),
      style: TextStyle(
        color: color,
        fontWeight: strong ? FontWeight.w800 : FontWeight.w600,
      ),
    );
    final Widget result = state.previewLoading
        ? const SizedBox(
            width: 16,
            height: 16,
            child: CircularProgressIndicator(strokeWidth: 2),
          )
        : preview == null
        ? Text('—', style: TextStyle(color: theme.colorScheme.onSurfaceVariant))
        : amount(
            preview.spendableBudget,
            color: theme.colorScheme.primary,
            strong: true,
          );
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerHighest,
        borderRadius: BorderRadius.circular(16),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (title != null) ...[
            Row(
              children: [
                Icon(
                  Icons.calculate_outlined,
                  size: 18,
                  color: theme.colorScheme.primary,
                ),
                const SizedBox(width: 6),
                Text(
                  title!,
                  style: theme.textTheme.labelLarge?.copyWith(
                    color: theme.colorScheme.primary,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 6),
          ],
          line('Số tiền hiện có', amount(state.amount)),
          line(
            '−  Chi cố định',
            amount(state.fixedTotal, color: AppTheme.expenseCoral),
          ),
          line(
            percent == null ? '−  Để dành' : '−  Để dành ($percent%)',
            amount(state.savingsTarget, color: AppTheme.incomeEmerald),
          ),
          Divider(color: theme.colorScheme.outlineVariant),
          line(
            showDays
                ? '=  Có thể chi ÷ ${state.durationDays} ngày'
                : '=  Có thể chi trong kỳ',
            result,
            strong: true,
          ),
        ],
      ),
    );
  }
}
