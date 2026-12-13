import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/core/network/backend_client.dart';
import 'package:project_one/features/chat/cubit/chat_cubit.dart';
import 'package:project_one/features/chat/data/chat_repository.dart';
import 'package:project_one/features/chat/models/chat_models.dart';

const _goalSlots = BudgetSlots(totalIncome: 8000000, goalName: 'Mua xe máy');

/// A server with stored conversations, newest first.
class _StoredChats implements ChatRepository {
  _StoredChats({this.stored = const [], this.failList = false});

  final List<ChatSession> stored;
  final bool failList;
  int created = 0;
  final List<int> sentTo = [];
  final Map<int, List<ChatMessage>> history = {
    7: const [
      ChatMessage(id: 1, sender: 'user', content: 'Mình muốn mua xe máy'),
      ChatMessage(
        id: 2,
        sender: 'assistant',
        content: 'Bạn muốn đạt mục tiêu trong bao lâu?',
        questions: [
          ChatQuestion(
            question: 'Hạn hoàn thành',
            options: [
              ChatQuestionOption(label: '3 tháng (13/03/2027)'),
              ChatQuestionOption(label: 'Khác'),
            ],
          ),
        ],
      ),
    ],
    3: const [ChatMessage(id: 9, sender: 'user', content: 'Cuộc cũ')],
  };
  Completer<ChatTurn>? pendingTurn;
  /// Holds a history read back: it returns the rows of the moment it was
  /// asked, after the test lets it go.
  Completer<void>? holdHistory;
  Completer<void>? pendingList;
  final List<int> historyReads = [];

  @override
  Future<List<ChatTool>> tools() async => const [];

  @override
  Future<ChatSession> createSession({
    String title = 'Cuộc trò chuyện tư vấn',
  }) async {
    created++;
    return ChatSession(
      id: 100 + created,
      title: title,
      slots: const BudgetSlots(),
    );
  }

