import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/plan/models/budget_plan_models.dart';

void main() {
  test('plan reports accept decimal strings and preserve calendar dates', () {
    final defaults = SetupDefaults.fromJson({
      'fixed_expenses': [
        {'description': 'Rent', 'amount': '175.25', 'next_date': '2028-02-29'},
      ],
    });
    expect(defaults.fixedExpenses.single.nextDate, DateTime(2028, 2, 29));
    expect(defaults.fixedExpenses.single.amount, 175.25);
    final preview = PlanPreview.fromJson({
      'daily_allowance': '25.5',
      'spendable_budget': '255',
      'survival_floor': 10,
      'groups': [
        {'group_key': 'food', 'total_amount': '255'},
      ],
    });
    expect(preview.groups.single.totalAmount, preview.spendableBudget);
    expect(preview.dailyAllowance, 25.5);
    expect(preview.survivalFloor, 10);
    final actual = DailyAllocation.fromJson({
      'day_index': 1,
      'alloc_date': '2028-02-29',
      'group_key': 'food',
      'amount': '25.5',
      'actual_spent': '10.25',
    });
    expect(actual.amount - actual.actualSpent, 15.25);
    expect(actual.allocDate, defaults.fixedExpenses.single.nextDate);
    expect(actual.groupKey, preview.groups.single.groupKey);
  });
}
