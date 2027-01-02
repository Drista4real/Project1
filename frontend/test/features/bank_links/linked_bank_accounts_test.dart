import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/core/network/backend_client.dart';
import 'package:project_one/features/bank_links/linked_bank_accounts_repository.dart';
import 'package:project_one/features/bank_links/screens/linked_bank_accounts_screen.dart';
import 'package:project_one/features/finance/domain/entities/account.dart';
import '../../helpers/fake_finance_repository.dart';

class _FakeBackendClient extends BackendClient {
  final List<Map<String, dynamic>> rows = [];
  int _nextId = 1;
  bool failNext = false;

  @override
  Future<dynamic> request(
    String method,
    String path, {
    Map<String, dynamic>? body,
    List<int>? bytes,
    String contentType = 'application/json',
  }) async {
    if (failNext) {
      failNext = false;
      throw StateError('network error');
    }
    if (method == 'GET' && path == '/linked-bank-accounts') {
      return List<Map<String, dynamic>>.from(rows);
    }
    if (method == 'POST' && path == '/linked-bank-accounts') {
      final created = <String, dynamic>{
        'id': _nextId++,
        'account_id': body!['account_id'],
        'bank_code': body['bank_code'],
        'account_number': body['account_number'],
        'account_name': body['account_name'],
        'provider': 'sepay',
        'is_active': true,
        'verification_code': 'KKB0A1B2C3D4',
        'verified_at': null,
      };
      rows.add(created);
      return created;
    }
    if (method == 'PATCH' && path.startsWith('/linked-bank-accounts/')) {
      final id = int.parse(path.split('/').last);
      final row = rows.firstWhere((r) => r['id'] == id);
      row.addAll(body ?? const {});
      return Map<String, dynamic>.from(row);
    }
    if (method == 'DELETE' && path.startsWith('/linked-bank-accounts/')) {
      final id = int.parse(path.split('/').last);
      rows.removeWhere((r) => r['id'] == id);
      return null;
    }
    throw UnimplementedError('$method $path');
  }
}

class _FakeAccountsRepo extends FakeFinanceRepository {
  _FakeAccountsRepo(this._accounts);
  final List<Account> _accounts;

  @override
  Future<List<Account>> getAccounts() async => _accounts;
}

