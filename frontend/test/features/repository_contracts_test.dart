import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/core/network/backend_client.dart';
import 'package:project_one/features/chat/data/chat_repository.dart';
import 'package:project_one/features/community/data/community_repository.dart';
import 'package:project_one/features/finance/data/datasources/finance_remote_data_source.dart';
import 'package:project_one/features/finance/data/repositories/management_repository.dart';

class _Api extends BackendClient {
  final calls = <String>[];
  Map<String, dynamic>? payload;
  Object? response;

  @override
  Future<dynamic> request(
    String method,
    String path, {
    Map<String, dynamic>? body,
    List<int>? bytes,
    String contentType = 'application/json',
  }) async {
    calls.add('$method $path');
    payload = body;
    if (path.startsWith('/transactions?')) {
      final offset = int.parse(Uri.parse(path).queryParameters['offset']!);
      return {
        'items': [
          <String, dynamic>{
            'id': offset + 1,
            'transaction_date': '2026-10-10',
            'amount': '5.25',
          },
        ],
        'total': 2,
      };
    }
    return response;
  }
}

void main() {
  late _Api api;
  setUp(() => api = _Api());

  test(
    'management paginates ledger data, stops on empty pages and uses compound keys',
    () async {
      final repo = BackendManagementRepository(client: api);
      expect((await repo.references('transactions')).map((e) => e['id']), [
        1,
        2,
      ]);
      expect(api.calls, [
        'GET /transactions?limit=100&offset=0',
        'GET /transactions?limit=100&offset=1',
      ]);
      api.response = {'items': [], 'total': 10};
      expect(await repo.references('tags'), isEmpty);
      expect((await repo.page('tags', offset: 30))['total'], 10);
      expect(api.calls.last, 'GET /manage/tags?limit=30&offset=30');
      api.response = [
        {'name': 'tags'},
      ];
      expect((await repo.resources()).single['name'], 'tags');
      expect(repo.key('profile', {}), 'me');
      final key = repo.key('transaction_tags', {
        'transaction_id': 2,
        'tag_id': 3,
      });
      expect(key, '2:3');
      api.response = {'id': 3};
      expect(repo.key('tags', await repo.get('tags', '3')), '3');
      expect((await repo.create('tags', {'name': 'Trip'}))['id'], 3);
      await repo.save('tags', {'name': 'Trip'});
      expect(api.calls.last, 'POST /manage/tags');
      await repo.save('tags', {'name': 'Stay'}, key: '3');
      expect(api.calls.last, 'PATCH /manage/tags/3');
      expect(api.payload, {'name': 'Stay'});
      await repo.delete('transaction_tags', key);
      expect(api.calls.last, 'DELETE /manage/transaction_tags/2:3');
    },
  );

  test(
    'transaction data source decodes paged decimals and account references',
    () async {
      final data = FinanceRemoteDataSource(api: api);
      expect((await data.getTransactions()).map((e) => e.amount), [5.25, 5.25]);
      api.response = <String, dynamic>{
        'id': 7,
        'amount': '23.80',
        'transaction_date': '2026-11-01',
      };
      expect((await data.getTransaction(7)).amount, 23.8);
      api.response = <String, dynamic>{
        'current_balance': '40',
        'monthly_income': 70,
        'monthly_expense': '30.00',
      };
      expect((await data.getOverview()).currentBalance, 40);
      api.response = [
        <String, dynamic>{'id': 9, 'name': 'Travel'},
      ];
      expect((await data.getCategories()).single.name, 'Travel');
      expect((await data.getAccounts()).single.id, 9);
      await data.updateTransaction(7, {'amount': 10});
      expect(api.calls.last, 'PATCH /transactions/7');
      await data.deleteTransaction(7);
      expect(api.calls.last, 'DELETE /transactions/7');
    },
  );

  test(
    'community normalizes plan amounts, captions, likes and comment ownership',
    () async {
      final repo = BackendCommunityRepository(client: api);
      final post = {
        'id': 3,
        'plan_id': 7,
        'total_income': '500.25',
        'start_date': '2026-12-01',
        'groups': [
          {'group_key': 'other', 'daily_amount': '10', 'total_amount': 310},
        ],
      };
      api.response = {
        'items': [post, null],
      };
      final item = (await repo.listPosts(offset: 20)).single;
      expect(api.calls.last, 'GET /community/posts?limit=20&offset=20');
      expect(item.totalIncome, 500.25);
      expect(item.groups.single.totalAmount, 310);
      api.response = {'post': post};
      expect((await repo.publishPlan(7, caption: '  hello  ')).id, 3);
      expect(api.payload, {'plan_id': 7, 'caption': 'hello'});
      await repo.publishPlan(7, caption: '   ');
      expect(api.payload, {'plan_id': 7});
      api.response = {'post_id': 3, 'liked_by_me': true, 'likes_count': 5};
      expect((await repo.toggleLike(3)).likesCount, 5);
      final comment = {
        'id': 1,
        'post_id': 3,
        'content': 'Hi',
        'is_own_comment': true,
        'created_at': '2026-10-01',
      };
      api.response = {'comment': comment};
      expect((await repo.addComment(3, 'Hi')).isOwnComment, isTrue);
      expect(api.payload, {'content': 'Hi'});
      api.response = {
        'items': [comment],
      };
      expect((await repo.listComments(3)).single.content, 'Hi');
      await repo.deletePost(3);
      expect(api.calls.last, 'DELETE /community/posts/3');
    },
  );

  test(
    'chat decodes session pages and preserves question choices and tool results',
    () async {
      final repo = BackendChatRepository(client: api);
      final session = {
        'id': 4,
        'title': 'Plans',
        'slots': {
          'goal': {'name': 'Trip'},
        },
      };
      api.response = <String, dynamic>{'session': session};
      expect((await repo.createSession(title: 'Plans')).id, 4);
      expect(api.payload, {'title': 'Plans'});
      expect((await repo.session(4)).slots.goalName, 'Trip');
      api.response = <String, dynamic>{
        'items': [session],
        'total': 2,
        'offset': 1,
      };
      expect(
        (await repo.sessions(limit: 1, offset: 1)).items.single.title,
        'Plans',
      );
      expect(api.calls.last, 'GET /chat/sessions?limit=1&offset=1');
      api.response = <String, dynamic>{
        'tools': [
          {'name': 'read', 'writes': false},
        ],
      };
      expect((await repo.tools()).single.writes, isFalse);
      final questions = [
        {
          'question': 'Pick',
          'options': [
            {'label': 'Today', 'answer': 'now'},
          ],
        },
      ];
      api.response = <String, dynamic>{
        'items': [
          {'sender': 'assistant', 'questions': questions},
        ],
      };
      expect(
        (await repo.messages(4)).single.questions.single.options.single.answer,
        'now',
      );
      api.response = <String, dynamic>{
        'turn': {
          'session_id': 4,
          'reply': 'ok',
          'tool_calls': [
            {'name': 'read'},
          ],
          'questions': questions,
        },
      };
      final turn = await repo.send(sessionId: 4, message: 'show');
      expect(api.payload, {'session_id': 4, 'message': 'show'});
      expect(turn.toolName, 'read');
      expect(turn.questions.single.question, 'Pick');
    },
  );
}
