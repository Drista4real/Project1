import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/onboarding/cubit/monthly_setup_cubit.dart';
import 'package:project_one/shared/formatters/currency_formatter.dart';
import 'package:project_one/shared/formatters/vnd_input_formatter.dart';

import 'setup_components.dart';

class AmountStep extends StatefulWidget {
  const AmountStep({super.key, required this.state});

  final MonthlySetupState state;

  @override
  State<AmountStep> createState() => _AmountStepState();
}

class _AmountStepState extends State<AmountStep> {
  late final _controller = TextEditingController(
    text: initialSetupAmount(widget.state.amount),
  );

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _pick(int amount) {
    _controller.text = formatVndInput(amount);
    context.read<MonthlySetupCubit>().setAmount(amount);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final state = widget.state;
    final prefilled = state.prefilledBalance;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        TextField(
          key: const ValueKey('setup-amount'),
          controller: _controller,
          keyboardType: TextInputType.number,
          inputFormatters: vndInputFormatters(),
          onChanged: (text) => context.read<MonthlySetupCubit>().setAmount(
            parseVndInput(text) ?? 0,
          ),
          style: theme.textTheme.headlineMedium?.copyWith(
            fontWeight: FontWeight.w800,
          ),
          decoration: InputDecoration(
            labelText: 'Số tiền hiện có',
            hintText: '0',
            suffixText: '₫',
            filled: true,
            fillColor: theme.colorScheme.surface,
            contentPadding: const EdgeInsets.fromLTRB(20, 18, 20, 18),
            border: OutlineInputBorder(borderRadius: BorderRadius.circular(16)),
          ),
        ),
        if (prefilled != null && prefilled > 0) ...[
          const SizedBox(height: 10),
          SetupNoteRow(
            icon: Icons.account_balance_wallet_outlined,
            iconColor: AppTheme.incomeEmerald,
            text: 'Đã điền từ số dư hiện tại: ${formatVnd(prefilled)}',
          ),
        ],
        if (state.defaultsError != null) ...[
          const SizedBox(height: 10),
          SetupNoteRow(
            icon: Icons.cloud_off_outlined,
            iconColor: AppTheme.warningAmber,
            text: state.defaultsError!,
          ),
        ],
        const SizedBox(height: 16),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final amount in const [3000000, 5000000, 10000000])
              ChoiceChip(
                label: Text(formatVndInput(amount)),
                selected: state.amount == amount,
                onSelected: (_) => _pick(amount),
              ),
          ],
        ),
        const SizedBox(height: 16),
        const SetupInfoBox(
          icon: Icons.lightbulb_outline,
          text:
              'Khi bắt đầu kế hoạch, số này sẽ thay cho số dư hiện tại trong '
              'Sổ thu chi.',
        ),
      ],
    );
  }
}
