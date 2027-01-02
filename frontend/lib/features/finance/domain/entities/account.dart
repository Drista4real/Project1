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
