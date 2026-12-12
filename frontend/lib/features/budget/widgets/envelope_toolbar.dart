import 'package:flutter/material.dart';

import 'budget_month_selector.dart';

class EnvelopeToolbar extends StatelessWidget {
  const EnvelopeToolbar({
    super.key,
    required this.month,
    required this.search,
    required this.onSearch,
    required this.onMonth,
    required this.onAdd,
    required this.onRebalance,
  });
  final DateTime month;
  final TextEditingController search;
  final VoidCallback onSearch, onAdd, onRebalance;
  final ValueChanged<int> onMonth;

  @override
  Widget build(BuildContext context) => Column(
    children: [
      BudgetMonthSelector(label: 'Phong bao', month: month, onMonth: onMonth),
      TextField(
        key: const ValueKey('category-search'),
        controller: search,
        onChanged: (_) => onSearch(),
        decoration: InputDecoration(
          hintText: 'Tìm kiếm danh mục chi tiêu...',
          hintStyle: TextStyle(
            fontSize: 12,
            color: Theme.of(context).colorScheme.onSurfaceVariant,
          ),
          prefixIcon: const Icon(Icons.search, size: 20),
          suffixIcon: IconButton(
            tooltip: 'Xóa tìm kiếm',
            onPressed: () {
              search.clear();
              onSearch();
            },
            icon: const Icon(Icons.close, size: 17),
          ),
          filled: true,
          fillColor: Theme.of(context).colorScheme.surfaceContainerHighest,
          contentPadding: const EdgeInsets.symmetric(
            vertical: 12,
            horizontal: 16,
          ),
          border: OutlineInputBorder(
            borderRadius: BorderRadius.circular(30),
            borderSide: BorderSide.none,
          ),
        ),
      ),
      const SizedBox(height: 8),
      Row(
        children: [
          Expanded(
            child: FilledButton.icon(
              onPressed: onAdd,
              icon: const Icon(Icons.add_circle_outline, size: 17),
              label: const Text(
                'Thêm danh mục mới',
                textAlign: TextAlign.center,
              ),
              style: FilledButton.styleFrom(
                padding: const EdgeInsets.symmetric(horizontal: 10),
              ),
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: OutlinedButton.icon(
              onPressed: onRebalance,
              icon: const Icon(Icons.tune, size: 17),
              label: const Text('Tái cân bằng %'),
              style: OutlinedButton.styleFrom(
                padding: const EdgeInsets.symmetric(horizontal: 10),
              ),
            ),
          ),
        ],
      ),
    ],
  );
}
