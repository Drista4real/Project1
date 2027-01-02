import 'package:project_one/app/widgets/app_exit_button.dart';
import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:project_one/features/transactions/cubit/transaction_detail_cubit.dart';
import 'package:flutter/material.dart';

import 'package:project_one/app/app_dependencies.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/finance/domain/entities/transaction.dart';
import 'package:project_one/features/finance/domain/repositories/finance_repository.dart';
import 'package:project_one/features/transactions/screens/quick_add_transaction_screen.dart';

class TransactionDetailScreen extends StatefulWidget {
  final int transactionId;
  final FinanceRepository? repository;
  const TransactionDetailScreen({
    super.key,
    required this.transactionId,
    this.repository,
  });
  @override
  State<TransactionDetailScreen> createState() =>
      _TransactionDetailScreenState();
}

class _TransactionDetailScreenState extends State<TransactionDetailScreen> {
  FinanceRepository get _repository =>
      widget.repository ?? AppDependencies.financeRepository;
  late final _cubit = TransactionDetailCubit(_repository, widget.transactionId)
    ..refresh();
  Transaction? get _transaction => _cubit.state.transaction;
  String? get _error => _cubit.state.error;
  bool get _busy => _cubit.state.busy;
  bool _changed = false;

  Future<void> _load() => _cubit.refresh();

  @override
  void dispose() {
    _cubit.close();
    super.dispose();
  }

