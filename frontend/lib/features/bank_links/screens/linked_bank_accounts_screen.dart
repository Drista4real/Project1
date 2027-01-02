import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:project_one/app/app_dependencies.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/bank_links/linked_bank_accounts_repository.dart';
import 'package:project_one/features/finance/domain/entities/account.dart';
import 'package:project_one/features/finance/domain/repositories/finance_repository.dart';

/// Verification and expenses need SePay to report outgoing transfers of
/// personal accounts. The first version supports only VietinBank.
const _supportedBanks = <String>['VietinBank'];

class LinkedBankAccountsScreen extends StatefulWidget {
  const LinkedBankAccountsScreen({
    super.key,
    this.repository,
    this.financeRepository,
  });

  final LinkedBankAccountsRepository? repository;
  final FinanceRepository? financeRepository;

  @override
  State<LinkedBankAccountsScreen> createState() =>
      _LinkedBankAccountsScreenState();
}

class _LinkedBankAccountsScreenState extends State<LinkedBankAccountsScreen> {
  late final _repository = widget.repository ?? LinkedBankAccountsRepository();
  FinanceRepository get _financeRepository =>
      widget.financeRepository ?? AppDependencies.financeRepository;

  bool _loading = true;
  String? _error;
  List<LinkedBankAccountItem> _links = const [];
  List<Account> _accounts = const [];

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final results = await Future.wait<Object>([
        _repository.list(),
        _financeRepository.getAccounts(),
      ]);
      if (!mounted) return;
      setState(() {
        _links = results[0] as List<LinkedBankAccountItem>;
        _accounts = results[1] as List<Account>;
        _loading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = '$error';
        _loading = false;
      });
    }
  }

  String _walletName(int accountId) {
    for (final account in _accounts) {
      if (account.id == accountId) return account.name;
    }
    return 'Ví #$accountId';
  }

  void _showNotice(String message) {
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text(message)));
  }

  Future<void> _openAddSheet() async {
    if (_accounts.isEmpty) {
      _showNotice('Bạn chưa có ví nào để liên kết.');
      return;
    }
    final created = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      builder: (_) => _AddBankLinkSheet(
        accounts: _accounts,
        repository: _repository,
        onError: _showNotice,
      ),
    );
    if (created == true && mounted) {
      _showNotice('Đã lưu. Chuyển khoản kèm mã để xác minh tài khoản.');
      await _load();
    }
  }

  Future<void> _copyCode(String code) async {
    await Clipboard.setData(ClipboardData(text: code));
    if (mounted) _showNotice('Đã sao chép mã $code');
  }

  String _formatUpdatedAt(DateTime dt) {
    final hh = dt.hour.toString().padLeft(2, '0');
    final mm = dt.minute.toString().padLeft(2, '0');
    return '$hh:$mm ${dt.day}/${dt.month}/${dt.year}';
  }

  Future<void> _toggleActive(LinkedBankAccountItem item, bool value) async {
    try {
      await _repository.update(item.id, isActive: value);
      if (mounted) await _load();
    } catch (error) {
      if (mounted) _showNotice('$error');
    }
  }

  Future<void> _deleteLink(LinkedBankAccountItem item) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Hủy liên kết tài khoản?'),
        content: Text(
          'Ngừng tự động ghi giao dịch từ ${item.bankCode} • ${item.maskedAccountNumber}. Các giao dịch đã lưu sẽ không bị xóa.',
        ),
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
            child: const Text('Xóa liên kết'),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    try {
      await _repository.delete(item.id);
      if (mounted) {
        _showNotice('Đã hủy liên kết.');
        await _load();
      }
    } catch (error) {
      if (mounted) _showNotice('$error');
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(title: const Text('Liên kết ngân hàng')),
      floatingActionButton: (_loading || _error != null)
          ? null
          : FloatingActionButton.extended(
              onPressed: _openAddSheet,
              icon: const Icon(Icons.add_link),
              label: const Text('Liên kết tài khoản'),
            ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
          ? Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(_error!, textAlign: TextAlign.center),
                    const SizedBox(height: 12),
                    TextButton(onPressed: _load, child: const Text('Thử lại')),
                  ],
                ),
              ),
            )
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(
                padding: const EdgeInsets.fromLTRB(16, 12, 16, 96),
                children: [
                  Container(
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: scheme.surfaceContainerHighest,
                      borderRadius: BorderRadius.circular(14),
                    ),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Icon(
                          Icons.info_outline,
                          color: scheme.primary,
                          size: 20,
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text(
                            'Kết nối qua SePay Webhook. Hiện chỉ hỗ trợ tài khoản cá nhân VietinBank. Giao dịch tiền ra dưới ngưỡng tin cậy 80% sẽ được đánh dấu "Cần kiểm tra" trong Sổ thu chi.',
                            style: TextStyle(
                              fontSize: 12.5,
                              color: scheme.onSurfaceVariant,
                              height: 1.4,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 16),
                  if (_links.isEmpty)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 48),
                      child: Column(
                        children: [
                          Icon(
                            Icons.account_balance_outlined,
                            size: 48,
                            color: scheme.onSurfaceVariant,
                          ),
                          const SizedBox(height: 12),
                          const Text(
                            'Chưa có tài khoản ngân hàng nào được liên kết.',
                            textAlign: TextAlign.center,
                            style: TextStyle(fontWeight: FontWeight.w600),
                          ),
                          const SizedBox(height: 6),
                          Text(
                            'Nhấn "Liên kết tài khoản" để thêm số tài khoản VietinBank.',
                            textAlign: TextAlign.center,
                            style: TextStyle(
                              fontSize: 13,
                              color: scheme.onSurfaceVariant,
                            ),
                          ),
                        ],
                      ),
                    )
                  else
                    ..._links.map(
                      (item) => Card(
                        margin: const EdgeInsets.only(bottom: 10),
                        child: Padding(
                          padding: const EdgeInsets.fromLTRB(16, 12, 8, 12),
                          child: Row(
                            children: [
                              Container(
                                width: 42,
                                height: 42,
                                decoration: BoxDecoration(
                                  color: scheme.primary.withAlpha(24),
                                  borderRadius: BorderRadius.circular(12),
                                ),
                                child: Icon(
                                  Icons.account_balance_outlined,
                                  color: scheme.primary,
                                ),
                              ),
                              const SizedBox(width: 12),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      item.accountName?.isNotEmpty == true
                                          ? '${item.bankCode} • ${item.accountName}'
                                          : item.bankCode,
                                      style: const TextStyle(
                                        fontWeight: FontWeight.w700,
                                        fontSize: 14,
                                      ),
                                    ),
                                    const SizedBox(height: 2),
                                    Text(
                                      'STK: ${item.maskedAccountNumber}',
                                      style: TextStyle(
                                        fontSize: 13,
                                        color: scheme.onSurface,
                                      ),
                                    ),
                                    const SizedBox(height: 2),
                                    Text(
                                      'Ví: ${_walletName(item.accountId)} • ${!item.isActive
                                          ? 'Tạm tắt'
                                          : item.isVerified
                                          ? 'Đã liên kết'
                                          : 'Chờ xác minh'}',
                                      style: TextStyle(
                                        fontSize: 12,
                                        color: scheme.onSurfaceVariant,
                                      ),
                                    ),
                                    if (item.isVerified &&
                                        item.lastAccumulatedAt != null) ...[
                                      const SizedBox(height: 2),
                                      Text(
                                        'Cập nhật lúc ${_formatUpdatedAt(item.lastAccumulatedAt!)}',
                                        style: TextStyle(
                                          fontSize: 11.5,
                                          color: scheme.onSurfaceVariant,
                                        ),
                                      ),
                                    ],
                                    if (!item.isVerified) ...[
                                      const SizedBox(height: 8),
                                      Row(
                                        children: [
                                          Expanded(
                                            child: SelectableText(
                                              'Mã xác minh: ${item.verificationCode}',
                                              style: const TextStyle(
                                                fontSize: 13,
                                                fontWeight: FontWeight.w700,
                                              ),
                                            ),
                                          ),
                                          TextButton.icon(
                                            onPressed: () =>
                                                _copyCode(item.verificationCode),
                                            icon: const Icon(
                                              Icons.copy,
                                              size: 15,
                                            ),
                                            label: const Text('Sao chép'),
                                          ),
                                        ],
                                      ),
                                      const SizedBox(height: 2),
                                      Text(
                                        'Từ tài khoản này, chuyển một khoản nhỏ đến tài khoản khác và ghi mã trên trong nội dung. Xong thì kéo xuống để cập nhật.',
                                        style: TextStyle(
                                          fontSize: 12,
                                          color: scheme.onSurfaceVariant,
                                        ),
                                      ),
                                      const SizedBox(height: 4),
                                      const Text(
                                        'Lưu ý: Chuyển tiền VÀO tài khoản này sẽ không xác minh được.',
                                        style: TextStyle(
                                          fontSize: 11.5,
                                          fontWeight: FontWeight.w600,
                                          color: AppTheme.expenseCoral,
                                        ),
                                      ),
                                    ],
                                  ],
                                ),
                              ),
                              Switch(
                                value: item.isActive,
                                onChanged: (val) => _toggleActive(item, val),
                              ),
                              IconButton(
                                tooltip: 'Xóa liên kết',
                                onPressed: () => _deleteLink(item),
                                icon: const Icon(
                                  Icons.delete_outline,
                                  color: AppTheme.expenseCoral,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                ],
              ),
            ),
    );
  }
}

