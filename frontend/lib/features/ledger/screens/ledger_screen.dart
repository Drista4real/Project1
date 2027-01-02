import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:project_one/features/ledger/cubit/ledger_cubit.dart';
import 'package:flutter/material.dart';
import 'package:project_one/app/widgets/section_app_bar.dart';
import 'package:project_one/app/app_dependencies.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/finance/domain/entities/financial_overview.dart';
import 'package:project_one/features/finance/domain/entities/transaction.dart';
import 'package:project_one/features/finance/domain/repositories/finance_repository.dart';
import 'package:project_one/features/finance/domain/repositories/management_repository.dart';
import 'package:project_one/features/management/open_finance_module.dart';
import 'package:project_one/app/widgets/app_screen_navigation.dart';
import 'package:project_one/core/network/finance_request_id.dart';
import 'package:project_one/features/auth/screens/auth_screen.dart';
import 'package:project_one/features/bank_links/linked_bank_accounts_repository.dart';
import 'package:project_one/shared/formatters/currency_formatter.dart';
import 'package:project_one/features/transactions/screens/transaction_detail_screen.dart';

part '../widgets/ledger_content.dart';

class LedgerScreen extends StatefulWidget {
  final FinanceRepository? repository;
  final ManagementRepository? managementRepository;
  final LinkedBankAccountsRepository? bankLinksRepository;
  const LedgerScreen({
    super.key,
    this.repository,
    this.managementRepository,
    this.bankLinksRepository,
  });

  @override
  State<LedgerScreen> createState() => _LedgerScreenState();
}

class _LedgerScreenState extends State<LedgerScreen> {
  FinanceRepository get _repository =>
      widget.repository ?? AppDependencies.financeRepository;
  LinkedBankAccountsRepository? get _bankLinksRepository =>
      widget.bankLinksRepository;
  late final _cubit = LedgerCubit(_repository)..refresh();
  List<LinkedBankAccountItem> _discrepancies = const [];
  bool get _showCalendar => _cubit.state.showCalendar;
  DateTime get _displayedMonth => _cubit.state.month;
  bool get _isLoading => _cubit.state.loading;
  String? get _loadError => _cubit.state.error;
  FinancialOverview get _overview => _cubit.state.overview;
  List<Transaction> get _transactions => _cubit.state.transactions;

  @override
  void initState() {
    super.initState();
    _loadDiscrepancies();
  }

  Future<void> _loadDiscrepancies() async {
    final repo = _bankLinksRepository;
    if (repo == null) return;
    try {
      final items = await repo.listDiscrepancies();
      if (mounted) setState(() => _discrepancies = items);
    } catch (_) {
      // Unauthenticated or offline sessions simply hide discrepancy prompts.
    }
  }

  Future<void> _loadAllData() async {
    await Future.wait([_cubit.refresh(), _loadDiscrepancies()]);
  }

  @override
  void dispose() {
    _cubit.close();
    super.dispose();
  }

  Future<void> _openTransaction(Transaction transaction) async {
    final changed = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        builder: (_) => TransactionDetailScreen(
          transactionId: transaction.id,
          repository: _repository,
        ),
      ),
    );
    if (changed == true && mounted) await _loadAllData();
  }

  Future<void> _signIn() async {
    final signedIn = await Navigator.of(
      context,
    ).push<bool>(MaterialPageRoute(builder: (_) => const AuthScreen()));
    if (signedIn == true && mounted) await _loadAllData();
  }

  String _formatVND(double amount) => formatVnd(amount, suffix: '₫');

  Future<void> _manageFinance(String resource) async {
    await openFinanceModule(
      context,
      resource,
      repository: widget.managementRepository,
    );
    if (mounted) await _loadAllData();
  }

  @override
  Widget build(BuildContext context) => BlocBuilder<LedgerCubit, LedgerState>(
    bloc: _cubit,
    builder: (context, state) => _buildContent(context),
  );

  Widget _buildContent(BuildContext context) {
    return Scaffold(
      appBar: sectionAppBar(context, 'Sổ thu chi'),
      body: _buildLedgerContent(),
      bottomNavigationBar: AppScreenNavigation(
        selectedIndex: 1,
        onTransactionAdded: _loadAllData,
      ),
    );
  }
}
