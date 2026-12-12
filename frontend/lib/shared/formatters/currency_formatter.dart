/// Preserve the sign and leading zeroes when grouping a digit string.
String groupVndDigits(String digits) => digits.replaceAllMapped(
  RegExp(r'(\d{1,3})(?=(\d{3})+(?!\d))'),
  (match) => '${match[1]}.',
);

String formatVnd(num amount, {String suffix = ' ₫'}) =>
    '${groupVndDigits(amount.abs().toStringAsFixed(0))}$suffix';
