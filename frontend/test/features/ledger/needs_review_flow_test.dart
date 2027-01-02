import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/finance/domain/entities/category.dart';
import 'package:project_one/features/finance/domain/entities/financial_overview.dart';
import 'package:project_one/features/finance/domain/entities/transaction.dart';
import 'package:project_one/features/ledger/screens/ledger_screen.dart';
import 'package:project_one/features/transactions/screens/transaction_detail_screen.dart';
import '../../helpers/fake_finance_repository.dart';

class _ReviewRepo extends FakeFinanceRepository {
  _ReviewRepo(this.tx);
  Transaction tx;

  @override
  Future<FinancialOverview> getOverview() async => FinancialOverview(
    currentBalance: 1000000,
    monthlyIncome: 0,
    monthlyExpense: tx.amount,
  );

  @override
  Future<List<Transaction>> getTransactions() async => [tx];

  @override
  Future<Transaction> getTransaction(int id) async => tx;

  @override
  Future<List<Category>> getCategories() async => const [
    Category(id: 10, name: 'Ăn uống & Đi chợ', isIncome: false),
    Category(id: 15, name: 'Chi phí phát sinh khác', isIncome: false),
    Category(id: 20, name: 'Lương & Thưởng', isIncome: true),
  ];

  @override
  Future<void> updateTransaction(int id, Map<String, dynamic> changes) async {
    updated = changes;
    tx = Transaction(
      id: tx.id,
      userId: tx.userId,
      accountId: tx.accountId,
      categoryId: changes['category_id'] as int?,
      categoryName: 'Ăn uống & Đi chợ',
      amount: tx.amount,
      transactionType: tx.transactionType,
      rawDescription: tx.rawDescription,
      cleanDescription: tx.cleanDescription,
      categoryPredicted: tx.categoryPredicted,
      confidenceScore: tx.confidenceScore,
      transactionDate: tx.transactionDate,
      createdAt: tx.createdAt,
      isVerified: changes['is_verified'] as bool? ?? tx.isVerified,
      externalRef: tx.externalRef,
    );
  }
}

void main() {
  testWidgets(
    'LedgerScreen shows needs-review section and confirms category in detail',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(600, 1500));
      addTearDown(() => tester.binding.setSurfaceSize(null));

      final now = DateTime.now();
      final repo = _ReviewRepo(
        Transaction(
          id: 42,
          userId: 'user-1',
          accountId: 1,
          categoryId: 15,
          categoryName: 'Chi phí phát sinh khác',
          categoryPredicted: 'Khác',
          confidenceScore: 0.42,
          amount: 55000,
          transactionType: 'expense',
          rawDescription: 'NGUYEN VAN A chuyen tien',
          transactionDate: now,
          createdAt: now,
          isVerified: false,
          externalRef: 'sepay:92705',
        ),
      );

      await tester.pumpWidget(
        MaterialApp(home: LedgerScreen(repository: repo)),
      );
      await tester.pumpAndSettle();

      expect(find.text('Cần kiểm tra (1)'), findsOneWidget);
      expect(find.textContaining('Tin cậy 42%'), findsOneWidget);

      await tester.tap(find.text('NGUYEN VAN A chuyen tien').first);
      await tester.pumpAndSettle();

      expect(find.byType(TransactionDetailScreen), findsOneWidget);
      expect(
        find.text('Cần kiểm tra danh mục (tin cậy AI 42%).'),
        findsOneWidget,
      );

      await tester.tap(find.text('Chọn lại danh mục & Xác nhận'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Ăn uống & Đi chợ'));
      await tester.pumpAndSettle();

      expect(repo.updated?['category_id'], 10);
      expect(repo.updated?['is_verified'], isTrue);
      expect(
        find.text('Cần kiểm tra danh mục (tin cậy AI 42%).'),
        findsNothing,
      );
    },
  );

  testWidgets('a guessed transfer is confirmed without a category', (
    tester,
  ) async {
    final now = DateTime.now();
    final repo = _ReviewRepo(
      Transaction(
        id: 43,
        userId: 'user-1',
        accountId: 1,
        confidenceScore: 0,
        amount: 2000000,
        transactionType: 'transfer',
        rawDescription: 'Chuyen tien',
        transactionDate: now,
        createdAt: now,
        isVerified: false,
        externalRef: 'sepay:92707',
      ),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: TransactionDetailScreen(transactionId: 43, repository: repo),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('Đúng, xác nhận chuyển tiền'));
    await tester.pumpAndSettle();

    expect(repo.updated, {'is_verified': true});
    expect(find.text('Đúng, xác nhận chuyển tiền'), findsNothing);
  });
}
