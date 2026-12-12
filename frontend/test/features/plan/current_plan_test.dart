import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/core/network/backend_client.dart';
import 'package:project_one/features/plan/cubit/plan_cubit.dart';
import 'package:project_one/features/plan/data/budget_plan_repository.dart';
import 'package:project_one/features/plan/screens/plan_screen.dart';
import 'package:project_one/features/transactions/cubit/transaction_form_cubit.dart';

import '../../helpers/fake_finance_repository.dart';

const _today = {
  'id': 3,
  'status': 'REBALANCED',
  'start_date': '2026-12-10',
  'duration_days': 21,
  'daily_allowance': '90000',
};
const _tomorrow = {
  'id': 4,
  'status': 'ACTIVE',
  'start_date': '2026-12-13',
  'duration_days': 18,
  'daily_allowance': '70000',
};

class _PlanApi extends BackendClient {
  Map<String, dynamic>? current = _today;
  bool unavailable = false;
  final allocations = <String>[];

  @override
  Future<dynamic> request(
    String method,
    String path, {
    Map<String, dynamic>? body,
    List<int>? bytes,
    String contentType = 'application/json',
  }) async {
    if (method != 'GET') throw StateError(method);
    final uri = Uri.parse(path);
    switch (uri.path) {
      case '/budget-plans/current':
        if (unavailable) throw const FinanceApiException('Offline');
        return {'plan': current};
      case '/budget-plans':
        return {
          'items': [_tomorrow, if (current != null) _today],
        };
      case '/budget-plans/setup-defaults':
        return <String, dynamic>{};
      case '/budget-plans/3/allocations':
      case '/budget-plans/4/allocations':
        allocations.add(path);
        return {'items': []};
      default:
        throw StateError(path);
    }
  }
}

void main() {
  late _PlanApi api;
  late BackendBudgetPlanRepository repository;

  setUp(() {
    api = _PlanApi();
    repository = BackendBudgetPlanRepository(client: api);
  });

  test(
    'default selection uses the current plan and clears on expiry',
    () async {
      final cubit = PlanCubit(repository);
      addTearDown(cubit.close);
      await cubit.load();
      expect(cubit.state.selected?.id, 3);
      expect(api.allocations, ['/budget-plans/3/allocations']);
      api.current = null;
      await cubit.load();
      expect(cubit.state.selected, isNull);
      expect(cubit.state.allocations, isEmpty);
      expect(api.allocations, hasLength(1));
    },
  );

  testWidgets('future plans can be viewed but are not selected automatically', (
    tester,
  ) async {
    api.current = null;
    await tester.pumpWidget(
      MaterialApp(
        home: PlanScreen(repository: repository, today: DateTime(2026, 12, 12)),
      ),
    );
    await tester.pumpAndSettle();
    expect(api.allocations, isEmpty);
    expect(
      tester.widget<ChoiceChip>(find.byType(ChoiceChip)).selected,
      isFalse,
    );
    await tester.tap(find.byType(ChoiceChip));
    await tester.pumpAndSettle();
    expect(api.allocations, ['/budget-plans/4/allocations']);
  });

  test('a fixed expense is saved against today, not the newer goal', () async {
    final finance = FakeFinanceRepository();
    final form = TransactionFormCubit(finance, plans: repository);
    addTearDown(form.close);
    await form.loadReferences();
    form.setFixedExpense(true);
    await form.save(123000, 'Tiền nhà');
    expect(finance.added?['fixed_expense_plan_id'], 3);
  });

  test(
    'refresh drops an expired plan and a previously selected marker',
    () async {
      final finance = FakeFinanceRepository();
      final form = TransactionFormCubit(finance, plans: repository);
      addTearDown(form.close);
      await form.loadReferences();
      form.setFixedExpense(true);
      api.current = null;
      await form.loadReferences();
      expect(form.state.canMarkFixedExpense, isFalse);
      expect(form.state.fixedExpense, isFalse);
    },
  );

  test('a failed refresh does not reuse a previously valid link', () async {
    final finance = FakeFinanceRepository();
    final form = TransactionFormCubit(finance, plans: repository);
    addTearDown(form.close);
    await form.loadReferences();
    form.setFixedExpense(true);
    api.unavailable = true;
    await form.loadReferences();
    await form.save(123000, 'Tiền nhà');
    expect(form.state.saved, isTrue);
    expect(finance.added?['fixed_expense_plan_id'], isNull);
  });

  for (final unavailable in [false, true]) {
    test(
      'no fixed expense link for future-only plans (offline=$unavailable)',
      () async {
        api.current = null;
        api.unavailable = unavailable;
        final finance = FakeFinanceRepository();
        final form = TransactionFormCubit(finance, plans: repository);
        addTearDown(form.close);
        await form.loadReferences();
        expect(form.state.canMarkFixedExpense, isFalse);
        await form.save(123000, 'Tiền nhà');
        expect(form.state.saved, isTrue);
        expect(finance.added?['fixed_expense_plan_id'], isNull);
      },
    );
  }
}
