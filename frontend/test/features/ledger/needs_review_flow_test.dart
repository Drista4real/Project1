import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/core/network/backend_client.dart';
import 'package:project_one/features/bank_links/linked_bank_accounts_repository.dart';
import 'package:project_one/features/finance/domain/entities/account.dart';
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
  Future<List<Account>> getAccounts() async => const [
    Account(id: 1, name: 'VietinBank', accountType: 'bank', isLinked: true),
    Account(id: 2, name: 'Ví Tiền mặt', accountType: 'cash'),
    Account(id: 3, name: 'VCB', accountType: 'bank', isLinked: true),
  ];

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

  @override
  Future<void> switchBankTransactionType(
    int id, {
    required String targetType,
    int? categoryId,
  }) async {
    updated = {'target_type': targetType, 'category_id': categoryId};
    tx = Transaction(
      id: tx.id,
      userId: tx.userId,
      accountId: tx.accountId,
      toAccountId: targetType == 'transfer' ? 2 : null,
      categoryId: categoryId,
      categoryName: targetType == 'expense' ? 'Ăn uống & Đi chợ' : null,
      amount: tx.amount,
      transactionType: targetType,
      rawDescription: tx.rawDescription,
      transactionDate: tx.transactionDate,
      createdAt: tx.createdAt,
      isVerified: true,
      externalRef: tx.externalRef,
    );
  }
}

class _FakeDiscrepancyBackend extends BackendClient {
  bool reconciled = false;
  String? lastRequestId;

  @override
  Future<dynamic> request(
    String method,
    String path, {
    Map<String, dynamic>? body,
    List<int>? bytes,
    String contentType = 'application/json',
  }) async {
    if (method == 'GET' && path == '/linked-bank-accounts/discrepancies') {
      if (reconciled) return <Map<String, dynamic>>[];
      return [
        {
          'id': 1,
          'account_id': 101,
          'bank_code': 'VietinBank',
          'account_number': '102870123456',
          'verified_at': '2027-01-01T00:00:00Z',
          'discrepancy_amount': '-50000',
        },
      ];
    }
    if (method == 'POST' && path == '/linked-bank-accounts/1/reconcile') {
      reconciled = true;
      lastRequestId = body?['request_id'] as String?;
      return {
        'id': 1,
        'account_id': 101,
        'bank_code': 'VietinBank',
        'account_number': '102870123456',
        'verified_at': '2027-01-01T00:00:00Z',
        'discrepancy_amount': '0',
      };
    }
    throw UnimplementedError('$method $path');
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

  testWidgets('switches bank transaction type twice and reconciles discrepancy', (
    tester,
  ) async {
    await tester.binding.setSurfaceSize(const Size(600, 1500));
    addTearDown(() => tester.binding.setSurfaceSize(null));

    final now = DateTime.now();
    final repo = _ReviewRepo(
      Transaction(
        id: 44,
        userId: 'user-1',
        accountId: 1,
        categoryId: 10,
        categoryName: 'Ăn uống & Đi chợ',
        amount: 500000,
        transactionType: 'expense',
        rawDescription: 'RUT ATM',
        transactionDate: now,
        createdAt: now,
        isVerified: true,
        externalRef: 'sepay:44',
      ),
    );
    final discrepancyBackend = _FakeDiscrepancyBackend();
    final bankLinksRepo = LinkedBankAccountsRepository(api: discrepancyBackend);

    await tester.pumpWidget(
      MaterialApp(
        home: LedgerScreen(repository: repo, bankLinksRepository: bankLinksRepo),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Chênh lệch chưa rõ'), findsOneWidget);
    await tester.tap(find.text('Bổ sung giao dịch'));
    await tester.pumpAndSettle();
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Mô tả giao dịch'),
      'Phí SMS bị thiếu',
    );
    await tester.tap(find.text('Lưu bổ sung'));
    await tester.pumpAndSettle();
    expect(find.text('Chênh lệch chưa rõ'), findsNothing);
    expect(discrepancyBackend.lastRequestId, isNotNull);
    expect(discrepancyBackend.lastRequestId, isNotEmpty);

    await tester.tap(find.text('RUT ATM').first);
    await tester.pumpAndSettle();

    await tester.tap(find.text('Đổi thành chuyển ví'));
    await tester.pumpAndSettle();
    expect(repo.updated?['target_type'], 'transfer');

    await tester.tap(find.text('Đổi thành chi tiêu'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Ăn uống & Đi chợ'));
    await tester.pumpAndSettle();
    expect(repo.updated?['target_type'], 'expense');
    expect(repo.updated?['category_id'], 10);
  });

  testWidgets('hides switch button for bank-to-bank transfers and cash deposits', (
    tester,
  ) async {
    final now = DateTime.now();
    final bankToBank = _ReviewRepo(
      Transaction(
        id: 50,
        userId: 'user-1',
        accountId: 1,
        toAccountId: 3,
        amount: 500000,
        transactionType: 'transfer',
        rawDescription: 'Chuyen noi bo',
        transactionDate: now,
        createdAt: now,
        isVerified: true,
        externalRef: 'sepay:50',
        counterpartRef: 'sepay:99',
      ),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: TransactionDetailScreen(transactionId: 50, repository: bankToBank),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Đổi thành chi tiêu'), findsNothing);
    expect(find.text('Đổi thành chuyển ví'), findsNothing);

    final cashDeposit = _ReviewRepo(
      Transaction(
        id: 51,
        userId: 'user-1',
        accountId: 2,
        toAccountId: 1,
        amount: 300000,
        transactionType: 'transfer',
        rawDescription: 'NOP TIEN MAT',
        transactionDate: now,
        createdAt: now,
        isVerified: true,
        externalRef: 'sepay:51',
      ),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: TransactionDetailScreen(
          key: UniqueKey(),
          transactionId: 51,
          repository: cashDeposit,
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Đổi thành chi tiêu'), findsNothing);
    expect(find.text('Đổi thành chuyển ví'), findsNothing);
  });
}
