import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/ai/services/receipt_input.dart';

import 'ai_quick_input_screen_test.dart' as fx;

void main() {
  testWidgets(
    'TV4 UI05-10 cancelling the picker retains text and both drafts',
    (tester) async {
      final api = fx.FakeInput();
      final finance = fx.SavingRepository();
      await fx.open(tester, finance, api: api, receipt: fx.FakeReceipt());
      await fx.analyze(tester);
      final field = find.byKey(const ValueKey('aiInputText'));
      final text = tester.widget<TextField>(field).controller!.text;
      expect(text, isNotEmpty);
      expect(find.text('2 giao dịch'), findsOneWidget);
      await tester.ensureVisible(find.byKey(const ValueKey('aiReceiptButton')));
      await tester.pumpAndSettle();
      await fx.chooseExistingReceipt(tester);
      await tester.pumpAndSettle();
      expect(tester.widget<TextField>(field).controller!.text, text);
      expect(find.text('2 giao dịch'), findsOneWidget);
      expect(api.receipt, isNull);
      expect(api.textCalls, 1);
      expect(finance.saved, isEmpty);
    },
  );

  testWidgets(
    'TV4 UI05-09 receipt error then successful retry stays a preview',
    (tester) async {
      final api = fx.FakeInput()
        ..receiptError = Exception('Lỗi đọc hóa đơn TV4');
      final picker = fx.FakeReceipt()
        ..image = ReceiptImage(
          bytes: Uint8List.fromList([1]),
          mimeType: 'image/png',
        );
      final finance = fx.SavingRepository();
      await fx.open(tester, finance, api: api, receipt: picker);
      await fx.chooseExistingReceipt(tester);
      await tester.pumpAndSettle();
      expect(find.textContaining('Lỗi đọc hóa đơn TV4'), findsOneWidget);
      expect(finance.saved, isEmpty);
      api.receiptError = null;
      api.receipt = null;
      await fx.chooseExistingReceipt(tester);
      await tester.pumpAndSettle();
      expect(api.receipt, same(picker.image));
      expect(find.textContaining('Lỗi đọc hóa đơn TV4'), findsNothing);
      expect(find.text('1 giao dịch'), findsOneWidget);
      expect(finance.saved, isEmpty);
    },
  );

  testWidgets(
    'TV4 UI05-03 UI05-04 only confirmation writes the changed amount',
    (tester) async {
      final finance = fx.SavingRepository();
      await fx.open(tester, finance, api: fx.FakeInput()..single = true);
      await fx.analyze(tester);
      if (find.byKey(const ValueKey('draftAmount')).evaluate().isEmpty) {
        final edit = find.byTooltip('Sửa giao dịch').first;
        await tester.scrollUntilVisible(
          edit,
          150,
          scrollable: find.byType(Scrollable).first,
        );
        await Scrollable.ensureVisible(tester.element(edit), alignment: 0.5);
        await tester.pumpAndSettle();
        await tester.tap(edit.hitTestable());
      }
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const ValueKey('draftAmount')),
        '60000',
      );
      final apply = find.text('Áp dụng thay đổi');
      await tester.ensureVisible(apply);
      await tester.tap(apply);
      await tester.pumpAndSettle();
      expect(finance.saved, isEmpty);
      await fx.save(tester);
      expect(finance.saved.single['amount'], 60000);
      expect(finance.saved.single['type'], 'expense');
    },
  );

  testWidgets('TV4 UI05-01 whitespace sends no request and writes nothing', (
    tester,
  ) async {
    final api = fx.FakeInput();
    final finance = fx.SavingRepository();
    await fx.open(tester, finance, api: api);
    await tester.enterText(find.byKey(const ValueKey('aiInputText')), '   ');
    await tester.pumpAndSettle();
    final button = find.byKey(const ValueKey('aiAnalyzeButton'));
    expect(tester.widget<FilledButton>(button).onPressed, isNull);
    expect(api.textCalls, 0);
    expect(finance.saved, isEmpty);
  });
}
