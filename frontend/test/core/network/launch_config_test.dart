import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/core/config/supabase_config.dart';
import 'package:project_one/core/network/backend_client.dart';

void main() {
  test('Flutter uses the shared services unless explicitly overridden', () {
    const url = String.fromEnvironment('API_BASE_URL');
    expect(
      BackendClient.baseUrl,
      url.isEmpty
          ? 'https://project1-lpw3.onrender.com'
          : url.replaceFirst(RegExp(r'/+$'), ''),
    );
    expect(
      SupabaseConfig.supabaseUrl,
      const String.fromEnvironment(
        'SUPABASE_URL',
        defaultValue: 'https://wvzceuvziyeppmkrozqk.supabase.co',
      ),
    );
    expect(SupabaseConfig.supabaseAnonKey, isNotEmpty);
  });
}
