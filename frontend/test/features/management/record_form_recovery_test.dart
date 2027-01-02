import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/finance/domain/entities/account.dart';
import 'package:project_one/features/management/screens/record_form_screen.dart';

import '../../helpers/memory_management_repository.dart';

class _Store extends MemoryManagementRepository {
  bool failLoad = false;
  bool failSave = false;
  List<Map<String, dynamic>>? wallets;

  @override
  Future<List<Map<String, dynamic>>> references(String resource) async {
    if (failLoad) throw StateError('reference offline');
    if (resource == 'accounts' && wallets != null) return wallets!;
    return switch (resource) {
      'accounts' => [
        {
          'id': 1,
          'name': 'Closed',
          'account_type': 'cash',
          'is_archived': true,
        },
        {'id': 7, 'name': 'New cash', 'account_type': 'cash'},
        {'id': 2, 'name': 'Bank', 'account_type': 'bank'},
        {'id': 3, 'name': 'Old cash', 'account_type': 'cash'},
      ],
      'categories' => [
        {'id': 1, 'name': 'Salary', 'is_income': true},
        {'id': 2, 'name': 'Rent', 'is_income': false},
      ],
      _ => [],
    };
  }

  @override
  Future<void> save(
    String resource,
    Map<String, dynamic> values, {
    String? key,
  }) async {
    if (failSave) throw StateError('save offline');
    return super.save(resource, values, key: key);
  }
}

const nullableId = {
  'anyOf': [
    {'type': 'integer'},
    {'type': 'null'},
  ],
};