  Future<void> _edit() async {
    final saved = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        builder: (_) => QuickAddTransactionScreen(
          transaction: _transaction,
          repository: _repository,
        ),
      ),
    );
    if (saved == true && mounted) {
      _changed = true;
      await _load();
    }
  }

  bool _canSwitchBankType(Transaction tx) {
    if (tx.externalRef?.startsWith('sepay:') != true ||
        tx.counterpartRef != null) {
      return false;
    }
    final accounts = _cubit.state.accounts;
    final source = accounts.where((a) => a.id == tx.accountId).firstOrNull;
    if (source == null || !(source.isBank || source.isLinked)) {
      return false;
    }
    if (tx.transactionType == 'expense') return true;
    if (tx.transactionType == 'transfer') {
      final dest = accounts.where((a) => a.id == tx.toAccountId).firstOrNull;
      return dest != null && dest.isCash;
    }
    return false;
  }

  Future<void> _switchType(Transaction tx) async {
    try {
      if (tx.transactionType == 'expense') {
        await _repository.switchBankTransactionType(
          tx.id,
          targetType: 'transfer',
        );
      } else {
        final categories = await _repository.getCategories();
        final expenses = categories
            .where((c) => !c.isIncome)
            .toList(growable: false);
        if (!mounted || expenses.isEmpty) return;
        final picked = await showModalBottomSheet<int>(
          context: context,
          builder: (ctx) => SafeArea(
            child: ListView(
              shrinkWrap: true,
              padding: const EdgeInsets.symmetric(vertical: 12),
              children: [
                const Padding(
                  padding: EdgeInsets.symmetric(horizontal: 20, vertical: 8),
                  child: Text(
                    'Chọn danh mục chi tiêu',
                    style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
                  ),
                ),
                ...expenses.map(
                  (category) => ListTile(
                    title: Text(category.name),
                    onTap: () => Navigator.pop(ctx, category.id),
                  ),
                ),
              ],
            ),
          ),
        );
        if (picked == null || !mounted) return;
        await _repository.switchBankTransactionType(
          tx.id,
          targetType: 'expense',
          categoryId: picked,
        );
      }
      if (!mounted) return;
      _changed = true;
      await _load();
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('$error')));
    }
  }

  Future<void> _confirmTransfer(Transaction tx) async {
    try {
      await _repository.updateTransaction(tx.id, {'is_verified': true});
      if (!mounted) return;
      _changed = true;
      await _load();
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('$error')));
    }
  }

  Future<void> _reviewCategory(Transaction tx) async {
    try {
      final categories = await _repository.getCategories();
      final filtered = categories
          .where((c) => c.isIncome == tx.isIncome)
          .toList(growable: false);
      if (!mounted || filtered.isEmpty) return;
      final selected = await showModalBottomSheet<int>(
        context: context,
        builder: (ctx) => SafeArea(
          child: ListView(
            shrinkWrap: true,
            padding: const EdgeInsets.symmetric(vertical: 12),
            children: [
              const Padding(
                padding: EdgeInsets.symmetric(horizontal: 20, vertical: 8),
                child: Text(
                  'Chọn danh mục để xác nhận',
                  style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
                ),
              ),
              ...filtered.map(
                (category) => ListTile(
                  title: Text(category.name),
                  trailing: category.id == tx.categoryId
                      ? const Icon(Icons.check, color: AppTheme.incomeEmerald)
                      : null,
                  onTap: () => Navigator.pop(ctx, category.id),
                ),
              ),
            ],
          ),
        ),
      );
      if (selected == null || !mounted) return;
      await _repository.updateTransaction(tx.id, {
        'category_id': selected,
        'is_verified': true,
      });
      if (!mounted) return;
      _changed = true;
      await _load();
    } catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('$error')));
    }
  }

  Future<void> _delete() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Xóa giao dịch?'),
        content: const Text('Giao dịch sẽ bị xóa và số dư sẽ được cập nhật.'),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Hủy'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            style: FilledButton.styleFrom(
              backgroundColor: AppTheme.expenseCoral,
            ),
            child: const Text('Xóa'),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    await _cubit.delete();
  }

  @override
  Widget build(BuildContext context) =>
      BlocConsumer<TransactionDetailCubit, TransactionDetailState>(
        bloc: _cubit,
        listenWhen: (previous, current) => previous.busy && !current.busy,
        listener: (context, state) {
          if (state.deleted) Navigator.pop(context, true);
          if (state.deleteError != null) {
            ScaffoldMessenger.of(
              context,
            ).showSnackBar(SnackBar(content: Text(state.deleteError!)));
          }
        },
        builder: (context, state) => _buildContent(context),
      );

  Widget _buildContent(BuildContext context) {
    final tx = _transaction;
    return PopScope<bool>(
      canPop: false,
      onPopInvokedWithResult: (didPop, result) {
        if (!didPop && !_busy) Navigator.pop(context, _changed);
      },
      child: Scaffold(
        appBar: AppBar(
          title: const Text('Chi tiết giao dịch'),
          leading: AppExitButton(
            enabled: !_busy,
            onPressed: () => Navigator.pop(context, _changed),
          ),
        ),
        body: _busy
            ? const Center(child: CircularProgressIndicator())
            : _error != null
            ? Center(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(_error!, textAlign: TextAlign.center),
                    TextButton(onPressed: _load, child: const Text('Thử lại')),
                  ],
                ),
              )
            : tx == null
            ? const SizedBox.shrink()
            : ListView(
                padding: const EdgeInsets.all(20),
                children: [
                  if (tx.needsReview && tx.transactionType != 'transfer') ...[
                    Container(
                      margin: const EdgeInsets.only(bottom: 16),
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: const Color(0xFFFFF8EB),
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(
                          color: const Color(0xFFF59E0B).withAlpha(110),
                        ),
                      ),
                      child: Row(
                        children: [
                          const Icon(
                            Icons.pending_actions_outlined,
                            color: Color(0xFFB45309),
                          ),
                          const SizedBox(width: 10),
                          Expanded(
                            child: Text(
                              'Cần kiểm tra danh mục (tin cậy AI ${(tx.confidenceScore * 100).round()}%).',
                              style: const TextStyle(
                                fontSize: 13,
                                color: Color(0xFF92400E),
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(20),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Icon(
                            tx.transactionType == 'transfer'
                                ? Icons.swap_horiz
                                : tx.isIncome
                                ? Icons.arrow_downward
                                : Icons.arrow_upward,
                            color: Theme.of(context).colorScheme.primary,
                            size: 32,
                          ),
                          const SizedBox(height: 16),
                          Text(
                            '${tx.amount.toStringAsFixed(2)} ₫',
                            style: TextStyle(
                              fontSize: 30,
                              fontWeight: FontWeight.w800,
                              color: Theme.of(context).colorScheme.primary,
                            ),
                          ),
                          const SizedBox(height: 12),
                          Text(
                            tx.rawDescription ??
                                tx.cleanDescription ??
                                'Giao dịch',
                            style: const TextStyle(fontSize: 17),
                          ),
                          const Divider(height: 32),
                          Text(
                            'Loại: ${tx.transactionType == 'transfer'
                                ? 'Chuyển tiền'
                                : tx.isIncome
                                ? 'Thu nhập'
                                : 'Chi tiêu'}',
                          ),
                          const SizedBox(height: 10),
                          Text(
                            'Danh mục: ${tx.categoryName ?? 'Chưa phân loại'}',
                          ),
                          const SizedBox(height: 10),
                          Text(
                            'Ngày: ${tx.transactionDate.day}/${tx.transactionDate.month}/${tx.transactionDate.year}',
                          ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 20),
                  if (tx.needsReview) ...[
                    FilledButton.icon(
                      onPressed: () => tx.transactionType == 'transfer'
                          ? _confirmTransfer(tx)
                          : _reviewCategory(tx),
                      icon: const Icon(Icons.check_circle_outline),
                      label: Text(
                        tx.transactionType == 'transfer'
                            ? 'Đúng, xác nhận chuyển tiền'
                            : 'Chọn lại danh mục & Xác nhận',
                      ),
                    ),
                    const SizedBox(height: 12),
                  ],
                  if (_canSwitchBankType(tx)) ...[
                    OutlinedButton.icon(
                      onPressed: () => _switchType(tx),
                      icon: const Icon(Icons.swap_horiz),
                      label: Text(
                        tx.transactionType == 'expense'
                            ? 'Đổi thành chuyển ví'
                            : 'Đổi thành chi tiêu',
                      ),
                    ),
                    const SizedBox(height: 12),
                  ],
                  FilledButton.icon(
                    onPressed: _edit,
                    icon: const Icon(Icons.edit_outlined),
                    label: const Text('Sửa giao dịch'),
                  ),
                  const SizedBox(height: 12),
                  OutlinedButton.icon(
                    onPressed: _delete,
                    icon: const Icon(Icons.delete_outline),
                    label: const Text('Xóa giao dịch'),
                    style: OutlinedButton.styleFrom(
                      foregroundColor: AppTheme.expenseCoral,
                    ),
                  ),
                ],
              ),
      ),
    );
  }
}
