import 'package:flutter_bloc/flutter_bloc.dart';
import 'package:project_one/core/network/backend_client.dart';
import 'package:project_one/features/chat/data/chat_repository.dart';
import 'package:project_one/features/chat/models/chat_models.dart';

/// The state of the conversational canvas.
class ChatState {
  const ChatState({
    this.sessionId,
    this.messages = const [],
    this.slots = const BudgetSlots(),
    this.tools = const [],
    this.assistantAvailable = false,
    this.loading = true,
    this.sending = false,
    this.error,
  });

  final int? sessionId;
  final List<ChatMessage> messages;
  final BudgetSlots slots;
  final List<ChatTool> tools;
  final bool assistantAvailable;
  final bool loading;
  final bool sending;
  final String? error;

  ChatState copyWith({
    int? sessionId,
    List<ChatMessage>? messages,
    BudgetSlots? slots,
    List<ChatTool>? tools,
    bool? assistantAvailable,
    bool? loading,
    bool? sending,
    String? error,
    bool clearError = false,
  }) => ChatState(
    sessionId: sessionId ?? this.sessionId,
    messages: messages ?? this.messages,
    slots: slots ?? this.slots,
    tools: tools ?? this.tools,
    assistantAvailable: assistantAvailable ?? this.assistantAvailable,
    loading: loading ?? this.loading,
    sending: sending ?? this.sending,
    error: clearError ? null : (error ?? this.error),
  );
}

/// Drives the conversational canvas: the session, the messages and the slots.
class ChatCubit extends Cubit<ChatState> {
  ChatCubit(this.repository) : super(const ChatState());

  final ChatRepository repository;

  /// Bumped whenever the screen moves to another conversation, so an answer
  /// still in flight for the one it left is dropped.
  int _epoch = 0;

  bool _stale(int epoch) => isClosed || epoch != _epoch;

  /// The turns still waiting for their answer, by session.
  final Map<int, Future<void>> _inFlight = {};

  /// Load the tool catalog and resume the latest conversation.
  ///
  /// A new conversation is created only when the user has none yet, or when
  /// the list cannot be read: the composer must never stay locked.
  Future<void> start() => _begin(resume: true);

  /// Start a new conversation and drop the collected slots.
  Future<void> reset() => _begin(resume: false);

  Future<void> _begin({required bool resume}) async {
    final epoch = ++_epoch;
    emit(const ChatState());
    final List<ChatTool> tools;
    final ChatSession? latest;
    final ChatSession session;
    try {
      tools = await repository.tools();
      latest = resume ? await _latestSession() : null;
      // A screen that closed or moved on must not leave an empty session.
      if (_stale(epoch)) return;
      session = latest ?? await repository.createSession();
    } catch (error) {
      if (_stale(epoch)) return;
      emit(
        state.copyWith(
          loading: false,
          assistantAvailable: false,
          error: _message(error),
        ),
      );
      return;
    }
    await _show(session, tools, epoch, fresh: latest == null);
  }

  Future<ChatSession?> _latestSession() async {
    try {
      final page = await repository.sessions(limit: 1);
      return page.items.isEmpty ? null : page.items.first;
    } catch (_) {
      // The history is a convenience: start a new conversation instead.
      return null;
    }
  }

  /// Reopen an earlier conversation with its messages and slots.
  ///
  /// A message still waiting for its answer belongs to the conversation the
  /// user leaves; its answer is dropped when it arrives. Coming back to that
  /// conversation waits for the answer, which the server stores before it
  /// replies, so the history read afterwards holds it.
  Future<void> open(ChatSession session) async {
    final epoch = ++_epoch;
    final tools = state.tools;
    // No session id until its history is shown: nothing can be sent into a
    // conversation the screen does not show yet.
    emit(ChatState(tools: tools));
    var shown = session;
    final pending = _inFlight[session.id];
    if (pending != null) {
      await pending;
      if (_stale(epoch)) return;
      try {
        // The answer may have changed the slots.
        shown = await repository.session(session.id);
      } catch (_) {
        // The listed slots are shown; the history still holds the answer.
      }
      if (_stale(epoch)) return;
    }
    await _show(shown, tools, epoch);
  }

  /// Show a conversation once its history is read.
  ///
  /// The session is usable as soon as it exists. The history is a
  /// convenience: a failure to read it must not lock the composer.
  Future<void> _show(
    ChatSession session,
    List<ChatTool> tools,
    int epoch, {
    bool fresh = false,
  }) async {
    var history = const <ChatMessage>[];
    String? error;
    try {
      // A session created a moment ago has no history to read.
      if (!fresh) history = await repository.messages(session.id);
    } catch (failure) {
      error = _message(failure);
    }
    if (_stale(epoch)) return;
    emit(
      ChatState(
        sessionId: session.id,
        messages: history,
        slots: session.slots,
        tools: tools,
        assistantAvailable: true,
        loading: false,
        error: error,
      ),
    );
  }

  /// Send one message and append the assistant's answer.
  Future<void> send(String text) async {
    final message = text.trim();
    if (message.isEmpty || state.sending) return;
    final sessionId = state.sessionId;
    if (sessionId == null) return;
    final epoch = _epoch;

    final pending = ChatMessage(
      id: -DateTime.now().millisecondsSinceEpoch,
      sender: 'user',
      content: message,
    );
    emit(
      state.copyWith(
        messages: [...state.messages, pending],
        sending: true,
        clearError: true,
      ),
    );
    try {
      final reply = repository.send(sessionId: sessionId, message: message);
      final waiting = reply.then<void>((_) {}, onError: (_) {});
      _inFlight[sessionId] = waiting;
      final ChatTurn turn;
      try {
        turn = await reply;
      } finally {
        if (_inFlight[sessionId] == waiting) _inFlight.remove(sessionId);
      }
      if (_stale(epoch)) return;
      emit(
        state.copyWith(
          messages: [
            ...state.messages,
            ChatMessage(
              id: -1,
              sender: 'assistant',
              content: turn.reply,
              toolName: turn.toolName,
              options: turn.options,
              questions: turn.questions,
            ),
          ],
          slots: turn.slots,
          sending: false,
          clearError: true,
        ),
      );
    } catch (error) {
      if (_stale(epoch)) return;
      emit(
        state.copyWith(
          messages: state.messages.where((item) => item.id != pending.id).toList(),
          sending: false,
          error: _message(error),
        ),
      );
    }
  }

  /// Turn an error into a message the user can act on.
  ///
  /// `FinanceApiException.toString()` is already the plain message, so the
  /// prefix check below only covers a wrapped error.
  String _message(Object error) {
    if (error is FinanceApiException) {
      return error.message;
    }
    final text = error.toString();
    if (text.startsWith('FinanceApiException: ')) {
      return text.replaceFirst('FinanceApiException: ', '');
    }
    return 'Không gửi được tin nhắn. Vui lòng thử lại.';
  }
}