Future<void> _showForm(
  WidgetTester tester,
  _Store repo,
  String resource,
  Map<String, dynamic> fields, {
  Map<String, dynamic>? record,
}) async {
  await tester.binding.setSurfaceSize(const Size(600, 1600));
  addTearDown(() => tester.binding.setSurfaceSize(null));
  await tester.pumpWidget(
    MaterialApp(
      home: Builder(
        builder: (context) => Scaffold(
          body: TextButton(
            onPressed: () => Navigator.push(
              context,
              MaterialPageRoute(
                builder: (_) => RecordFormScreen(
                  repository: repo,
                  resource: {
                    'name': resource,
                    'title': 'Edit',
                    'schema': {
                      'properties': fields,
                      'required': fields.keys.toList(),
                    },
                  },
                  record: record,
                ),
              ),
            ),
            child: const Text('Open'),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('Open'));
  await tester.pumpAndSettle();
}

Future<void> tap(WidgetTester tester, String label) async {
  await tester.tap(find.text(label).last);
  await tester.pumpAndSettle();
}

void main() {
  for (final (wallets, expected) in [
    (
      [
        {'id': 1, 'name': 'Feed', 'account_type': 'bank', 'is_linked': true},
        {'id': 2, 'name': 'Other', 'account_type': 'bank', 'is_linked': false},
      ],
      2,
    ),
    (
      [
        {'id': 1, 'name': 'Feed', 'account_type': 'bank', 'is_linked': true},
      ],
      null,
    ),
  ]) {
    testWidgets(
      'without cash a record uses wallet $expected, never a linked one',
      (tester) async {
        final repo = _Store()..wallets = wallets;
        await _showForm(tester, repo, 'recurring_transactions', {
          'description': {'type': 'string'},
          'account_id': nullableId,
        });
        await tester.enterText(
          find.byKey(const ValueKey('description')),
          'Monthly rent',
        );
        await tap(tester, 'Thêm lịch thu chi');
        expect(repo.saved?['account_id'], expected);
        expect(
          find.text(noManualEntryWalletMessage),
          expected == null ? findsWidgets : findsNothing,
        );
        if (expected == null) expect(repo.saved, isNull);
      },
    );
  }

  testWidgets(
    'recurring transaction retries loading and saving and chooses oldest active cash wallet',
    (tester) async {
      final repo = _Store()
        ..failLoad = true
        ..failSave = true;
      await _showForm(tester, repo, 'recurring_transactions', {
        'description': {'type': 'string'},
        'account_id': nullableId,
        'category_id': nullableId,
        'transaction_type': {
          'type': 'string',
          'enum': ['expense', 'income'],
          'default': 'expense',
        },
        'start_date': {'type': 'string', 'format': 'date'},
        'next_execution_date': {'type': 'string', 'format': 'date'},
      });
      expect(find.text('Thử lại'), findsOneWidget);
      repo.failLoad = false;
      await tap(tester, 'Thử lại');
      await tester.enterText(
        find.byKey(const ValueKey('description')),
        'Monthly rent',
      );
      await tester.tap(find.byKey(const ValueKey('category_id:null')));
      await tester.pumpAndSettle();
      expect(find.text('Salary'), findsNothing);
      await tap(tester, 'Rent');
      await tester.tap(find.byKey(const ValueKey('transaction_type:expense')));
      await tester.pumpAndSettle();
      await tap(tester, 'Thu nhập');
      expect(find.byKey(const ValueKey('category_id:null')), findsOneWidget);
      await tap(tester, 'Thêm lịch thu chi');
      expect(find.textContaining('save offline'), findsWidgets);
      expect(repo.saved, isNull);
      repo.failSave = false;
      await tap(tester, 'Thêm lịch thu chi');
      expect(repo.saved?['account_id'], 3);
      expect(repo.saved?['category_id'], isNull);
      expect(repo.saved?['transaction_type'], 'income');
      expect(DateTime.tryParse(repo.saved!['start_date']), isNotNull);
      expect(repo.saved?['start_date'], repo.saved?['next_execution_date']);
    },
  );

  testWidgets(
    'changing calendar and time fields stores padded values, clearing a nullable date saves null',
    (tester) async {
      final repo = _Store();
      await _showForm(
        tester,
        repo,
        'recurring_transactions',
        {
          'start_date': {'type': 'string', 'format': 'date'},
          'next_execution_date': {
            'anyOf': [
              {'type': 'string', 'format': 'date'},
              {'type': 'null'},
            ],
          },
          'execution_time': {'type': 'string', 'format': 'time'},
        },
        record: {
          'id': 8,
          'start_date': '2028-02-28',
          'next_execution_date': '2028-03-01',
          'execution_time': '08:05:00',
        },
      );
      await tester.tap(find.byKey(const ValueKey('start_date:2028-02-28')));
      await tester.pumpAndSettle();
      expect(find.byType(DatePickerDialog), findsOneWidget);
      Navigator.of(
        tester.element(find.byType(DatePickerDialog)),
      ).pop(DateTime(2028, 2, 29));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('execution_time:08:05:00')));
      await tester.pumpAndSettle();
      final picker = tester.widget<TimePickerDialog>(
        find.byType(TimePickerDialog),
      );
      expect(picker.initialTime, const TimeOfDay(hour: 8, minute: 5));
      Navigator.of(
        tester.element(find.byType(TimePickerDialog)),
      ).pop(const TimeOfDay(hour: 7, minute: 9));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('Bỏ chọn'));
      await tester.pumpAndSettle();
      await tap(tester, 'Lưu thay đổi');
      expect(repo.saved, {
        'start_date': '2028-02-29',
        'next_execution_date': null,
        'execution_time': '07:09:00',
      });
    },
  );

  for (final note in ['', '  June  ']) {
    testWidgets('editing a note preserves nested context with input "$note"', (
      tester,
    ) async {
      final repo = _Store();
      final context = {
        'active': true,
        'tags': ['one', 'two'],
        'extra': {'count': 2},
      };
      await _showForm(
        tester,
        repo,
        'tags',
        {
          'name': {'type': 'string'},
          'context_summary': {
            'anyOf': [
              {'type': 'object'},
              {'type': 'null'},
            ],
          },
        },
        record: {
          'id': 3,
          'name': 'Travel',
          'context_summary': {...context, 'ghi_chu': 'Old'},
        },
      );
      expect(find.textContaining('one, two'), findsOneWidget);
      expect(find.textContaining('count: 2'), findsOneWidget);
      await tester.enterText(
        find.byKey(const ValueKey('context_summary')),
        note,
      );
      await tap(tester, 'Lưu thay đổi');
      expect(repo.saved?['context_summary'], {
        ...context,
        if (note.trim().isNotEmpty) 'ghi_chu': note.trim(),
      });
    });
  }
}
