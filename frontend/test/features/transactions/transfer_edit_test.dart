import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/finance/domain/entities/account.dart';
import 'package:project_one/features/finance/domain/entities/transaction.dart';
import 'package:project_one/features/transactions/screens/transaction_detail_screen.dart';
import '../../helpers/fake_finance_repository.dart';

class _Transfers extends FakeFinanceRepository {
  bool offline = true;

  @override
  Future<List<Account>> getAccounts() async => const [
    Account(id: 1, name: 'Cash'),
    Account(id: 2, name: 'Bank'),
  ];

  @override
  Future<Transaction> getTransaction(int id) async {
    if (offline) throw StateError('offline');
    return Transaction(
      id: id,
      userId: 'test',
      accountId: 1,
      toAccountId: 2,
      amount: 30,
      transactionType: 'transfer',
      rawDescription: 'Move',
      transactionDate: DateTime(2026, 9, 1),
      createdAt: DateTime(2026, 9, 1),
    );
  }
}

void main() {
  testWidgets(
    'retry transfer details, reject same wallet, then save both wallet IDs',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(600, 1500));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      final repo = _Transfers();
      await tester.pumpWidget(
        MaterialApp(
          home: TransactionDetailScreen(transactionId: 8, repository: repo),
        ),
      );
      await tester.pumpAndSettle();
      repo.offline = false;
      Future<void> tap(String label) async {
        await tester.tap(find.text(label).last);
        await tester.pumpAndSettle();
      }

      await tap('Thử lại');
      await tap('Sửa giao dịch');
      expect(find.text('Chuyển tiền giữa các ví'), findsOneWidget);
      await tap('Bank');
      await tap('Cash');
      await tap('Lưu giao dịch');
      expect(find.text('Ví nhận phải khác ví chuyển'), findsOneWidget);
      expect(repo.updated, isNull);
      await tap('Cash');
      await tap('Bank');
      await tap('Lưu giao dịch');
      expect(repo.updated?['account_id'], 1);
      expect(repo.updated?['to_account_id'], 2);
      expect(repo.updated?['category_id'], isNull);
    },
  );
}
