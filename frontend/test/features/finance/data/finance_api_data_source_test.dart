import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/core/network/backend_client.dart';
import 'package:project_one/features/finance/data/datasources/finance_remote_data_source.dart';
import 'package:project_one/features/finance/domain/entities/account.dart';

class StubApi extends BackendClient {
  List<Map<String, dynamic>> accounts = [
    {'id': 1, 'name': 'Cash'},
  ];
  final calls = <Map<String, dynamic>>[];
  @override
  Future<dynamic> request(
    String method,
    String path, {
    Map<String, dynamic>? body,
    List<int>? bytes,
    String contentType = 'application/json',
  }) async {
    calls.add({'method': method, 'path': path, 'body': body});
    if (method != 'GET') return null;
    if (path == '/accounts') {
      return accounts;
    }
    final row = {
      'id': 1,
      'user_id': 'user',
      'amount': '45000.25',
      'transaction_type': 'expense',
      'account_id': 1,
      'category_id': 2,
      'categories': {'name': 'Food'},
      'transaction_date': '2026-10-03T00:00:00Z',
      'created_at': '2026-10-03T00:00:00Z',
    };
    if (path.contains('offset=0')) {
      return {
        'items': [row],
        'total': 2,
      };
    }
    return {
      'items': [
        {...row, 'id': 2},
      ],
      'total': 2,
    };
  }
}

void main() {
  test('wallets carry their type and bank link state', () async {
    final api = StubApi()
      ..accounts = [
        {'id': 1, 'name': 'A', 'account_type': 'cash', 'is_linked': false},
        {'id': 2, 'name': 'B', 'account_type': 'bank', 'is_linked': true},
        {'id': 3, 'name': 'C', 'account_type': 'bank', 'is_linked': false},
      ];
    final wallets = await FinanceRemoteDataSource(api: api).getAccounts();
    expect(wallets.map((w) => w.isCash), [true, false, false]);
    expect(wallets.map((w) => w.isBank), [false, true, true]);
    expect(wallets.map((w) => w.isLinked), [false, true, false]);
  });

  test(
    'a wallet without type or link fields is neither cash nor bank',
    () async {
      final wallet = (await FinanceRemoteDataSource(
        api: StubApi(),
      ).getAccounts()).single;
      expect(wallet.isCash, isFalse);
      expect(wallet.isBank, isFalse);
      expect(wallet.isLinked, isFalse);
    },
  );

  test('list consumes paginated API and parses exact money strings', () async {
    final api = StubApi();
    final source = FinanceRemoteDataSource(api: api);
    final rows = await source.getTransactions();
    expect(rows.map((row) => row.id), [1, 2]);
    expect(rows.first.amount, 45000.25);
    expect(rows.first.categoryName, 'Food');
    expect(api.calls.last['path'], '/transactions?limit=100&offset=1');
  });

  test('create sends Decimal string, wallet and UTC date to backend', () async {
    final api = StubApi();
    final source = FinanceRemoteDataSource(api: api);
    await source.addTransaction(
      amount: 45000.25,
      transactionType: 'expense',
      description: 'Cà phê',
      accountId: 1,
      categoryId: 2,
      transactionDate: DateTime.utc(2026, 10, 3),
    );
    expect(api.calls.single['method'], 'POST');
    expect(api.calls.single['path'], '/transactions');
    final body = api.calls.single['body'] as Map<String, dynamic>;
    expect(body['amount'], '45000.25');
    expect(body['account_id'], 1);
    expect(body['transaction_date'], endsWith('Z'));
    expect(body.containsKey('user_id'), isFalse);
  });

  test('an entry that names no wallet goes to the cash wallet', () async {
    final api = StubApi()
      ..accounts = [
        {'id': 1, 'name': 'B', 'account_type': 'bank', 'is_linked': true},
        {'id': 2, 'name': 'A', 'account_type': 'cash', 'is_linked': false},
      ];
    await FinanceRemoteDataSource(api: api).addTransaction(
      amount: 50000,
      transactionType: 'expense',
      description: 'Phở',
    );
    expect((api.calls.last['body'] as Map)['account_id'], 2);
  });

  test('an entry is refused when only a linked wallet exists', () async {
    final api = StubApi()
      ..accounts = [
        {'id': 1, 'name': 'B', 'account_type': 'bank', 'is_linked': true},
      ];
    await expectLater(
      FinanceRemoteDataSource(api: api).addTransaction(
        amount: 50000,
        transactionType: 'expense',
        description: 'Phở',
      ),
      throwsA(
        isA<FinanceApiException>().having(
          (error) => '$error',
          'message',
          contains(noManualEntryWalletMessage),
        ),
      ),
    );
    expect(api.calls.map((call) => call['method']), ['GET']);
  });

  test('patch forwards explicit null; delete uses backend endpoint', () async {
    final api = StubApi();
    final source = FinanceRemoteDataSource(api: api);
    await source.updateTransaction(7, {'category_id': null});
    await source.deleteTransaction(7);
    expect(api.calls.first, {
      'method': 'PATCH',
      'path': '/transactions/7',
      'body': {'category_id': null},
    });
    expect(api.calls.last['method'], 'DELETE');
    expect(api.calls.last['path'], '/transactions/7');
  });
}
