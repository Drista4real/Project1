import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/finance/domain/entities/account.dart';

Account wallet(int id, String? type, {bool linked = false}) =>
    Account(id: id, name: 'W$id', accountType: type, isLinked: linked);

void main() {
  test('the cash wallet wins over older wallets', () {
    final wallets = [wallet(1, 'bank', linked: true), wallet(2, 'cash')];
    expect(wallets.manualEntryWallet?.id, 2);
  });

  test('the oldest cash wallet wins whatever the list order', () {
    final wallets = [wallet(9, 'cash'), wallet(4, 'cash'), wallet(1, 'bank')];
    expect(wallets.manualEntryWallet?.id, 4);
  });

  test('without cash the oldest wallet that has no bank feed is used', () {
    final wallets = [
      wallet(1, 'bank', linked: true),
      wallet(5, 'e_wallet'),
      wallet(3, 'bank'),
    ];
    expect(wallets.manualEntryWallet?.id, 3);
  });

  test('a linked wallet never takes manual entries', () {
    expect([wallet(1, 'bank', linked: true)].manualEntryWallet, isNull);
    expect(<Account>[].manualEntryWallet, isNull);
  });
}
