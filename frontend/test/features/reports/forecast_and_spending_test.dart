import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/finance/domain/usecases/finance_insights.dart';
import 'package:project_one/features/forecast/screens/cashflow_forecast_screen.dart';
import 'package:project_one/features/forecast/widgets/cashflow_forecast_chart_card.dart';
import 'package:project_one/features/reports/cubit/reports_cubit.dart';
import 'package:project_one/features/reports/widgets/category_spending_report_card.dart';
import 'package:project_one/features/reports/widgets/spending_donut_chart_card.dart';

import '../../helpers/memory_management_repository.dart';

class _ForecastStore extends MemoryManagementRepository {
  final today = DateTime(2026, 12, 31, 23, 59);
  bool failSave = false;
  final alert = <String, dynamic>{
    'id': 9,
    'title': 'Tiền thuê',
    'message': 'Sắp thiếu tiền',
    'predicted_deficit_date': '2027-01-12',
    'predicted_deficit_amount': 100,
    'suggested_action': 'Xem ngân sách',
  };

  @override
  Future<List<FinanceRecord>> references(String resource) async {
    final now = today;
    String day(int offset) => DateTime(
      now.year,
      now.month,
      now.day + offset,
    ).toIso8601String().split('T').first;
    return switch (resource) {
      'cashflow_alerts' => [alert],
      'cashflow_forecasts' => [
        for (final i in [10, 12, 21])
          {
            'id': i,
            'forecast_date': day(i),
            'predicted_income': 10,
            'predicted_expense': i,
            'predicted_balance': i == 10 ? 50 : -100,
          },
      ],
      'ai_consultations' => [
        {'user_query': 'Cần làm gì?', 'ai_recommendation': 'Giảm chi'},
      ],
      _ => [],
    };
  }

  @override
  Future<void> save(
    String resource,
    FinanceRecord values, {
    String? key,
  }) async {
    expect(resource, 'cashflow_alerts');
    expect(key, '9');
    if (failSave) throw StateError('offline');
    alert.addAll(values);
  }
}

void main() {
  testWidgets(
    'forecast route shares the reference day and retries a failed alert write',
    (tester) async {
      final store = _ForecastStore()..failSave = true;
      await tester.binding.setSurfaceSize(const Size(700, 1700));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      await tester.pumpWidget(
        MaterialApp(
          home: ForecastPage(
            insights: FinanceInsights(store),
            today: store.today,
          ),
        ),
      );
      await tester.pumpAndSettle();
      final chart = tester.widget<CashflowForecastChartCard>(
        find.byType(CashflowForecastChartCard),
      );
      expect(chart.today, store.today);
      expect(chart.records.map((r) => r['forecast_date']), [
        '2027-01-10',
        '2027-01-12',
      ]);
      await tester.tap(find.text('Đã xử lý'));
      await tester.pumpAndSettle();
      expect(find.textContaining('offline'), findsOneWidget);
      expect(store.alert['is_resolved'], isNull);
      store.failSave = false;
      await tester.tap(find.text('Đã xử lý'));
      await tester.pumpAndSettle();
      expect(store.alert['is_resolved'], isTrue);
      expect(find.text('Không có cảnh báo chưa xử lý.'), findsOneWidget);
    },
  );

  test(
    'horizon includes today and its last day and keeps the newest prediction',
    () {
      final today = DateTime(2028, 2, 28, 23, 59);
      final data = ForecastData(
        {},
        [
          {'id': 1, 'forecast_date': '2028-02-27'},
          {'id': 2, 'forecast_date': '2028-03-01'},
          {'id': 3, 'forecast_date': '2028-02-29'},
          {'id': 4, 'forecast_date': '2028-02-28'},
          {'id': 5, 'forecast_date': '2028-03-02'},
          {'id': 6, 'forecast_date': '2028-02-29'},
          {'id': 7, 'forecast_date': null},
        ],
        [],
        [],
      );
      expect(data.upcoming(today, 2).map((e) => e['id']), [4, 6, 2]);
    },
  );

  testWidgets(
    'saved forecasts filter by horizon and read/resolve update one alert',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(640, 2000));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      final store = _ForecastStore();
      var history = false;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: CashflowForecastScreen(
              insights: FinanceInsights(store),
              today: store.today,
              onSwitchToHistory: () => history = true,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      CashflowForecastChartCard chart() =>
          tester.widget(find.byType(CashflowForecastChartCard));
      expect(chart().records, hasLength(2));
      expect(find.text('Giảm chi'), findsOneWidget);
      expect(find.text('Xem ngân sách'), findsOneWidget);
      for (final (days, count) in [(7, 0), (30, 3)]) {
        await tester.tap(find.text('$days ngày'));
        await tester.pumpAndSettle();
        expect(chart().records, hasLength(count));
      }
      await tester.tap(find.text('Đánh dấu đã đọc'));
      await tester.pumpAndSettle();
      expect(store.alert['is_read'], true);
      expect(find.text('Đã đọc'), findsOneWidget);
      await tester.tap(find.text('Đã xử lý'));
      await tester.pumpAndSettle();
      expect(store.alert['is_resolved'], true);
      expect(find.text('Không có cảnh báo chưa xử lý.'), findsOneWidget);
      await tester.tap(find.text('Thống kê quá khứ'));
      await tester.pumpAndSettle();
      expect(history, isTrue);
    },
  );

  test('report periods cross year boundaries and keep the active tab', () {
    final cubit = ReportsCubit(now: DateTime(2024, 12, 31));
    addTearDown(cubit.close);
    cubit.selectTab('forecast');
    cubit.selectPeriod('Tuần');
    expect(cubit.state.range, (DateTime(2024, 12, 30), DateTime(2025, 1, 6)));
    cubit.move(1);
    expect(cubit.state.range.$1, DateTime(2025, 1, 6));
    cubit.selectPeriod('Năm');
    cubit.move(-1);
    expect(cubit.state.range, (DateTime(2024), DateTime(2025)));
    cubit.selectPeriod('Tháng');
    cubit.move(-1);
    expect(cubit.state.range, (DateTime(2023, 12), DateTime(2024)));
    expect(cubit.state.activeTab, 'forecast');
  });

  testWidgets(
    'category totals, empty state and spending help exclude transfers',
    (tester) async {
      Future<void> show(Widget child) =>
          tester.pumpWidget(MaterialApp(home: Scaffold(body: child)));
      const names = ['Ăn uống', 'Đi lại'];
      const shares = [62.5, 37.5];
      const colors = [Colors.blue, Colors.orange];
      await show(
        const CategorySpendingReportCard(
          names: [],
          shares: [],
          amounts: [],
          colors: [],
        ),
      );
      expect(find.textContaining('Chưa có giao dịch'), findsOneWidget);
      await show(
        const CategorySpendingReportCard(
          names: names,
          shares: shares,
          amounts: [62500, 37500],
          colors: colors,
        ),
      );
      expect(find.text('62.5%'), findsOneWidget);
      expect(find.text('37.5%'), findsOneWidget);
      await show(
        const SpendingDonutChartCard(
          names: names,
          shares: shares,
          colors: colors,
          totalExpense: 100000,
        ),
      );
      await tester.tap(find.byIcon(Icons.info_outline));
      await tester.pumpAndSettle();
      expect(find.textContaining('Chuyển tiền giữa các ví'), findsOneWidget);
      await tester.tap(find.text('Đóng'));
      await tester.pumpAndSettle();
      expect(find.byType(AlertDialog), findsNothing);
    },
  );
}
