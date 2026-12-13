import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/core/network/backend_client.dart';
import 'package:project_one/features/chat/data/chat_repository.dart';
import 'package:project_one/features/chat/models/chat_models.dart';
import 'package:project_one/features/chat/screens/chat_home_screen.dart';
import 'package:project_one/features/chat/widgets/chat_history_sheet.dart';

/// A server holding [stored] conversations, newest first.
class _History implements ChatRepository {
  _History(this.stored);

  final List<ChatSession> stored;
  int failures = 0;
  final List<int> offsets = [];
  final List<int> sentTo = [];

  @override
  Future<List<ChatTool>> tools() async => const [];

  @override
  Future<ChatSession> createSession({
    String title = 'Cuộc trò chuyện tư vấn',
  }) async => ChatSession(id: 99, title: title, slots: const BudgetSlots());

  @override
  Future<ChatSessionPage> sessions({int limit = 20, int offset = 0}) async {
    offsets.add(offset);
    if (failures > 0) {
      failures--;
      throw const FinanceApiException('Máy chủ bận.');
    }
    return ChatSessionPage(
      items: stored.skip(offset).take(limit).toList(),
      total: stored.length,
      offset: offset,
    );
  }

  @override
  Future<ChatSession> session(int sessionId) async =>
      stored.firstWhere((item) => item.id == sessionId);

  @override
  Future<List<ChatMessage>> messages(int sessionId) async => [
    ChatMessage(
      id: sessionId,
      sender: 'user',
      content: 'Tin của cuộc $sessionId',
    ),
  ];

  @override
  Future<ChatTurn> send({
    required int sessionId,
    required String message,
  }) async {
    sentTo.add(sessionId);
    return ChatTurn(
      sessionId: sessionId,
      reply: 'Đã ghi nhận',
      slots: const BudgetSlots(),
    );
  }
}

ChatSession _session(int id, {String? goal, String? preview}) => ChatSession(
  id: id,
  title: 'Cuộc trò chuyện tư vấn',
  slots: BudgetSlots(goalName: goal),
  preview: preview,
  updatedAt: DateTime.utc(2026, 12, 13, 3, id % 60),
);

Future<void> _pumpSheet(
  WidgetTester tester,
  ChatRepository repository, {
  int? current,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: ChatHistorySheet(
          repository: repository,
          currentSessionId: current,
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('an empty history says so', (tester) async {
    await _pumpSheet(tester, _History(const []));

    expect(find.text('Chưa có cuộc trò chuyện nào.'), findsOneWidget);
  });

  testWidgets('a failed read offers a retry that lists the sessions', (
    tester,
  ) async {
    final repository = _History([_session(1, preview: 'Hỏi ngân sách')]);
    repository.failures = 1;
    await _pumpSheet(tester, repository);

    expect(find.text('Không tải được lịch sử trò chuyện.'), findsOneWidget);
    await tester.tap(find.text('Thử lại'));
    await tester.pumpAndSettle();

    expect(find.text('Hỏi ngân sách'), findsOneWidget);
    expect(find.text('Không tải được lịch sử trò chuyện.'), findsNothing);
  });

  testWidgets('each row is told apart and the open one is marked', (
    tester,
  ) async {
    await _pumpSheet(
      tester,
      _History([
        _session(1, goal: 'Mua xe máy', preview: 'Mình muốn mua xe'),
        _session(2, preview: 'Lập kế hoạch tháng 12'),
        _session(3),
      ]),
      current: 2,
    );

    expect(find.text('Mua xe máy'), findsOneWidget);
    expect(find.text('Lập kế hoạch tháng 12'), findsOneWidget);
    expect(find.text('10:03 13/12/2026'), findsOneWidget);
    final open = tester.widget<ListTile>(
      find.byKey(const ValueKey('chatHistory-2')),
    );
    expect(open.selected, isTrue);
    expect(find.bySemanticsLabel(RegExp('Đang mở')), findsOneWidget);
  });

  testWidgets('scrolling to the end reads the next page', (tester) async {
    final repository = _History([
      for (var id = 1; id <= 25; id++) _session(id, preview: 'Cuộc số $id'),
    ]);
    await _pumpSheet(tester, repository);

    await tester.scrollUntilVisible(
      find.text('Cuộc số 25'),
      200,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.pumpAndSettle();

    expect(repository.offsets, [0, 20]);
    expect(find.byType(CircularProgressIndicator), findsNothing);
  });

  testWidgets('a session that moved between pages is listed once', (
    tester,
  ) async {
    final repository = _Shifting([
      for (var id = 1; id <= 25; id++) _session(id, preview: 'Cuộc số $id'),
    ]);
    await _pumpSheet(tester, repository);

    await tester.scrollUntilVisible(
      find.text('Cuộc số 25'),
      200,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.pumpAndSettle();

    await tester.scrollUntilVisible(
      find.text('Cuộc số 20'),
      -200,
      scrollable: find.byType(Scrollable).first,
    );

    expect(tester.takeException(), isNull);
    expect(find.text('Cuộc số 20'), findsOneWidget);
    // The duplicate counts toward the offset, so the list ends at the total.
    expect(repository.offsets, [0, 20]);
    expect(find.byType(CircularProgressIndicator), findsNothing);
  });

  testWidgets('picking a row reopens that conversation on the chat screen', (
    tester,
  ) async {
    final repository = _History([
      _session(7, goal: 'Mua xe máy'),
      _session(3, preview: 'Cuộc cũ hơn'),
    ]);
    await tester.pumpWidget(
      MaterialApp(home: ChatHomeScreen(repository: repository)),
    );
    await tester.pumpAndSettle();
    expect(find.text('Tin của cuộc 7'), findsOneWidget);

    await tester.tap(find.byTooltip('Lịch sử trò chuyện'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Cuộc cũ hơn'));
    await tester.pumpAndSettle();

    expect(find.text('Lịch sử trò chuyện'), findsNothing);
    expect(find.text('Tin của cuộc 3'), findsOneWidget);
    expect(find.text('Tin của cuộc 7'), findsNothing);
    final field = tester.widget<TextField>(
      find.byKey(const ValueKey('chatMessageField')),
    );
    expect(field.enabled, isTrue);
    await tester.enterText(
      find.byKey(const ValueKey('chatMessageField')),
      'Tiếp tục',
    );
    await tester.tap(find.byIcon(Icons.arrow_upward_rounded));
    await tester.pumpAndSettle();
    expect(repository.sentTo, [3]);
  });
}

/// A server where a new session arrives after the first page was read, so
/// the second page starts with the last row of the first.
class _Shifting extends _History {
  _Shifting(super.stored);

  @override
  Future<ChatSessionPage> sessions({int limit = 20, int offset = 0}) async {
    offsets.add(offset);
    final shift = offset == 0 ? 0 : 1;
    return ChatSessionPage(
      items: stored.skip(offset - shift).take(limit).toList(),
      total: stored.length + shift,
      offset: offset,
    );
  }
}