class _AddBankLinkSheet extends StatefulWidget {
  const _AddBankLinkSheet({
    required this.accounts,
    required this.repository,
    required this.onError,
  });

  final List<Account> accounts;
  final LinkedBankAccountsRepository repository;
  final ValueChanged<String> onError;

  @override
  State<_AddBankLinkSheet> createState() => _AddBankLinkSheetState();
}

class _AddBankLinkSheetState extends State<_AddBankLinkSheet> {
  final _formKey = GlobalKey<FormState>();
  final _numberController = TextEditingController();
  final _nameController = TextEditingController();
  late String _bankCode = _supportedBanks.first;
  // Never preselect the cash wallet: a bank feed there mixes the two balances.
  late int? _selectedAccountId = widget.accounts
      .where((account) => account.isBank && !account.isLinked)
      .firstOrNull
      ?.id;
  bool _saving = false;

  @override
  void dispose() {
    _numberController.dispose();
    _nameController.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate()) return;
    final accountId = _selectedAccountId;
    if (accountId == null) return;
    setState(() => _saving = true);
    try {
      await widget.repository.create(
        accountId: accountId,
        bankCode: _bankCode,
        accountNumber: _numberController.text,
        accountName: _nameController.text,
      );
      if (mounted) Navigator.pop(context, true);
    } catch (error) {
      widget.onError('$error');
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
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text(
                'Liên kết tài khoản ngân hàng',
                style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 6),
              Text(
                'Sau khi xác minh, giao dịch sẽ tự động ghi vào ví đã chọn.',
                style: TextStyle(
                  fontSize: 13,
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
                ),
              ),
              const SizedBox(height: 16),
              DropdownButtonFormField<String>(
                initialValue: _bankCode,
                decoration: const InputDecoration(
                  labelText: 'Ngân hàng',
                  border: OutlineInputBorder(),
                ),
                items: _supportedBanks
                    .map(
                      (bank) =>
                          DropdownMenuItem(value: bank, child: Text(bank)),
                    )
                    .toList(),
                onChanged: (value) {
                  if (value != null) setState(() => _bankCode = value);
                },
              ),
              const SizedBox(height: 12),
              TextFormField(
                controller: _numberController,
                keyboardType: TextInputType.text,
                decoration: const InputDecoration(
                  labelText: 'Số tài khoản',
                  hintText: 'VD: 102870123456',
                  border: OutlineInputBorder(),
                ),
                validator: (value) {
                  final trimmed = (value ?? '').trim();
                  if (trimmed.length < 4) {
                    return 'Nhập số tài khoản hợp lệ (tối thiểu 4 ký tự)';
                  }
                  return null;
                },
              ),
              const SizedBox(height: 12),
              TextFormField(
                controller: _nameController,
                decoration: const InputDecoration(
                  labelText: 'Tên gợi nhớ (không bắt buộc)',
                  hintText: 'VD: VietinBank chi tiêu',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 12),
              DropdownButtonFormField<int>(
                initialValue: _selectedAccountId,
                decoration: const InputDecoration(
                  labelText: 'Ví nhận giao dịch',
                  border: OutlineInputBorder(),
                ),
                items: widget.accounts
                    .map(
                      (account) => DropdownMenuItem(
                        value: account.id,
                        child: Text(account.name),
                      ),
                    )
                    .toList(),
                onChanged: (value) =>
                    setState(() => _selectedAccountId = value),
                validator: (value) =>
                    value == null ? 'Vui lòng chọn ví nhận giao dịch' : null,
              ),
              const SizedBox(height: 20),
              FilledButton.icon(
                onPressed: _saving ? null : _submit,
                icon: const Icon(Icons.link),
                label: const Text('Lưu liên kết'),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
