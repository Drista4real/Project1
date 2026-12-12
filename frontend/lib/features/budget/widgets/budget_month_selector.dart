import 'package:flutter/material.dart';

class BudgetMonthSelector extends StatelessWidget {
  const BudgetMonthSelector({
    super.key,
    required this.label,
    required this.month,
    required this.onMonth,
  });

  final String label;
  final DateTime month;
  final ValueChanged<int> onMonth;

  @override
  Widget build(BuildContext context) => Row(
    children: [
      Expanded(
        child: Text(
          '$label tháng ${month.month}/${month.year}',
          style: TextStyle(
            fontSize: 12,
            color: Theme.of(context).colorScheme.onSurfaceVariant,
          ),
        ),
      ),
      IconButton(
        tooltip: 'Tháng trước',
        onPressed: () => onMonth(-1),
        icon: const Icon(Icons.chevron_left, size: 22),
      ),
      IconButton(
        tooltip: 'Tháng sau',
        onPressed: () => onMonth(1),
        icon: const Icon(Icons.chevron_right, size: 22),
      ),
    ],
  );
}
