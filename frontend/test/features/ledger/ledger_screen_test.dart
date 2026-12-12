import 'package:flutter/material.dart';

import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/finance/domain/entities/transaction.dart';
import 'package:project_one/features/ledger/screens/ledger_screen.dart';
import '../../helpers/fake_finance_repository.dart';
import '../../helpers/memory_management_repository.dart';
import '../../helpers/supabase_test_setup.dart';

class _MonthlyLedger extends FakeFinanceRepository {
  @override
  Future<List<Transaction>> getTransactions() async {
    final now = DateTime.now();
    Transaction entry(int id, String type, double amount, DateTime date) =>
        Transaction(
          id: id,
          userId: 'user',
          transactionType: type,
          amount: amount,
          transactionDate: date,
          createdAt: date,
        );
    return [
      entry(1, 'expense', 47000, now),
      entry(
        2,
        'expense',
        5000,
        DateTime(now.year, now.month, now.day == 1 ? 2 : 1),
      ),
      entry(3, 'transfer', 9000, now),
      entry(4, 'income', 100000, now),
      entry(5, 'expense', 12000, DateTime(now.year, now.month - 1, 1)),
    ];
  }
}

void main() {
  configureTestSupabase();
  group('LedgerScreen UI', () {
    testWidgets('expense badge follows the month shown in the ledger', (
      tester,
    ) async {
      tester.view.physicalSize = const Size(600, 1600);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(
        MaterialApp(home: LedgerScreen(repository: _MonthlyLedger())),
      );
      await tester.pumpAndSettle();
      expect(find.text('Chi: -52.000₫'), findsOneWidget);
      await tester.tap(find.byIcon(Icons.chevron_left));
      await tester.pumpAndSettle();
      expect(find.text('Chi: -12.000₫'), findsOneWidget);
    });

    testWidgets('ledger opens category management on a narrow phone', (
      tester,
    ) async {
      tester.view.physicalSize = const Size(320, 720);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(
        MaterialApp(
          home: LedgerScreen(
            repository: FakeFinanceRepository(),
            managementRepository: MemoryManagementRepository(),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      await tester.ensureVisible(find.text('Danh mục'));
      await tester.tap(find.text('Danh mục'));
      await tester.pumpAndSettle();
      expect(find.text('Quản lý danh mục & phong bao'), findsOneWidget);
      expect(find.text('Nhu cầu thiết yếu'), findsOneWidget);
      expect(
        find.widgetWithText(FilledButton, 'Thêm danh mục mới'),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    });
    testWidgets('negative wallet balance keeps its sign', (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          home: LedgerScreen(
            repository: FakeFinanceRepository(balance: -45000),
          ),
        ),
      );
      await tester.pumpAndSettle();
      final balance = tester.widget<Text>(
        find.byKey(const ValueKey('availableBalance')),
      );
      expect(balance.data, '-45.000₫');
    });
    testWidgets('shows the ledger balance and switches to month list', (
      tester,
    ) async {
      await tester.pumpWidget(
        MaterialApp(
          home: LedgerScreen(
            repository: FakeFinanceRepository(balance: 18450000),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.widgetWithText(AppBar, 'Sổ thu chi'), findsOneWidget);
      expect(
        find.descendant(
          of: find.byType(ListView),
          matching: find.text('Trang chủ'),
        ),
        findsNothing,
      );
      expect(find.text('CÒN DƯ KHẢ DỤNG'), findsOneWidget);
      expect(find.textContaining('18.450.000₫'), findsOneWidget);
      expect(find.text('Lịch'), findsOneWidget);
      expect(find.text('Tháng này'), findsOneWidget);

      await tester.tap(find.text('Tháng này'));
      await tester.pumpAndSettle();

      expect(find.text('Lịch'), findsOneWidget);
      expect(find.byIcon(Icons.chevron_left), findsNothing);
    });

    testWidgets('shows the calendar after selecting calendar mode', (
      tester,
    ) async {
      await tester.pumpWidget(
        MaterialApp(home: LedgerScreen(repository: FakeFinanceRepository())),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.text('Tháng này'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Lịch'));
      await tester.pumpAndSettle();

      expect(find.byIcon(Icons.chevron_left), findsOneWidget);
      expect(
        find.widgetWithIcon(IconButton, Icons.chevron_right),
        findsOneWidget,
      );
    });
  });
}
