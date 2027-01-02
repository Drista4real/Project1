import 'package:project_one/core/network/backend_client.dart';

class LinkedBankAccountItem {
  const LinkedBankAccountItem({
    required this.id,
    required this.accountId,
    required this.bankCode,
    required this.accountNumber,
    this.accountName,
    this.provider = 'sepay',
    this.isActive = true,
    this.isVerified = false,
    this.verificationCode = '',
  });

  final int id;
  final int accountId;
  final String bankCode;
  final String accountNumber;
  final String? accountName;
  final String provider;
  final bool isActive;

  /// Transactions are recorded only after the owner proves control of the bank
  /// account by sending [verificationCode] in an outgoing transfer.
  final bool isVerified;
  final String verificationCode;

  factory LinkedBankAccountItem.fromJson(Map<String, dynamic> json) {
    return LinkedBankAccountItem(
      id: json['id'] as int,
      accountId: json['account_id'] as int,
      bankCode: json['bank_code'] as String? ?? '',
      accountNumber: json['account_number'] as String? ?? '',
      accountName: json['account_name'] as String?,
      provider: json['provider'] as String? ?? 'sepay',
      isActive: json['is_active'] as bool? ?? true,
      isVerified: json['verified_at'] != null,
      verificationCode: json['verification_code'] as String? ?? '',
    );
  }
}

class LinkedBankAccountsRepository {
  LinkedBankAccountsRepository({BackendClient? api})
    : api = api ?? BackendClient();

  final BackendClient api;

  Future<List<LinkedBankAccountItem>> list() async {
    final rows =
        await api.request('GET', '/linked-bank-accounts') as List<dynamic>;
    return rows
        .map(
          (row) => LinkedBankAccountItem.fromJson(row as Map<String, dynamic>),
        )
        .toList();
  }

  Future<LinkedBankAccountItem> create({
    required int accountId,
    required String bankCode,
    required String accountNumber,
    String? accountName,
  }) async {
    final data =
        await api.request(
              'POST',
              '/linked-bank-accounts',
              body: {
                'account_id': accountId,
                'bank_code': bankCode.trim(),
                'account_number': accountNumber.trim(),
                if (accountName != null && accountName.trim().isNotEmpty)
                  'account_name': accountName.trim(),
              },
            )
            as Map<String, dynamic>;
    return LinkedBankAccountItem.fromJson(data);
  }

  Future<LinkedBankAccountItem> update(
    int id, {
    bool? isActive,
    int? accountId,
    String? accountName,
  }) async {
    final body = <String, dynamic>{
      'is_active': ?isActive,
      'account_id': ?accountId,
      if (accountName != null) 'account_name': accountName.trim(),
    };
    final data =
        await api.request('PATCH', '/linked-bank-accounts/$id', body: body)
            as Map<String, dynamic>;
    return LinkedBankAccountItem.fromJson(data);
  }

  Future<void> delete(int id) async {
    await api.request('DELETE', '/linked-bank-accounts/$id');
  }
}
