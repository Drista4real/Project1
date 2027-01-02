import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/ai/models/transaction_draft.dart';
import 'package:project_one/features/finance/domain/entities/account.dart';
import 'package:project_one/features/finance/domain/entities/category.dart';

TransactionDraft draft({
  String text = 'bún bò 65k',
  String? category = 'Ăn uống',
}) => TransactionDraft(
  text: text,
  normalizedText: text,
  amount: 65000,
  type: 'expense',
  category: category,
  confidence: 0.9,
  source: 'LOCAL',
);

void main() {
  test('review restores common phrases and preserves names, tags and time', () {
    final result = ReviewTransaction.fromDraft(
      1,
      draft(text: 'An trua 65k, ca phe ở Highland 12h30 #cat toc'),
      [],
      [],
    );
    expect(result.description, 'Ăn trưa 65K, cà phê ở Highland 12h30 #cat toc');
  });

  test('review leaves unknown descriptions and accented words alone', () {
    final result = ReviewTransaction.fromDraft(
      1,
      draft(text: 'Tóc Tiên 200.000đ, Bobcat toc 20kg'),
      [],
      [],
    );
    expect(result.description, 'Tóc Tiên 200.000đ, Bobcat toc 20kg');
  });
  const cash = Account(id: 1, name: 'Tiền mặt', accountType: 'cash');
  const bank = Account(id: 2, name: 'Vietcombank', accountType: 'bank');
  test('a named wallet still spends from the cash wallet', () {
    final result = ReviewTransaction.fromDraft(1, draft(text: 'cơm 30k momo'), [
      cash,
      const Account(id: 4, name: 'Ví MoMo'),
    ], []);
    expect(result.accountId, 1);
  });
  test('without any wallet the draft cannot be saved', () {
    final result = ReviewTransaction.fromDraft(
      1,
      draft(text: 'cơm 30k momo'),
      [],
      [],
    );
    expect(result.accountId, isNull);
    expect(result.canSave, isFalse);
  });
  test(
    'unique broader category maps to the actual user category and envelope',
    () {
      final result = ReviewTransaction.fromDraft(
        1,
        draft(),
        [cash],
        [const Category(id: 3, name: 'Ăn uống gia đình', pillar: 'needs')],
      );
      expect(result.categoryId, 3);
      expect(result.accountId, 1);
    },
  );
  test('ambiguous categories remain unselected', () {
    final result = ReviewTransaction.fromDraft(
      1,
      draft(),
      [cash],
      [
        const Category(id: 3, name: 'Ăn uống gia đình'),
        const Category(id: 4, name: 'Ăn uống công sở'),
      ],
    );
    expect(result.categoryId, isNull);
  });
  test('a draft uses the cash wallet even when a bank wallet is older', () {
    final result = ReviewTransaction.fromDraft(1, draft(), const [
      Account(id: 1, name: 'VietinBank', accountType: 'bank', isLinked: true),
      Account(id: 2, name: 'Tiền mặt', accountType: 'cash'),
    ], []);
    expect(result.accountId, 2);
  });
  test('a draft cannot be saved when only a linked wallet exists', () {
    final result = ReviewTransaction.fromDraft(1, draft(), const [
      Account(id: 1, name: 'VietinBank', accountType: 'bank', isLinked: true),
    ], []);
    expect(result.accountId, isNull);
    expect(result.canSave, isFalse);
  });
  test('a typed bank payment goes to the cash wallet too', () {
    final result = ReviewTransaction.fromDraft(
      1,
      draft(text: 'trà sữa 35k chuyển khoản'),
      [cash, bank, const Account(id: 5, name: 'MB')],
      [],
    );
    expect(result.accountId, 1);
  });
  test('the transaction time is preserved', () {
    final result = ReviewTransaction.fromDraft(
      1,
      draft(text: 'trà sữa 35k Vietcombank lúc 12h30'),
      [cash, bank],
      [],
    );
    expect(result.accountId, 1);
    expect(result.date.hour, 12);
    expect(result.date.minute, 30);
  });
}
