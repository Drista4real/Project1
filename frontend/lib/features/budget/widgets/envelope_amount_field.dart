import 'package:flutter/material.dart';
import 'package:project_one/shared/formatters/vnd_input_formatter.dart';
import 'envelope_sheet_frame.dart';

class EnvelopeAmountField extends StatelessWidget {
  const EnvelopeAmountField({
    super.key,
    required this.controller,
    this.optional = false,
    this.enabled = true,
    this.fieldKey = 'envelope-limit',
    this.helperText,
  });
  final TextEditingController controller;
  final bool optional, enabled;
  final String fieldKey;
  final String? helperText;
  @override
  Widget build(BuildContext context) => TextFormField(
    key: ValueKey(fieldKey),
    controller: controller,
    enabled: enabled,
    keyboardType: TextInputType.number,
    textInputAction: TextInputAction.done,
    inputFormatters: vndInputFormatters(),
    decoration: envelopeInput(context, '1.000.000').copyWith(
      suffixText: '₫',
      helperText:
          helperText ??
          (optional ? 'Để trống nếu chưa muốn đặt phong bao.' : null),
      helperMaxLines: 2,
    ),
    validator: (value) {
      if (optional && (value ?? '').trim().isEmpty) return null;
      final amount = parseVndInput(value ?? '');
      return amount == null || amount <= 0 || amount > 9999999999999
          ? 'Nhập hạn mức lớn hơn 0, tối đa 13 chữ số.'
          : null;
    },
  );
}