  @override
  Future<ChatSessionPage> sessions({int limit = 20, int offset = 0}) async {
    await pendingList?.future;
    if (failList) throw const FinanceApiException('Máy chủ bận.');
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
  Future<List<ChatMessage>> messages(int sessionId) async {
    historyReads.add(sessionId);
    final rows = history[sessionId] ?? const <ChatMessage>[];
    await holdHistory?.future;
    return rows;
  }

  @override
  Future<ChatTurn> send({
    required int sessionId,
    required String message,
  }) async {
    sentTo.add(sessionId);
    final pending = pendingTurn;
    if (pending != null) return pending.future;
    return ChatTurn(
      sessionId: sessionId,
      reply: 'Đã ghi nhận',
      slots: const BudgetSlots(),
    );
  }
}

const _latest = ChatSession(
  id: 7,
  title: 'Cuộc trò chuyện tư vấn',
  slots: _goalSlots,
);
const _older = ChatSession(
  id: 3,
  title: 'Cuộc trò chuyện tư vấn',
  slots: BudgetSlots(),
);

void main() {
  group('opening the chat', () {
    test('resumes the latest conversation instead of creating one', () async {
      final repository = _StoredChats(stored: const [_latest, _older]);
      final cubit = ChatCubit(repository);
      addTearDown(cubit.close);

      await cubit.start();

      expect(repository.created, 0);
      expect(cubit.state.sessionId, 7);
      expect(cubit.state.loading, isFalse);
      expect(cubit.state.slots.goalName, 'Mua xe máy');
      expect(cubit.state.slots.totalIncome, 8000000);
      expect(cubit.state.messages.map((item) => item.content), [
        'Mình muốn mua xe máy',
        'Bạn muốn đạt mục tiêu trong bao lâu?',
      ]);
      // The chips of the stored question come back with the message.
      expect(
        cubit.state.messages.last.questions.single.options.first.label,
        '3 tháng (13/03/2027)',
      );
    });

    test('creates a conversation when there is none yet', () async {
      final repository = _StoredChats();
      final cubit = ChatCubit(repository);
      addTearDown(cubit.close);

      await cubit.start();

      expect(repository.created, 1);
      expect(cubit.state.sessionId, 101);
      expect(cubit.state.error, isNull);
    });

    test('falls back to a new conversation when the list fails', () async {
      final repository = _StoredChats(stored: const [_latest], failList: true);
      final cubit = ChatCubit(repository);
      addTearDown(cubit.close);

      await cubit.start();

      expect(repository.created, 1);
      expect(cubit.state.sessionId, 101);
      expect(cubit.state.loading, isFalse);
      // The composer stays usable: a session exists and nothing is pending.
      expect(cubit.state.sending, isFalse);
    });

    test('a closed screen creates no session', () async {
      final repository = _StoredChats()..pendingList = Completer<void>();
      final cubit = ChatCubit(repository);

      final starting = cubit.start();
      await cubit.close();
      repository.pendingList!.complete();
      await starting;

      expect(repository.created, 0);
    });

    test('a new conversation does not wait for an empty history', () async {
      final repository = _StoredChats(stored: const [_latest]);
      final cubit = ChatCubit(repository);
      addTearDown(cubit.close);
      await cubit.start();

      await cubit.reset();

      expect(repository.historyReads, [7]);
      expect(cubit.state.loading, isFalse);
    });

    test('a new conversation is still a new session', () async {
      final repository = _StoredChats(stored: const [_latest]);
      final cubit = ChatCubit(repository);
      addTearDown(cubit.close);
      await cubit.start();

      await cubit.reset();

      expect(repository.created, 1);
      expect(cubit.state.sessionId, 101);
      expect(cubit.state.messages, isEmpty);
      expect(cubit.state.slots.goalName, isNull);
    });
  });

  group('reopening an earlier conversation', () {
    test('loads its messages and slots and sends into it', () async {
      final repository = _StoredChats(stored: const [_latest, _older]);
      final cubit = ChatCubit(repository);
      addTearDown(cubit.close);
      await cubit.start();

      await cubit.open(_older);

      expect(cubit.state.sessionId, 3);
      expect(cubit.state.slots.goalName, isNull);
      expect(cubit.state.messages.single.content, 'Cuộc cũ');
      await cubit.send('Tiếp tục');
      expect(repository.sentTo, [3]);
    });

    test('drops the turn in flight of the conversation it leaves', () async {
      final repository = _StoredChats(stored: const [_latest, _older]);
      final cubit = ChatCubit(repository);
      addTearDown(cubit.close);
      await cubit.start();
      repository.pendingTurn = Completer<ChatTurn>();

      final sending = cubit.send('Câu đang gửi');
      expect(cubit.state.sending, isTrue);
      await cubit.open(_older);
      repository.pendingTurn!.complete(
        const ChatTurn(
          sessionId: 7,
          reply: 'Câu trả lời của cuộc cũ',
          slots: _goalSlots,
        ),
      );
      await sending;

      expect(repository.sentTo, [7]);
      expect(cubit.state.sessionId, 3);
      expect(cubit.state.sending, isFalse);
      expect(cubit.state.messages.map((item) => item.content), ['Cuộc cũ']);
      expect(cubit.state.slots.goalName, isNull);
    });
  });

  group('while a conversation opens', () {
    test('nothing is sent before its history is shown', () async {
      final repository = _StoredChats(stored: const [_latest, _older]);
      final cubit = ChatCubit(repository);
      addTearDown(cubit.close);
      await cubit.start();
      repository.holdHistory = Completer<void>();

      final opening = cubit.open(_older);
      await cubit.send('Gửi sớm');
      repository.holdHistory!.complete();
      await opening;

      expect(repository.sentTo, isEmpty);
      expect(cubit.state.sessionId, 3);
      expect(cubit.state.messages.map((item) => item.content), ['Cuộc cũ']);
    });

    test('coming back before the answer shows the answer', () async {
      final repository = _StoredChats(stored: const [_latest, _older]);
      final cubit = ChatCubit(repository);
      addTearDown(cubit.close);
      await cubit.start();
      repository.pendingTurn = Completer<ChatTurn>();

      final sending = cubit.send('Câu đang gửi');
      await cubit.open(_older);
      // Reopen while the answer is still on its way; the history read that
      // starts now returns only after the answer arrived.
      repository.holdHistory = Completer<void>();
      final reopening = cubit.open(_latest);
      await Future<void>.delayed(Duration.zero);
      // The server stores the turn, then answers.
      repository.history[7] = [
        ...repository.history[7]!,
        const ChatMessage(id: 3, sender: 'user', content: 'Câu đang gửi'),
        const ChatMessage(id: 4, sender: 'assistant', content: 'Đã trả lời'),
      ];
      repository.pendingTurn!.complete(
        const ChatTurn(sessionId: 7, reply: 'Đã trả lời', slots: _goalSlots),
      );
      await sending;
      repository.holdHistory!.complete();
      await reopening;

      expect(cubit.state.sessionId, 7);
      expect(
        cubit.state.messages.where((item) => item.content == 'Đã trả lời'),
        hasLength(1),
      );
      // The history was read after the answer, never before it.
      expect(repository.historyReads.last, 7);
    });

    test('a message sent after coming back is kept', () async {
      final repository = _StoredChats(stored: const [_latest, _older]);
      final cubit = ChatCubit(repository);
      addTearDown(cubit.close);
      await cubit.start();
      repository.pendingTurn = Completer<ChatTurn>();
      final first = cubit.send('Câu đang gửi');
      await cubit.open(_older);

      final reopening = cubit.open(_latest);
      await Future<void>.delayed(Duration.zero);
      // Nothing can be sent into it while its answer is on its way.
      expect(cubit.state.sessionId, isNull);
      repository.pendingTurn!.complete(
        const ChatTurn(sessionId: 7, reply: 'Đã trả lời', slots: _goalSlots),
      );
      await first;
      await reopening;
      final reads = repository.historyReads.length;
      repository.pendingTurn = Completer<ChatTurn>();

      final second = cubit.send('Câu thứ hai');
      await Future<void>.delayed(Duration.zero);
      expect(cubit.state.messages.last.content, 'Câu thứ hai');
      repository.pendingTurn!.complete(
        const ChatTurn(sessionId: 7, reply: 'Trả lời hai', slots: _goalSlots),
      );
      await second;

      final contents = cubit.state.messages.map((item) => item.content);
      expect(contents.skip(contents.length - 2), ['Câu thứ hai', 'Trả lời hai']);
      expect(cubit.state.sending, isFalse);
      // No read in the background replaced the conversation meanwhile.
      expect(repository.historyReads.length, reads);
    });
  });

  group('the session label', () {
    test('prefers the goal, then the first message, then the time', () {
      expect(_latest.label, 'Mua xe máy');
      expect(
        const ChatSession(
          id: 1,
          title: 'Cuộc trò chuyện tư vấn',
          slots: BudgetSlots(),
          preview: 'Lập kế hoạch tháng 12',
        ).label,
        'Lập kế hoạch tháng 12',
      );
      expect(
        ChatSession(
          id: 1,
          title: 'Cuộc trò chuyện tư vấn',
          slots: const BudgetSlots(),
          updatedAt: DateTime.utc(2026, 12, 13, 17, 5),
        ).label,
        // 17:05 UTC is 00:05 the next day in Vietnam.
        '00:05 14/12/2026',
      );
    });
  });
}
