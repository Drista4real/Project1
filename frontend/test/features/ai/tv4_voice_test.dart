import 'dart:async';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:record/record.dart';
import 'package:project_one/features/ai/services/voice_input_native.dart';
import 'package:project_one/features/ai/services/voice_input.dart';

class _Recorder extends RecordPlatform {
  bool allowed = true, fail = false;
  int starts = 0, cancels = 0;
  final pcm = StreamController<Uint8List>.broadcast();
  @override
  Future<void> create(String id) async {}
  @override
  Future<bool> hasPermission(String id, {bool request = true}) async => allowed;
  @override
  Future<Stream<Uint8List>> startStream(String id, RecordConfig config) async {
    if (fail) throw StateError('test hardware failure');
    starts++;
    expect(config.numChannels, 1);
    expect(config.sampleRate, 16000);
    expect(config.encoder, AudioEncoder.pcm16bits);
    return pcm.stream;
  }

  @override
  Stream<RecordState> onStateChanged(String id) => const Stream.empty();
  @override
  Future<String?> stop(String id) async => null;
  @override
  Future<void> cancel(String id) async {
    cancels++;
  }

  @override
  Future<void> dispose(String id) async {
    await pcm.close();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late _Recorder device;
  late OfflineVoiceInput voice;
  late RecordPlatform original;
  setUp(() {
    original = RecordPlatform.instance;
    device = _Recorder();
    RecordPlatform.instance = device;
    voice = OfflineVoiceInput();
  });
  tearDown(() async {
    try {
      await voice.dispose();
    } finally {
      RecordPlatform.instance = original;
    }
  });
  Matcher problem(String s) => throwsA(
    isA<VoiceInputException>().having((e) => e.message, 'message', contains(s)),
  );
  test('TV4 denied permission does not open audio', () async {
    device.allowed = false;
    await expectLater(voice.start(), problem('quyền micro'));
    expect(device.starts, 0);
    expect(await voice.stop(), '');
  });
  test(
    'TV4 stream failure cancels once, retry starts once, cancel clears capture',
    () async {
      device.fail = true;
      await expectLater(voice.start(), problem('Không thể bật micro'));
      expect(device.cancels, 1);
      device.fail = false;
      await voice.start();
      await voice.start();
      expect(device.starts, 1);
      await voice.cancel();
      expect(device.cancels, 2);
      expect(await voice.stop(), '');
    },
  );
  test('TV4 UI05-07 silence is rejected without invoking ASR', () async {
    await voice.start();
    final activity = voice.activity.first;
    device.pcm.add(Uint8List(10000));
    await activity.timeout(const Duration(seconds: 3));
    await expectLater(voice.stop(), problem('Không thu được tiếng nói'));
    expect(await voice.stop(), '');
  });
}
