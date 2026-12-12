import 'package:flutter/material.dart';
import 'package:project_one/features/onboarding/cubit/monthly_setup_cubit.dart';

import 'amount_step.dart';
import 'fixed_expenses_step.dart';
import 'income_step.dart';
import 'preview_step.dart';
import 'savings_step.dart';
import 'style_step.dart';

/// The question and helper text of every setup step.
({String title, String? subtitle}) setupStepCopy(
  MonthlySetupState state,
) => switch (state.step) {
  0 => (
    title: 'Bạn đang có bao nhiêu tiền?',
    subtitle:
        'Số tiền này sẽ được chia đều cho tới ngày bạn có thu nhập tiếp theo.',
  ),
  1 => (
    title: 'Bạn có thu nhập cố định không?',
    subtitle: 'Kế hoạch sẽ kéo dài tới ngày bạn có thu nhập tiếp theo.',
  ),
  2 => (
    title: 'Khoản chi cố định trước ${formatDayMonth(state.endDate)}',
    subtitle:
        'Chọn các khoản phải trả trong kỳ này. Khoản đã trả rồi sẽ không bị trừ.',
  ),
  3 => (
    title: 'Muốn để dành bao nhiêu?',
    subtitle: 'Khoản này được giữ riêng, không tính vào tiền chi mỗi ngày.',
  ),
  4 => (
    title: 'Kiểu chi tiêu của bạn',
    subtitle: 'Chia tiền mỗi ngày cho ăn uống, đi lại và chi tiêu linh hoạt.',
  ),
  _ => (title: 'Kế hoạch của bạn', subtitle: null),
};

Widget setupStepBody(MonthlySetupState state) => switch (state.step) {
  0 => AmountStep(state: state),
  1 => IncomeStep(state: state),
  2 => FixedExpensesStep(state: state),
  3 => SavingsStep(state: state),
  4 => StyleStep(state: state),
  _ => PreviewStep(state: state),
};
