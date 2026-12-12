import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:project_one/features/onboarding/cubit/monthly_setup_cubit.dart';

import 'setup_components.dart';

class IncomeStep extends StatelessWidget {
  const IncomeStep({super.key, required this.state});

  final MonthlySetupState state;

  String get _source => switch (state.incomeSource) {
    'recurring' => 'Theo khoản thu định kỳ: ${state.incomeLabel ?? 'Lương'}',
    'payroll_day' => 'Theo ngày nhận lương trong hồ sơ',
    'manual' => 'Ngày bạn đã chọn',
    _ => 'Chưa có lịch thu nhập — bạn chọn ngày giúp mình nhé',
  };

  Future<void> _pickDate(BuildContext context) async {
    final cubit = context.read<MonthlySetupCubit>();
    final picked = await showDatePicker(
      context: context,
      initialDate: state.incomeDate.isAfter(state.today)
          ? state.incomeDate
          : state.today.add(const Duration(days: 1)),
      firstDate: state.today.add(const Duration(days: 1)),
      lastDate: state.today.add(const Duration(days: 365)),
      helpText: 'Ngày có thu nhập tiếp theo',
    );
    if (picked != null) cubit.setIncomeDate(picked);
  }

  @override
  Widget build(BuildContext context) {
    final cubit = context.read<MonthlySetupCubit>();
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SetupOptionCard(
          icon: Icons.work_outline,
          title: 'Có, nhận lương định kỳ',
          subtitle: 'Lương, trợ cấp hay khoản thu về cùng ngày mỗi kỳ',
          selected: state.hasFixedIncome,
          onTap: () => cubit.setHasFixedIncome(true),
        ),
        const SizedBox(height: 10),
        SetupOptionCard(
          icon: Icons.trending_up,
          title: 'Không, thu nhập linh hoạt',
          subtitle: 'Tiền không về cố định — kế hoạch mặc định 30 ngày',
          selected: !state.hasFixedIncome,
          onTap: () => cubit.setHasFixedIncome(false),
        ),
        if (state.hasFixedIncome) ...[
          const SizedBox(height: 16),
          Material(
            color: theme.colorScheme.surfaceContainerHighest,
            borderRadius: BorderRadius.circular(12),
            child: InkWell(
              key: const ValueKey('setup-income-date'),
              borderRadius: BorderRadius.circular(12),
              onTap: () => _pickDate(context),
              child: Padding(
                padding: const EdgeInsets.fromLTRB(16, 12, 12, 12),
                child: Row(
                  children: [
                    Icon(
                      Icons.event,
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'Ngày thu nhập tiếp theo',
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.onSurfaceVariant,
                            ),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            formatFullDate(state.incomeDate),
                            style: theme.textTheme.titleMedium,
                          ),
                        ],
                      ),
                    ),
                    Icon(Icons.edit_calendar, color: theme.colorScheme.primary),
                  ],
                ),
              ),
            ),
          ),
          const SizedBox(height: 8),
          SetupNoteRow(icon: Icons.info_outline, text: _source),
        ],
        const SizedBox(height: 16),
        Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: theme.colorScheme.primary,
            borderRadius: BorderRadius.circular(14),
          ),
          child: Row(
            children: [
              Icon(Icons.date_range, color: theme.colorScheme.onPrimary),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Kế hoạch dài ${state.durationDays} ngày',
                      style: theme.textTheme.titleMedium?.copyWith(
                        color: theme.colorScheme.onPrimary,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    Text(
                      'Từ ${formatFullDate(state.today)} đến '
                      '${formatFullDate(state.endDate)}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onPrimary,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}
