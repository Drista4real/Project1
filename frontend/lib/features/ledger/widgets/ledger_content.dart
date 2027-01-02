part of '../screens/ledger_screen.dart';

// These extensions split one State implementation without changing its private state.
// ignore_for_file: library_private_types_in_public_api, invalid_use_of_protected_member

extension LedgerContent on _LedgerScreenState {
  Widget _buildLedgerContent() {
    if (_isLoading) {
      return const Center(
        child: CircularProgressIndicator(color: AppTheme.primaryForestGreen),
      );
    }
    final monthly = _transactions
        .where(
          (tx) => DateUtils.isSameMonth(tx.transactionDate, _displayedMonth),
        )
        .toList(growable: false);
    final needsReview = _transactions
        .where((tx) => tx.needsReview)
        .toList(growable: false);
    final income = monthly
        .where((tx) => tx.isIncome)
        .fold<double>(0, (sum, tx) => sum + tx.amount);
    final expense = monthly
        .where((tx) => tx.transactionType == 'expense')
        .fold<double>(0, (sum, tx) => sum + tx.amount);

    return RefreshIndicator(
      onRefresh: _loadAllData,
      color: AppTheme.primaryForestGreen,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
        children: [
          _buildLedgerModeToggle(),
          const SizedBox(height: 16),
          if (_loadError != null)
            Card(
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(_loadError!),
                    Row(
                      children: [
                        Semantics(
                          container: true,
                          identifier: 'ledger-sign-in',
                          child: TextButton(
                            onPressed: _signIn,
                            child: const Text('Đăng nhập'),
                          ),
                        ),
                        TextButton(
                          onPressed: _loadAllData,
                          child: const Text('Thử lại'),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          _buildHeroBalanceCard(income: income, expense: expense),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            children: [
              for (final module in [
                ('categories', Icons.category_outlined, 'Danh mục'),
                (
                  'recurring_transactions',
                  Icons.event_repeat,
                  'Thu chi định kỳ',
                ),
                ('debts_loans', Icons.handshake_outlined, 'Sổ nợ'),
              ])
                OutlinedButton.icon(
                  onPressed: () => _manageFinance(module.$1),
                  icon: Icon(module.$2, size: 18),
                  label: Text(module.$3),
                ),
            ],
          ),
          const SizedBox(height: 16),
          if (_discrepancies.isNotEmpty) ...[
            _buildDiscrepanciesSection(_discrepancies),
            const SizedBox(height: 16),
          ],
          if (needsReview.isNotEmpty) ...[
            _buildNeedsReviewSection(needsReview),
            const SizedBox(height: 18),
          ],
          if (_showCalendar) _buildMonthCalendarCard(),
          const SizedBox(height: 18),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Expanded(
                child: Row(
                  children: [
                    Container(
                      width: 9,
                      height: 9,
                      decoration: const BoxDecoration(
                        color: AppTheme.primaryForestGreen,
                        shape: BoxShape.circle,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Flexible(
                      child: Text(
                        'Giao dịch Tháng ${_displayedMonth.month}',
                        style: TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.bold,
                          color: Theme.of(context).colorScheme.primary,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 5,
                ),
                decoration: BoxDecoration(
                  color: Theme.of(context).colorScheme.surfaceContainerHighest,
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Text(
                  'Chi: -${_formatVND(expense)}',
                  style: const TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                    color: AppTheme.expenseCoral,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          _buildTransactionList(monthly),
          const SizedBox(height: 8),
          _buildLedgerQuote(),
          const SizedBox(height: 72),
        ],
      ),
    );
  }

  Widget _buildLedgerModeToggle() {
    return Container(
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(
        color: Theme.of(context).colorScheme.surfaceContainerHighest,
        borderRadius: BorderRadius.circular(24),
        border: Border.all(color: Theme.of(context).colorScheme.outlineVariant),
      ),
      child: Row(
        children: [
          Expanded(
            child: _buildLedgerModeButton(
              label: 'Tháng này',
              icon: Icons.format_list_bulleted,
              selected: !_showCalendar,
              onTap: () => _cubit.showCalendar(false),
            ),
          ),
          Expanded(
            child: _buildLedgerModeButton(
              label: 'Lịch',
              icon: Icons.calendar_month,
              selected: _showCalendar,
              onTap: () => _cubit.showCalendar(true),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildLedgerModeButton({
    required String label,
    required IconData icon,
    required bool selected,
    required VoidCallback onTap,
  }) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(20),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 180),
        padding: const EdgeInsets.symmetric(vertical: 9, horizontal: 4),
        decoration: BoxDecoration(
          color: selected ? AppTheme.primaryForestGreen : Colors.transparent,
          borderRadius: BorderRadius.circular(20),
        ),
        child: Row(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(
              icon,
              size: 15,
              color: selected
                  ? Colors.white
                  : Theme.of(context).colorScheme.onSurfaceVariant,
            ),
            const SizedBox(width: 4),
            Flexible(
              child: Text(
                label,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  color: selected
                      ? Colors.white
                      : Theme.of(context).colorScheme.onSurfaceVariant,
                  fontSize: 11,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildHeroBalanceCard({
    required double income,
    required double expense,
  }) {
    final now = _displayedMonth;
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: Theme.of(context).colorScheme.surface,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: Theme.of(context).colorScheme.outlineVariant),
        boxShadow: [
          BoxShadow(
            color: AppTheme.primaryForestGreen.withAlpha(10),
            blurRadius: 16,
            offset: const Offset(0, 5),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                Icons.calendar_month,
                size: 17,
                color: Theme.of(context).colorScheme.primary,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  'Tổng quan Tháng ${now.month}, ${now.year}',
                  style: TextStyle(
                    fontSize: 13,
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
            ],
          ),
          Padding(
            padding: EdgeInsets.symmetric(vertical: 12),
            child: Divider(
              height: 1,
              color: Theme.of(context).colorScheme.outlineVariant,
            ),
          ),
          Text(
            'CÒN DƯ KHẢ DỤNG',
            style: TextStyle(
              fontSize: 11,
              color: Theme.of(context).colorScheme.onSurfaceVariant,
              letterSpacing: .4,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            '${_overview.currentBalance < 0 ? '-' : '+'}${_formatVND(_overview.currentBalance)}',
            key: const ValueKey('availableBalance'),
            style: TextStyle(
              color: Theme.of(context).colorScheme.primary,
              fontSize: 29,
              fontWeight: FontWeight.w800,
              letterSpacing: -.6,
            ),
          ),
          const SizedBox(height: 14),
          Row(
            children: [
              Expanded(
                child: _buildSummaryPill(
                  label: 'Tổng thu',
                  amount: income,
                  icon: Icons.arrow_downward,
                  income: true,
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: _buildSummaryPill(
                  label: 'Tổng chi',
                  amount: expense,
                  icon: Icons.arrow_upward,
                  income: false,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildSummaryPill({
    required String label,
    required double amount,
    required IconData icon,
    required bool income,
  }) {
    final color = income ? AppTheme.incomeEmerald : AppTheme.expenseCoral;
    final surface = income ? const Color(0xFFEAF5EF) : const Color(0xFFFFF2EE);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 9),
      decoration: BoxDecoration(
        color: surface,
        borderRadius: BorderRadius.circular(14),
      ),
      child: Row(
        children: [
          Container(
            padding: const EdgeInsets.all(6),
            decoration: BoxDecoration(
              color: color.withAlpha(35),
              borderRadius: BorderRadius.circular(8),
            ),
            child: Icon(icon, color: color, size: 16),
          ),
          const SizedBox(width: 7),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  label,
                  style: TextStyle(
                    fontSize: 10,
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  ),
                ),
                Text(
                  '${income ? '+' : '-'}${_formatVND(amount)}',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w800,
                    color: color,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildMonthCalendarCard() {
    final month = _displayedMonth;
    final firstDay = DateTime(month.year, month.month, 1);
    final daysInMonth = DateTime(month.year, month.month + 1, 0).day;
    final leadingDays = firstDay.weekday - 1;
    final totalCells = ((leadingDays + daysInMonth + 6) ~/ 7) * 7;
    return Container(
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 12),
      decoration: BoxDecoration(
        color: Theme.of(context).colorScheme.surface,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: Theme.of(context).colorScheme.outlineVariant),
        boxShadow: [
          BoxShadow(
            color: AppTheme.primaryForestGreen.withAlpha(8),
            blurRadius: 14,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      child: Column(
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              IconButton(
                onPressed: () => _cubit.moveMonth(-1),
                icon: const Icon(Icons.chevron_left),
                visualDensity: VisualDensity.compact,
              ),
              Expanded(
                child: Row(
                  children: [
                    Icon(
                      Icons.calendar_month,
                      size: 17,
                      color: Theme.of(context).colorScheme.primary,
                    ),
                    const SizedBox(width: 7),
                    Flexible(
                      child: Text(
                        'Tháng ${month.month}, ${month.year}',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 17,
                          fontWeight: FontWeight.w700,
                          color: Theme.of(context).colorScheme.primary,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              IconButton(
                onPressed: () => _cubit.moveMonth(1),
                icon: const Icon(Icons.chevron_right),
                visualDensity: VisualDensity.compact,
              ),
            ],
          ),
          Divider(
            height: 10,
            color: Theme.of(context).colorScheme.outlineVariant,
          ),
          Row(
            children: ['T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN']
                .map(
                  (day) => Expanded(
                    child: Center(
                      child: Text(
                        day,
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                          color: day == 'CN'
                              ? AppTheme.expenseCoral
                              : Theme.of(context).colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ),
                  ),
                )
                .toList(),
          ),
          const SizedBox(height: 8),
          for (var row = 0; row < totalCells ~/ 7; row++)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Row(
                children: [
                  for (var column = 0; column < 7; column++)
                    Expanded(
                      child: _buildCalendarDay(
                        row * 7 + column - leadingDays + 1,
                        daysInMonth,
                        month,
                        column == 6,
                      ),
                    ),
                ],
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildCalendarDay(
    int day,
    int daysInMonth,
    DateTime now,
    bool sunday,
  ) {
    final inMonth = day >= 1 && day <= daysInMonth;
    final isToday =
        inMonth &&
        day == DateTime.now().day &&
        now.month == DateTime.now().month &&
        now.year == DateTime.now().year;
    final dayTransactions = inMonth
        ? _transactions.where(
            (tx) =>
                tx.transactionDate.year == now.year &&
                tx.transactionDate.month == now.month &&
                tx.transactionDate.day == day,
          )
        : const <Transaction>[];
    final dailyTotal = dayTransactions.fold<double>(
      0,
      (sum, tx) =>
          sum +
          (tx.transactionType == 'transfer'
              ? 0
              : tx.isIncome
              ? tx.amount
              : -tx.amount),
    );
    return Container(
      height: 40,
      margin: const EdgeInsets.symmetric(horizontal: 2),
      decoration: BoxDecoration(
        color: isToday ? AppTheme.primaryForestGreen : Colors.transparent,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Text(
            inMonth ? '$day' : '',
            style: TextStyle(
              fontSize: 12,
              fontWeight: isToday ? FontWeight.w800 : FontWeight.w500,
              color: isToday
                  ? Colors.white
                  : (sunday
                        ? AppTheme.expenseCoral
                        : Theme.of(context).colorScheme.onSurface),
            ),
          ),
          if (dayTransactions.isNotEmpty)
            Text(
              '${dailyTotal < 0 ? '-' : '+'}${(dailyTotal.abs() / 1000).round()}k',
              style: TextStyle(
                fontSize: 7,
                color: isToday
                    ? Colors.white70
                    : (dailyTotal < 0
                          ? AppTheme.expenseCoral
                          : AppTheme.incomeEmerald),
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildLedgerQuote() {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: Theme.of(context).colorScheme.surfaceContainerHighest,
        borderRadius: BorderRadius.circular(18),
      ),
      child: Row(
        children: [
          Icon(
            Icons.spa_outlined,
            color: Theme.of(context).colorScheme.primary,
            size: 20,
          ),
          SizedBox(width: 10),
          Expanded(
            child: Text(
              '“Mỗi ngày ghi chép là một bước hướng tới tự do và an tâm tài chính.”',
              style: TextStyle(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
                fontSize: 13,
                fontStyle: FontStyle.italic,
                height: 1.4,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildDiscrepanciesSection(List<LinkedBankAccountItem> items) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFFFFF2EE),
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppTheme.expenseCoral.withAlpha(110)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Row(
            children: [
              Icon(
                Icons.balance_outlined,
                size: 19,
                color: AppTheme.expenseCoral,
              ),
              SizedBox(width: 8),
              Expanded(
                child: Text(
                  'Chênh lệch chưa rõ',
                  style: TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w700,
                    color: AppTheme.expenseCoral,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          ...items.map((item) {
            final diff = item.discrepancyAmount;
            final prefix = diff > 0 ? '+' : '-';
            return Container(
              margin: const EdgeInsets.only(bottom: 8),
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: scheme.surface,
                borderRadius: BorderRadius.circular(12),
              ),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '${item.bankCode} (${item.maskedAccountNumber})',
                          style: const TextStyle(
                            fontWeight: FontWeight.w700,
                            fontSize: 13,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          'Lệch $prefix${_formatVND(diff.abs())} so với số dư ngân hàng',
                          style: TextStyle(
                            fontSize: 12,
                            color: scheme.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 8),
                  FilledButton.tonal(
                    onPressed: () => _openReconcileSheet(item),
                    child: const Text('Bổ sung giao dịch'),
                  ),
                ],
              ),
            );
          }),
        ],
      ),
    );
  }

  Future<void> _openReconcileSheet(LinkedBankAccountItem item) async {
    final repo = _bankLinksRepository;
    if (repo == null) return;
    final done = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      builder: (_) => _ReconcileDiscrepancySheet(item: item, repository: repo),
    );
    if (done == true && mounted) await _loadAllData();
  }

  Widget _buildNeedsReviewSection(List<Transaction> items) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFFFFF8EB),
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: const Color(0xFFF59E0B).withAlpha(110)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(
                Icons.pending_actions_outlined,
                size: 19,
                color: Color(0xFFB45309),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  'Cần kiểm tra (${items.length})',
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w700,
                    color: Color(0xFF92400E),
                  ),
                ),
              ),
              const Text(
                'Chọn lại danh mục',
                style: TextStyle(fontSize: 11, color: Color(0xFFB45309)),
              ),
            ],
          ),
          const SizedBox(height: 10),
          ...items.map((tx) {
            final confidencePercent = (tx.confidenceScore * 100).round();
            return InkWell(
              onTap: () => _openTransaction(tx),
              borderRadius: BorderRadius.circular(12),
              child: Container(
                margin: const EdgeInsets.only(bottom: 8),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 10,
                ),
                decoration: BoxDecoration(
                  color: scheme.surface,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(
                    color: const Color(0xFFF59E0B).withAlpha(70),
                  ),
                ),
                child: Row(
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            tx.rawDescription ??
                                tx.cleanDescription ??
                                'Giao dịch tự động',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontWeight: FontWeight.w600,
                              fontSize: 13,
                              color: scheme.onSurface,
                            ),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            '${tx.categoryName ?? tx.categoryPredicted ?? 'Chưa phân loại'} • Tin cậy $confidencePercent%',
                            style: const TextStyle(
                              fontSize: 11,
                              color: Color(0xFFB45309),
                            ),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(width: 8),
                    Text(
                      '${tx.isIncome ? '+' : '-'}${_formatVND(tx.amount)}',
                      style: TextStyle(
                        fontWeight: FontWeight.w700,
                        fontSize: 13,
                        color: tx.isIncome
                            ? AppTheme.incomeEmerald
                            : AppTheme.expenseCoral,
                      ),
                    ),
                    const Icon(
                      Icons.chevron_right,
                      size: 18,
                      color: Color(0xFFB45309),
                    ),
                  ],
                ),
              ),
            );
          }),
        ],
      ),
    );
  }

  Widget _buildTransactionList(List<Transaction> monthly) {
    if (monthly.isEmpty) {
      return Container(
        padding: const EdgeInsets.all(32),
        alignment: Alignment.center,
        child: const Text('Tháng này chưa có giao dịch nào.'),
      );
    }

    return Column(
      children: monthly.map((tx) {
        final isIncome = tx.isIncome;
        return GestureDetector(
          onTap: () => _openTransaction(tx),
          child: Container(
            margin: const EdgeInsets.only(bottom: 10),
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: Theme.of(context).colorScheme.surface,
              borderRadius: BorderRadius.circular(16),
              border: Border.all(
                color: Theme.of(context).colorScheme.outlineVariant,
              ),
            ),
            child: Row(
              children: [
                Container(
                  width: 44,
                  height: 44,
                  decoration: BoxDecoration(
                    color: isIncome
                        ? Theme.of(context).colorScheme.surfaceContainerHighest
                        : Theme.of(context).colorScheme.surfaceContainerHighest,
                    borderRadius: BorderRadius.circular(12),
                  ),
                  child: Icon(
                    isIncome
                        ? Icons.payments_outlined
                        : Icons.restaurant_outlined,
                    color: isIncome
                        ? AppTheme.incomeEmerald
                        : AppTheme.expenseCoral,
                    size: 22,
                  ),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        tx.rawDescription ?? tx.cleanDescription ?? 'Giao dịch',
                        style: TextStyle(
                          fontWeight: FontWeight.w600,
                          fontSize: 14,
                          color: Theme.of(context).colorScheme.onSurface,
                        ),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      const SizedBox(height: 3),
                      Text(
                        '${tx.categoryName ?? 'Chưa phân loại'} • ${tx.transactionDate.hour}:${tx.transactionDate.minute.toString().padLeft(2, '0')}',
                        style: TextStyle(
                          fontSize: 12,
                          color: Theme.of(context).colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ],
                  ),
                ),
                Text(
                  '${tx.transactionType == 'transfer'
                      ? '↔'
                      : isIncome
                      ? '+'
                      : '-'}${_formatVND(tx.amount)}',
                  style: TextStyle(
                    fontWeight: FontWeight.bold,
                    fontSize: 14,
                    color: isIncome
                        ? AppTheme.incomeEmerald
                        : AppTheme.expenseCoral,
                  ),
                ),
                const SizedBox(width: 6),
                Icon(
                  Icons.chevron_right,
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
                  size: 18,
                ),
              ],
            ),
          ),
        );
      }).toList(),
    );
  }
}

class _ReconcileDiscrepancySheet extends StatefulWidget {
  const _ReconcileDiscrepancySheet({
    required this.item,
    required this.repository,
  });

  final LinkedBankAccountItem item;
  final LinkedBankAccountsRepository repository;

  @override
  State<_ReconcileDiscrepancySheet> createState() =>
      _ReconcileDiscrepancySheetState();
}

class _ReconcileDiscrepancySheetState extends State<_ReconcileDiscrepancySheet> {
  final _formKey = GlobalKey<FormState>();
  final _descController = TextEditingController();
  late final _amountController = TextEditingController(
    text: widget.item.discrepancyAmount.abs().toStringAsFixed(0),
  );
  late String _type = widget.item.discrepancyAmount < 0 ? 'expense' : 'income';
  final String _requestId = newFinanceRequestId();
  bool _saving = false;

  @override
  void dispose() {
    _descController.dispose();
    _amountController.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate()) return;
    final amount = double.tryParse(_amountController.text.trim()) ?? 0;
    if (amount <= 0) return;
    setState(() => _saving = true);
    try {
      await widget.repository.reconcile(
        widget.item.id,
        [
          {
            'amount': amount.toStringAsFixed(2),
            'transaction_type': _type,
            'description': _descController.text.trim(),
            'transaction_date': DateTime.now().toUtc().toIso8601String(),
          },
        ],
        requestId: _requestId,
      );
      if (mounted) Navigator.pop(context, true);
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('$error')));
      }
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: EdgeInsets.fromLTRB(
        20,
        20,
        20,
        MediaQuery.of(context).viewInsets.bottom + 24,
      ),
      child: Form(
        key: _formKey,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              'Bổ sung giao dịch còn thiếu',
              style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 6),
            Text(
              'Giao dịch bổ sung sẽ giải thích phần chênh lệch mà không làm thay đổi số dư ví ngân hàng.',
              style: TextStyle(
                fontSize: 12.5,
                color: Theme.of(context).colorScheme.onSurfaceVariant,
              ),
            ),
            const SizedBox(height: 14),
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'expense', label: Text('Khoản chi')),
                ButtonSegment(value: 'income', label: Text('Khoản thu')),
              ],
              selected: {_type},
              onSelectionChanged: (val) => setState(() => _type = val.first),
            ),
            const SizedBox(height: 12),
            TextFormField(
              controller: _amountController,
              keyboardType: TextInputType.number,
              decoration: const InputDecoration(
                labelText: 'Số tiền (₫)',
                border: OutlineInputBorder(),
              ),
              validator: (v) =>
                  (double.tryParse((v ?? '').trim()) ?? 0) <= 0
                  ? 'Nhập số tiền hợp lệ'
                  : null,
            ),
            const SizedBox(height: 12),
            TextFormField(
              controller: _descController,
              decoration: const InputDecoration(
                labelText: 'Mô tả giao dịch',
                hintText: 'VD: Giao dịch thiếu do SePay gửi trễ',
                border: OutlineInputBorder(),
              ),
              validator: (v) =>
                  (v ?? '').trim().isEmpty ? 'Nhập mô tả' : null,
            ),
            const SizedBox(height: 18),
            FilledButton(
              onPressed: _saving ? null : _submit,
              child: const Text('Lưu bổ sung'),
            ),
          ],
        ),
      ),
    );
  }
}