void main() {
  test('LinkedBankAccountsRepository supports full CRUD', () async {
    final client = _FakeBackendClient();
    final repo = LinkedBankAccountsRepository(api: client);

    final created = await repo.create(
      accountId: 10,
      bankCode: 'VietinBank',
      accountNumber: '102870123456',
      accountName: 'TK test',
    );
    expect(created.bankCode, 'VietinBank');
    expect(created.accountName, 'TK test');
    expect(created.isActive, isTrue);
    expect(created.isVerified, isFalse);
    expect(created.verificationCode, 'KKB0A1B2C3D4');

    final listed = await repo.list();
    expect(listed, hasLength(1));

    final updated = await repo.update(
      created.id,
      isActive: false,
      accountId: 11,
      accountName: 'TK mới',
    );
    expect(updated.isActive, isFalse);
    expect(updated.accountId, 11);
    expect(updated.accountName, 'TK mới');

    await repo.delete(created.id);
    expect(await repo.list(), isEmpty);
  });

  testWidgets(
    'LinkedBankAccountsScreen handles error retry, add, toggle, and delete',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(600, 1200));
      addTearDown(() => tester.binding.setSurfaceSize(null));

      final client = _FakeBackendClient()..failNext = true;
      final repo = LinkedBankAccountsRepository(api: client);
      final financeRepo = _FakeAccountsRepo(const [
        Account(id: 1, name: 'Ví Tiền mặt', accountType: 'cash'),
        Account(id: 2, name: 'Ví VietinBank', accountType: 'bank'),
      ]);

      await tester.pumpWidget(
        MaterialApp(
          home: LinkedBankAccountsScreen(
            repository: repo,
            financeRepository: financeRepo,
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Error state and retry -> empty state
      expect(find.text('Thử lại'), findsOneWidget);
      expect(find.text('Liên kết tài khoản'), findsNothing);
      await tester.tap(find.text('Thử lại'));
      await tester.pumpAndSettle();
      expect(
        find.text('Chưa có tài khoản ngân hàng nào được liên kết.'),
        findsOneWidget,
      );

      // Open add sheet and validate short account number
      await tester.tap(find.text('Liên kết tài khoản'));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Số tài khoản'),
        '12',
      );
      await tester.tap(find.text('Lưu liên kết'));
      await tester.pumpAndSettle();
      expect(
        find.text('Nhập số tài khoản hợp lệ (tối thiểu 4 ký tự)'),
        findsOneWidget,
      );

      // Fill valid account number and name, save
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Số tài khoản'),
        '102870123456',
      );
      await tester.enterText(
        find.widgetWithText(TextFormField, 'Tên gợi nhớ (không bắt buộc)'),
        'Chi tiêu',
      );
      await tester.tap(find.text('Lưu liên kết'));
      await tester.pumpAndSettle();

      expect(find.text('VietinBank • Chi tiêu'), findsOneWidget);
      expect(find.text('STK: •••• 3456'), findsOneWidget);
      expect(find.text('102870123456'), findsNothing);
      expect(
        find.textContaining('Ví VietinBank • Chờ xác minh'),
        findsOneWidget,
      );
      expect(find.text('Mã xác minh: KKB0A1B2C3D4'), findsOneWidget);
      expect(
        find.text('Lưu ý: Chuyển tiền VÀO tài khoản này sẽ không xác minh được.'),
        findsOneWidget,
      );
      await tester.tap(find.text('Sao chép'));
      await tester.pumpAndSettle();

      // The webhook verified the account; pull to refresh shows it.
      client.rows.single['verified_at'] = '2027-01-02T00:00:00Z';
      client.rows.single['last_accumulated_at'] = '2027-01-02T10:00:00Z';
      await tester.fling(find.byType(ListView), const Offset(0, 400), 1000);
      await tester.pumpAndSettle();
      expect(find.textContaining('Ví VietinBank • Đã liên kết'), findsOneWidget);
      expect(find.textContaining('Cập nhật lúc'), findsOneWidget);
      expect(find.textContaining('Mã xác minh'), findsNothing);

      // Toggle off
      await tester.tap(find.byType(Switch));
      await tester.pumpAndSettle();
      expect(find.textContaining('Tạm tắt'), findsOneWidget);

      // Delete link with confirmation
      await tester.tap(find.byTooltip('Xóa liên kết'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Xóa liên kết'));
      await tester.pumpAndSettle();
      expect(
        find.text('Chưa có tài khoản ngân hàng nào được liên kết.'),
        findsOneWidget,
      );
    },
  );

  testWidgets('linking never preselects the cash wallet', (tester) async {
    await tester.binding.setSurfaceSize(const Size(600, 1200));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final repo = LinkedBankAccountsRepository(api: _FakeBackendClient());
    await tester.pumpWidget(
      MaterialApp(
        home: LinkedBankAccountsScreen(
          repository: repo,
          financeRepository: _FakeAccountsRepo(const [
            Account(id: 1, name: 'Ví Tiền mặt', accountType: 'cash'),
          ]),
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.text('Liên kết tài khoản'));
    await tester.pumpAndSettle();
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Số tài khoản'),
      '102870123456',
    );
    await tester.tap(find.text('Lưu liên kết'));
    await tester.pumpAndSettle();
    expect(find.text('Vui lòng chọn ví nhận giao dịch'), findsOneWidget);
    expect(await repo.list(), isEmpty);
  });

  testWidgets('LinkedBankAccountsScreen warns when no wallets exist', (
    tester,
  ) async {
    final repo = LinkedBankAccountsRepository(api: _FakeBackendClient());
    final financeRepo = _FakeAccountsRepo(const []);

    await tester.pumpWidget(
      MaterialApp(
        home: LinkedBankAccountsScreen(
          repository: repo,
          financeRepository: financeRepo,
        ),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('Liên kết tài khoản'));
    await tester.pumpAndSettle();
    expect(find.text('Bạn chưa có ví nào để liên kết.'), findsOneWidget);
  });
}
