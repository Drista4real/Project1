import 'dart:math';
import 'dart:typed_data';
import 'package:flutter_test/flutter_test.dart';
import 'package:project_one/features/ai/models/review_description.dart';
import 'package:project_one/features/ai/services/pcm_audio.dart';
import 'package:project_one/features/ai/services/voice_description.dart';

void main() {
  test(
    'ambiguous speech needs both the opening vowel and a complete amount',
    () {
      Float32List vowel(int frequency) => Float32List.fromList([
        for (var i = 0; i < 3200; i++)
          0.2 * sin(2 * pi * 350 * i / 16000) +
              0.2 * sin(2 * pi * frequency * i / 16000),
      ]);

      final open = vowel(1550);
      const ambiguous = 'em chưa bốn mươi nghìn.';
      expect(
        resolveVoiceDescription(ambiguous, open),
        'ăn trưa bốn mươi nghìn.',
      );
      for (final samples in [vowel(2000), Float32List(0), Float32List(4000)]) {
        expect(resolveVoiceDescription(ambiguous, samples), ambiguous);
      }
      for (final text in [
        'em chưa trả bốn mươi nghìn.',
        'em chưa hai ngày',
        'em chưa 30 nghìn tiền nhà',
        'gửi em chưa năm mươi nghìn',
        'em chưa nhận lương',
        'cơm trưa bốn mươi nghìn',
      ]) {
        expect(resolveVoiceDescription(text, open), text);
      }
    },
  );

  test('leading microphone silence leaves a 100 ms guard before speech', () {
    final samples = Float32List(64000)
      ..[32000] = -0.007
      ..[32001] = 0.45
      ..[62000] = -0.3;
    final trimmed = speechSamples(samples);
    expect(trimmed.length, 33600);
    expect(trimmed[1600], samples[32000]);
    expect(trimmed[1601], samples[32001]);
    expect(trimmed[31600], samples[62000]);
    expect(trimmed.buffer, equals(samples.buffer));
  });

  test('quiet audio, early speech and internal pauses are preserved', () {
    final samples = Float32List(32000);
    expect(speechSamples(samples), same(samples));
    samples[30] = -0.01;
    samples.last = 0.7;
    expect(speechSamples(samples), same(samples));
  });

  test(
    'offline voice restores a missing accent in a known expense before an amount',
    () {
      expect(
        restoreVoiceAccents('an trưa sáu mươi lăm nghìn.'),
        'ăn trưa sáu mươi lăm nghìn.',
      );
      expect(restoreVoiceAccents('cà phe 35k'), 'cà phê 35k');
      expect(
        restoreVoiceAccents('tiền dien năm trăm nghìn'),
        'tiền điện năm trăm nghìn',
      );
    },
  );

  test(
    'no substitution of unrelated words, negations, names or later phrases',
    () {
      for (final text in [
        'em chưa sáu mươi lăm nghìn.',
        'em chưa ăn trưa',
        'an chưa trả tiền',
        'An trưa nay',
        'an trưa nay',
        'ăn trưa năm mươi nghìn',
        'gặp an trưa mai',
        'cá phe 35k',
        '',
      ]) {
        expect(restoreVoiceAccents(text), text);
      }
    },
  );

  test(
    'PCM16 little-endian preserves signed amplitude for offline recognition',
    () {
      final samples = pcm16Samples(
        Uint8List.fromList([0, 128, 0, 0, 255, 127]),
      );
      expect(samples[0], -1);
      expect(samples[1], 0);
      expect(samples[2], closeTo(32767 / 32768, 0.00001));
    },
  );
  test('empty and truncated audio are rejected', () {
    expect(() => pcm16Samples(Uint8List(0)), throwsFormatException);
    expect(() => pcm16Samples(Uint8List(3)), throwsFormatException);
  });
}
