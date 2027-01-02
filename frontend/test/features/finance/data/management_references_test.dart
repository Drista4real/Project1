import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/core/network/backend_client.dart';
import 'package:project_one/features/finance/data/repositories/management_repository.dart';

class _Api extends BackendClient {
  @override
  Future<dynamic> request(
    String method,
    String path, {
    Map<String, dynamic>? body,
    List<int>? bytes,
    String contentType = 'application/json',
  }) async => path == '/accounts'
      ? [
          {'id': 1, 'is_linked': true},
          {'id': 2, 'is_linked': false},
        ]
      : {
          'items': [
            {'id': 1, 'name': 'Bank'},
            {'id': 2, 'name': 'Cash'},
            {'id': 3, 'name': 'Closed', 'is_archived': true},
          ],
          'total': 3,
        };
}

void main() {
  test('wallet options say which wallets have a bank feed', () async {
    final wallets = await BackendManagementRepository(
      client: _Api(),
    ).references('accounts');
    expect(
      {for (final wallet in wallets) wallet['id']: wallet['is_linked']},
      {1: true, 2: false, 3: false},
    );
  });
}
