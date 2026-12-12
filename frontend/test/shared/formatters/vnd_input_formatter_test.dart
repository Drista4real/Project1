import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/shared/formatters/currency_formatter.dart';
import 'package:project_one/shared/formatters/vnd_input_formatter.dart';

TextEditingValue editAmount(String text, {int? caret}) {
  var value = TextEditingValue(
    text: text,
    selection: TextSelection.collapsed(offset: caret ?? text.length),
  );
  for (final formatter in vndInputFormatters()) {
    value = formatter.formatEditUpdate(TextEditingValue.empty, value);
  }
  return value;
}

void main() {
  test(
    'amounts keep their sign in text and use the expected display suffix',
    () {
      expect(groupVndDigits('-1234567'), '-1.234.567');
      expect(formatVnd(-1234567), '1.234.567 ₫');
      expect(formatVnd(-1234567, suffix: '₫'), '1.234.567₫');
      expect(formatVndInput(1234567), '1.234.567');
    },
  );

  test('the amount parser distinguishes missing, invalid and zero values', () {
    expect(parseVndInput(''), isNull);
    expect(parseVndInput('abc'), isNull);
    expect(parseVndInput('0'), 0);
    expect(parseVndInput(' 1.234.567 ₫ '), 1234567);
  });

  test('pasted amounts are limited to 13 digits before grouping', () {
    final value = editAmount('1.234.567.890.1234 ₫');
    expect(value.text, '1.234.567.890.123');
    expect(value.selection.baseOffset, value.text.length);
    expect(parseVndInput(value.text), 1234567890123);
  });

  test('regrouping keeps the caret after the same number of digits', () {
    final value = editAmount('12.345.678', caret: 5);
    expect(value.text, '12.345.678');
    expect(value.selection.baseOffset, 5);
    expect(editAmount('0001').text, '0.001');
    expect(editAmount('').text, isEmpty);
  });
}
