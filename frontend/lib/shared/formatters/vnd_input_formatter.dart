import 'package:flutter/services.dart';
import 'package:project_one/shared/formatters/currency_formatter.dart';

/// Read amounts typed in either the plan setup or envelope forms.
int? parseVndInput(String text) =>
    int.tryParse(text.replaceAll(RegExp(r'[.\s₫]'), ''));

String formatVndInput(num amount) => formatVnd(amount, suffix: '');

/// Limit the raw digits before grouping them for display.
List<TextInputFormatter> vndInputFormatters() => [
  FilteringTextInputFormatter.digitsOnly,
  LengthLimitingTextInputFormatter(13),
  VndInputFormatter(),
];

/// Groups the digits of a typed VND amount as `1.000.000`.
class VndInputFormatter extends TextInputFormatter {
  @override
  TextEditingValue formatEditUpdate(
    TextEditingValue oldValue,
    TextEditingValue newValue,
  ) {
    if (newValue.text.isEmpty) return newValue;
    final text = groupVndDigits(newValue.text);
    final before = newValue.selection.baseOffset.clamp(0, newValue.text.length);
    var digits = 0, offset = 0;
    while (offset < text.length && digits < before) {
      if (text[offset] != '.') digits++;
      offset++;
    }
    return TextEditingValue(
      text: text,
      selection: TextSelection.collapsed(offset: offset),
    );
  }
}
