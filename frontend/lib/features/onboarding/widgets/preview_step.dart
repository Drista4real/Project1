import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/onboarding/cubit/monthly_setup_cubit.dart';
import 'package:project_one/features/plan/widgets/plan_widgets.dart';
import 'package:project_one/shared/formatters/currency_formatter.dart';

import 'setup_breakdown.dart';

class PreviewStep extends StatelessWidget {
  const PreviewStep({super.key, required this.state});

  final MonthlySetupState state;

  @override
  Widget build(BuildContext context) {
    final preview = state.preview;
    if (state.previewLoading) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: 48),
        child: Column(
          children: [
            CircularProgressIndicator(),
            SizedBox(height: 16),
            Text('Đang tính kế hoạch…'),
          ],
        ),
      );
    }
    if (preview == null) return _PreviewFailure(state: state);
    final theme = Theme.of(context);
    final onPrimary = theme.colorScheme.onPrimary;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(
            color: theme.colorScheme.primary,
            borderRadius: BorderRadius.circular(20),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Icon(Icons.date_range, size: 18, color: onPrimary),
                  const SizedBox(width: 8),
                  Text(
                    '${state.durationDays} NGÀY · ${formatDayMonth(state.today)} – '
                    '${formatDayMonth(state.endDate)}',
                    style: theme.textTheme.labelMedium?.copyWith(
                      color: onPrimary,
                      letterSpacing: 0.5,
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              Text(
                'Mỗi ngày được chi',
                style: theme.textTheme.bodyMedium?.copyWith(color: onPrimary),
              ),
              FittedBox(
                fit: BoxFit.scaleDown,
                alignment: Alignment.centerLeft,
                child: Text(
                  formatVnd(preview.dailyAllowance),
                  key: const ValueKey('setup-daily-allowance'),
                  style: theme.textTheme.displaySmall?.copyWith(
                    color: onPrimary,
                    fontWeight: FontWeight.w800,
                  ),
                ),
              ),
              const SizedBox(height: 10),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
                decoration: BoxDecoration(
                  color: onPrimary.withAlpha(30),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Row(
                  children: [
                    Icon(Icons.shield_outlined, size: 16, color: onPrimary),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        'Mức sàn sinh tồn: '
                        '${formatVnd(preview.survivalFloor)}/ngày',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: onPrimary,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: theme.colorScheme.surface,
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: theme.colorScheme.outlineVariant),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                'Chia theo nhóm mỗi ngày',
                style: theme.textTheme.titleSmall,
              ),
              const SizedBox(height: 8),
              for (final group in preview.groups)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: Row(
                    children: [
                      Icon(
                        planGroupIcons[group.groupKey] ?? Icons.circle_outlined,
                        size: 20,
                        color: theme.colorScheme.primary,
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Text(
                          planGroupLabels[group.groupKey] ?? group.groupKey,
                        ),
                      ),
                      Text(
                        formatVnd(group.dailyAmount),
                        style: const TextStyle(fontWeight: FontWeight.w700),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        SetupBreakdown(state: state, title: 'Cách tính', showDays: true),
        if (state.submitError != null) ...[
          const SizedBox(height: 12),
          Text(
            state.submitError!,
            style: TextStyle(color: theme.colorScheme.error),
          ),
        ],
      ],
    );
  }
}

class _PreviewFailure extends StatelessWidget {
  const _PreviewFailure({required this.state});

  final MonthlySetupState state;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final cubit = context.read<MonthlySetupCubit>();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          key: const ValueKey('setup-preview-error'),
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            color: AppTheme.expenseCoral.withAlpha(28),
            borderRadius: BorderRadius.circular(18),
            border: Border.all(color: AppTheme.expenseCoral),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Icon(Icons.error_outline, color: AppTheme.expenseCoral),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      'Chưa lập được kế hoạch',
                      style: theme.textTheme.titleMedium?.copyWith(
                        color: AppTheme.expenseCoral,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Text(
                state.previewError ??
                    'Số tiền hiện có phải nhiều hơn chi cố định và tiền để dành.',
                style: theme.textTheme.bodyMedium,
              ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        SetupBreakdown(state: state),
        const SizedBox(height: 16),
        Text(
          'Bạn có thể',
          style: theme.textTheme.titleSmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton.tonalIcon(
              onPressed: () => cubit.setSavingsPercent(0),
              icon: const Icon(Icons.savings_outlined),
              label: const Text('Giảm để dành về 0%'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => cubit.goTo(2),
              icon: const Icon(Icons.receipt_long_outlined),
              label: const Text('Xem lại khoản chi cố định'),
            ),
            FilledButton.tonalIcon(
              onPressed: () => cubit.goTo(0),
              icon: const Icon(Icons.edit_outlined),
              label: const Text('Sửa số tiền hiện có'),
            ),
            TextButton.icon(
              onPressed: cubit.refreshPreview,
              icon: const Icon(Icons.refresh),
              label: const Text('Thử lại'),
            ),
          ],
        ),
      ],
    );
  }
}
