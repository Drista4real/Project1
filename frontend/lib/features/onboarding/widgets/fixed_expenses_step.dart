import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/onboarding/cubit/monthly_setup_cubit.dart';
import 'package:project_one/shared/formatters/currency_formatter.dart';
import 'package:project_one/shared/formatters/vnd_input_formatter.dart';

import 'setup_components.dart';

class FixedExpensesStep extends StatelessWidget {
  const FixedExpensesStep({super.key, required this.state});

  final MonthlySetupState state;

  Future<void> _add(BuildContext context) async {
    final cubit = context.read<MonthlySetupCubit>();
    final name = await showDialog<String>(
      context: context,
      builder: (_) => const _AddFixedExpenseDialog(),
    );
    if (name != null) cubit.addFixed(name);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final paidCount = state.fixedExpenses
        .where((item) => item.selected && item.paid)
        .length;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          decoration: BoxDecoration(
            color: theme.colorScheme.surface,
            borderRadius: BorderRadius.circular(18),
            border: Border.all(color: theme.colorScheme.outlineVariant),
          ),
          child: Column(
            children: [
              for (var index = 0; index < state.fixedExpenses.length; index++)
                _FixedExpenseRow(
                  index: index,
                  item: state.fixedExpenses[index],
                  divider: index > 0,
                ),
            ],
          ),
        ),
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton.icon(
            onPressed: () => _add(context),
            icon: const Icon(Icons.add_circle_outline),
            label: const Text('Thêm khoản khác'),
          ),
        ),
        Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: theme.colorScheme.surfaceContainerHighest,
            borderRadius: BorderRadius.circular(14),
          ),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Tổng cần trả trong kỳ',
                      style: theme.textTheme.bodyMedium?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                    if (paidCount > 0)
                      Text(
                        'Không tính $paidCount khoản đã trả',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                  ],
                ),
              ),
              Text(
                formatVnd(state.fixedTotal),
                key: const ValueKey('setup-fixed-total'),
                style: theme.textTheme.titleLarge?.copyWith(
                  color: AppTheme.expenseCoral,
                  fontWeight: FontWeight.w800,
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

/// Asks for the name of a fixed expense.
///
/// The dialog owns its controller, so it is disposed only after the closing
/// animation, which still reads it.
class _AddFixedExpenseDialog extends StatefulWidget {
  const _AddFixedExpenseDialog();

  @override
  State<_AddFixedExpenseDialog> createState() => _AddFixedExpenseDialogState();
}

class _AddFixedExpenseDialogState extends State<_AddFixedExpenseDialog> {
  final _controller = TextEditingController();

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Thêm khoản chi cố định'),
    content: TextField(
      controller: _controller,
      autofocus: true,
      textCapitalization: TextCapitalization.sentences,
      decoration: const InputDecoration(hintText: 'Ví dụ: Gửi xe'),
      onSubmitted: (value) => Navigator.pop(context, value),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Hủy'),
      ),
      FilledButton(
        onPressed: () => Navigator.pop(context, _controller.text),
        child: const Text('Thêm'),
      ),
    ],
  );
}

class _FixedExpenseRow extends StatelessWidget {
  const _FixedExpenseRow({
    required this.index,
    required this.item,
    required this.divider,
  });

  final int index;
  final FixedExpenseDraft item;
  final bool divider;

  @override
  Widget build(BuildContext context) {
    final cubit = context.read<MonthlySetupCubit>();
    final theme = Theme.of(context);
    return Container(
      padding: const EdgeInsets.fromLTRB(4, 6, 12, 6),
      decoration: BoxDecoration(
        border: divider
            ? Border(top: BorderSide(color: theme.colorScheme.outlineVariant))
            : null,
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Checkbox(
            value: item.selected,
            onChanged: (value) => cubit.toggleFixed(index, value ?? false),
          ),
          Expanded(
            child: Padding(
              padding: const EdgeInsets.only(top: 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    item.label,
                    style: theme.textTheme.titleSmall?.copyWith(
                      decoration: item.paid ? TextDecoration.lineThrough : null,
                      color: item.paid
                          ? theme.colorScheme.onSurfaceVariant
                          : null,
                    ),
                  ),
                  if (item.note != null)
                    Text(
                      item.note!,
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  if (item.selected) ...[
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        Expanded(
                          child: TextFormField(
                            key: ValueKey('setup-fixed-amount-$index'),
                            initialValue: initialSetupAmount(item.amount),
                            keyboardType: TextInputType.number,
                            inputFormatters: vndInputFormatters(),
                            onChanged: (text) => cubit.setFixedAmount(
                              index,
                              parseVndInput(text) ?? 0,
                            ),
                            decoration: const InputDecoration(
                              isDense: true,
                              hintText: 'Số tiền',
                              suffixText: '₫',
                              border: OutlineInputBorder(),
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        FilterChip(
                          label: const Text('Đã trả'),
                          selected: item.paid,
                          onSelected: (value) =>
                              cubit.setFixedPaid(index, value),
                        ),
                      ],
                    ),
                    const SizedBox(height: 4),
                  ],
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
