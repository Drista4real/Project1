import 'package:flutter/material.dart';
import 'package:project_one/core/theme/app_theme.dart';
import 'package:project_one/features/chat/data/chat_repository.dart';
import 'package:project_one/features/chat/models/chat_models.dart';

/// Show the user's earlier conversations; returns the one they picked.
Future<ChatSession?> showChatHistory(
  BuildContext context, {
  required ChatRepository repository,
  int? currentSessionId,
}) {
  return showModalBottomSheet<ChatSession>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    builder: (_) => ChatHistorySheet(
      repository: repository,
      currentSessionId: currentSessionId,
    ),
  );
}

/// The list of earlier conversations, newest first, read page by page.
class ChatHistorySheet extends StatefulWidget {
  const ChatHistorySheet({
    super.key,
    required this.repository,
    this.currentSessionId,
  });

  final ChatRepository repository;

  /// The conversation on screen, marked in the list.
  final int? currentSessionId;

  @override
  State<ChatHistorySheet> createState() => _ChatHistorySheetState();
}

class _ChatHistorySheetState extends State<ChatHistorySheet> {
  static const _pageSize = 20;

  final _items = <ChatSession>[];

  /// The rows the server has sent, duplicates included: the next offset.
  int _offset = 0;
  int _total = 0;
  bool _loading = false;
  bool _failed = false;

  bool get _hasMore => _offset < _total;

  @override
  void initState() {
    super.initState();
    _load();
  }

  /// Read the next page after the sessions already listed.
  Future<void> _load() async {
    if (_loading) return;
    setState(() {
      _loading = true;
      _failed = false;
    });
    try {
      final page = await widget.repository.sessions(
        limit: _pageSize,
        offset: _offset,
      );
      if (!mounted) return;
      setState(() {
        // A session that moved up between two pages is listed once.
        final known = {for (final item in _items) item.id};
        _items.addAll(page.items.where((item) => known.add(item.id)));
        _offset += page.items.length;
        // An empty page ends the list even if the total says otherwise.
        _total = page.items.isEmpty ? _offset : page.total;
        _loading = false;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _failed = true;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return SizedBox(
      height: MediaQuery.sizeOf(context).height * 0.6,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
            child: Text(
              'Lịch sử trò chuyện',
              style: theme.textTheme.titleMedium?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
          Expanded(child: _buildBody(context)),
        ],
      ),
    );
  }

  Widget _buildBody(BuildContext context) {
    if (_items.isEmpty) {
      if (_loading) return const Center(child: _Spinner());
      if (_failed) return _Failure(onRetry: _load);
      return const Center(child: Text('Chưa có cuộc trò chuyện nào.'));
    }
    final trailing = _failed || _hasMore;
    return ListView.builder(
      itemCount: _items.length + (trailing ? 1 : 0),
      itemBuilder: (context, index) {
        if (index < _items.length) return _buildRow(context, _items[index]);
        if (_failed) return _Failure(onRetry: _load);
        // The end of the list came into view: read the next page.
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _load();
        });
        return const Padding(
          padding: EdgeInsets.all(16),
          child: Center(child: _Spinner()),
        );
      },
    );
  }

  Widget _buildRow(BuildContext context, ChatSession session) {
    final current = session.id == widget.currentSessionId;
    final label = session.label;
    final updatedAt = session.updatedAt;
    final time = updatedAt == null ? null : vietnamTime(updatedAt);
    return ListTile(
      key: ValueKey('chatHistory-${session.id}'),
      selected: current,
      leading: const Icon(Icons.chat_bubble_outline_rounded),
      title: Text(label, maxLines: 1, overflow: TextOverflow.ellipsis),
      subtitle: time == null || time == label ? null : Text(time),
      trailing: current
          ? const Icon(Icons.check_circle_rounded, semanticLabel: 'Đang mở')
          : null,
      onTap: () => Navigator.of(context).pop(session),
    );
  }
}

class _Spinner extends StatelessWidget {
  const _Spinner();

  @override
  Widget build(BuildContext context) =>
      const CircularProgressIndicator(color: AppTheme.primaryForestGreen);
}

class _Failure extends StatelessWidget {
  const _Failure({required this.onRetry});

  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.all(16),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          const Text('Không tải được lịch sử trò chuyện.'),
          const SizedBox(height: 8),
          FilledButton.icon(
            onPressed: onRetry,
            icon: const Icon(Icons.refresh_rounded),
            label: const Text('Thử lại'),
          ),
        ],
      ),
    );
  }
}
