import 'package:flutter/material.dart';
import 'package:project_one/app/app_dependencies.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/bank_links/linked_bank_accounts_repository.dart';
import 'package:project_one/features/finance/domain/entities/account.dart';
import 'package:project_one/features/finance/domain/repositories/finance_repository.dart';

const _supportedBanks = <String>[
  'VietinBank',
  'Vietcombank',
  'MBBank',
  'Techcombank',
  'ACB',
  'TPBank',
  'BIDV',
  'VPBank',
  'Agribank',
];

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
  bool _saving = false;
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
    final formKey = GlobalKey<FormState>();
    final numberController = TextEditingController();
    final nameController = TextEditingController();
    var bankCode = _supportedBanks.first;
    var selectedAccountId = _accounts.first.id;

    final created = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setSheetState) => Padding(
          padding: EdgeInsets.fromLTRB(
            20,
            20,
            20,
            MediaQuery.of(ctx).viewInsets.bottom + 24,
          ),
          child: Form(
            key: formKey,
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
                    'Khi SePay gửi webhook, giao dịch sẽ tự động ghi vào ví đã chọn.',
                    style: TextStyle(
                      fontSize: 13,
                      color: Theme.of(ctx).colorScheme.onSurfaceVariant,
                    ),
                  ),
                  const SizedBox(height: 16),
                  DropdownButtonFormField<String>(
                    initialValue: bankCode,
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
                      if (value != null) {
                        setSheetState(() => bankCode = value);
                      }
                    },
                  ),
                  const SizedBox(height: 12),
                  TextFormField(
                    controller: numberController,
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
                    controller: nameController,
                    decoration: const InputDecoration(
                      labelText: 'Tên gợi nhớ (không bắt buộc)',
                      hintText: 'VD: VietinBank chi tiêu',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 12),
                  DropdownButtonFormField<int>(
                    initialValue: selectedAccountId,
                    decoration: const InputDecoration(
                      labelText: 'Ví nhận giao dịch',
                      border: OutlineInputBorder(),
                    ),
                    items: _accounts
                        .map(
                          (account) => DropdownMenuItem(
                            value: account.id,
                            child: Text(account.name),
                          ),
                        )
                        .toList(),
                    onChanged: (value) {
                      if (value != null) {
                        setSheetState(() => selectedAccountId = value);
                      }
                    },
                  ),
                  const SizedBox(height: 20),
                  FilledButton.icon(
                    onPressed: _saving
                        ? null
                        : () async {
                            if (!formKey.currentState!.validate()) return;
                            setState(() => _saving = true);
                            try {
                              await _repository.create(
                                accountId: selectedAccountId,
                                bankCode: bankCode,
                                accountNumber: numberController.text,
                                accountName: nameController.text,
                              );
                              if (ctx.mounted) Navigator.pop(ctx, true);
                            } catch (error) {
                              if (mounted) _showNotice('$error');
                            } finally {
                              if (mounted) setState(() => _saving = false);
                            }
                          },
                    icon: const Icon(Icons.link),
                    label: const Text('Lưu liên kết'),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
    numberController.dispose();
    nameController.dispose();
    if (created == true && mounted) {
      _showNotice('Đã liên kết tài khoản ngân hàng.');
      await _load();
    }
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
          'Ngừng tự động ghi giao dịch từ ${item.bankCode} • ${item.accountNumber}. Các giao dịch đã lưu sẽ không bị xóa.',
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
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _loading ? null : _openAddSheet,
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
                            'Kết nối qua SePay Webhook (hỗ trợ VietinBank và các ngân hàng nội địa). Giao dịch tiền ra dưới ngưỡng tin cậy 80% sẽ được đánh dấu "Cần kiểm tra" trong Sổ thu chi.',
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
                                      'STK: ${item.accountNumber}',
                                      style: TextStyle(
                                        fontSize: 13,
                                        color: scheme.onSurface,
                                      ),
                                    ),
                                    const SizedBox(height: 2),
                                    Text(
                                      'Ví: ${_walletName(item.accountId)} • ${item.isActive ? 'Đang bật' : 'Tạm tắt'}',
                                      style: TextStyle(
                                        fontSize: 12,
                                        color: scheme.onSurfaceVariant,
                                      ),
                                    ),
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
