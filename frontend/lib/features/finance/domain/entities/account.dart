/// Shown when no wallet may take a manual entry.
const noManualEntryWalletMessage = 'Chưa có ví tiền mặt để ghi khoản nhập tay.';

class Account {
  final int id;
  final String name;

  /// The wallet type the backend stores, such as `cash` or `bank`.
  final String? accountType;

  /// Whether a bank feed is switched on for this wallet.
  final bool isLinked;

  const Account({
    required this.id,
    required this.name,
    this.accountType,
    this.isLinked = false,
  });

  bool get isCash => accountType == 'cash';
  bool get isBank => accountType == 'bank';
}

extension ManualEntryWallet on Iterable<Account> {
  /// The wallet that takes entries the user types, speaks or scans.
  ///
  /// The oldest cash wallet, else the oldest wallet without a bank feed. Null
  /// when only linked wallets remain: the feed already records their payments,
  /// so a manual entry there would count twice.
  Account? get manualEntryWallet {
    Account? oldest(Iterable<Account> wallets) =>
        wallets.isEmpty ? null : wallets.reduce((a, b) => a.id <= b.id ? a : b);
    return oldest(where((wallet) => wallet.isCash)) ??
        oldest(where((wallet) => !wallet.isLinked));
  }
}
