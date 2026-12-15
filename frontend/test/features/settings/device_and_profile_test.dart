import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/profile/screens/edit_profile_screen.dart';
import 'package:project_one/features/settings/cubit/app_preferences.dart';
import 'package:project_one/features/settings/screens/settings_screen.dart';
import 'package:project_one/features/settings/services/daily_reminder.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../helpers/device_settings.dart';
import '../../helpers/settings_repository.dart';
import '../../helpers/supabase_test_setup.dart';

class _Unavailable extends SettingsRepository {
  bool failRead = true;

  @override
  Future<Map<String, dynamic>> get(String resource, String key) async {
    if (failRead) throw StateError('offline');
    return {
      'full_name': 'An',
      'monthly_savings_target': 45.5,
      'avatar_url': 'preset:leaf',
    };
  }

  @override
  Future<void> save(
    String resource,
    Map<String, dynamic> values, {
    String? key,
  }) async {
    throw StateError('offline');
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  configureTestSupabase();

  testWidgets(
    'Android reminder cancellation survives a denied permission and can be rescheduled',
    (tester) async {
      const notifications = MethodChannel(
        'dexterous.com/flutter/local_notifications',
      );
      const zone = MethodChannel('flutter_timezone');
      final messenger = tester.binding.defaultBinaryMessenger;
      final calls = <MethodCall>[];
      messenger.setMockMethodCallHandler(
        zone,
        (call) async => 'Asia/Ho_Chi_Minh',
      );
      messenger.setMockMethodCallHandler(notifications, (call) async {
        calls.add(call);
        return call.method != 'requestNotificationsPermission';
      });
      addTearDown(() {
        messenger.setMockMethodCallHandler(zone, null);
        messenger.setMockMethodCallHandler(notifications, null);
      });
      AndroidFlutterLocalNotificationsPlugin.registerWith();
      final reminder = DailyReminder();
      await expectLater(reminder.schedule('08:30'), throwsStateError);
      expect(calls.last.method, 'cancel');
      await reminder.schedule('21:15', requestPermission: false);
      expect(calls.last.method, 'zonedSchedule');
      expect(calls.last.arguments['id'], DailyReminder.notificationId);
      expect(calls.last.arguments['timeZoneName'], 'Asia/Ho_Chi_Minh');
      expect(calls.last.arguments['scheduledDateTime'], contains('21:15'));
      await reminder.cancel();
      expect(calls.last.method, 'cancel');
      expect(calls.where((c) => c.method == 'initialize'), hasLength(1));
    },
  );

  testWidgets(
    'profile load failure is visible and invalid avatar links never reach save',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(700, 1600));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      final repo = _Unavailable();
      Future<void> open() async {
        await tester.pumpWidget(
          MaterialApp(
            home: EditProfileScreen(key: UniqueKey(), repository: repo),
          ),
        );
        await tester.pumpAndSettle();
      }

      await open();
      expect(find.textContaining('Không tải được hồ sơ'), findsOneWidget);
      repo.failRead = false;
      await open();
      expect(find.text('45.5'), findsOneWidget);
      await tester.tap(find.text('Chữ cái'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Dùng link ảnh riêng (URL)'));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const ValueKey('profile-avatar-url-field')),
        'wrong',
      );
      final save = find.byKey(const ValueKey('profile-save-button'));
      await tester.tap(save);
      await tester.pumpAndSettle();
      expect(find.textContaining('Link ảnh cần'), findsOneWidget);
      await tester.tap(find.byTooltip('Xóa link'));
      await tester.pumpAndSettle();
      await tester.tap(save);
      await tester.pumpAndSettle();
      expect(find.textContaining('Không lưu được thay đổi'), findsOneWidget);
      expect(find.text('An'), findsWidgets);
    },
  );

  testWidgets(
    'settings preserve selected reminder, allow filtering and handle empty export',
    (tester) async {
      await tester.binding.setSurfaceSize(const Size(650, 2350));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      SharedPreferences.setMockInitialValues({});
      final reminders = FakeDailyReminder();
      final prefs = AppPreferences(
        reminders: reminders,
        security: FakeDeviceSecurity(),
      );
      await prefs.loadUser('fixture');
      addTearDown(prefs.dispose);
      await tester.pumpWidget(
        MaterialApp(
          home: SettingsScreen(
            repository: SettingsRepository(),
            preferences: prefs,
          ),
        ),
      );
      await tester.pumpAndSettle();
      Future<void> tap(String text) async {
        await tester.tap(find.text(text).first);
        await tester.pumpAndSettle();
      }

      await tap('An');
      expect(find.byType(EditProfileScreen), findsOneWidget);
      Navigator.of(tester.element(find.byType(EditProfileScreen))).pop();
      await tester.pumpAndSettle();
      await tap('Tuần này');
      await tap('Tùy chọn');
      expect(find.byType(DateRangePickerDialog), findsOneWidget);
      Navigator.of(tester.element(find.byType(DateRangePickerDialog))).pop(
        DateTimeRange(start: DateTime(2026, 1, 1), end: DateTime(2026, 1, 5)),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('1/1/2026'), findsOneWidget);
      await tap('Chọn giờ nhắc');
      expect(find.byType(TimePickerDialog), findsOneWidget);
      await tap('OK');
      expect(reminders.scheduled, '20:30:00');
      await tester.tap(find.byType(Switch).first);
      await tester.pumpAndSettle();
      expect(reminders.scheduled, isNull);
      await tap('Xuất báo cáo Excel / PDF');
      expect(find.text('Không có giao dịch phù hợp để xuất.'), findsOneWidget);
    },
  );
}
