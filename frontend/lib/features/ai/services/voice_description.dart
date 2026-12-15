import 'dart:math' as math;
import 'dart:typed_data';

import '../models/review_description.dart';

// Limit the lunch ambiguity to a short description followed by a standalone
// price. Never rewrite a sentence containing a verb, recipient or other notes.
final _mealPrice = RegExp(
  r'^(?:em|an|ăn) (?:chưa|trưa|trượt) ('
  r'(?:(?:một|hai|ba|bốn|tư|năm|lăm|sáu|bảy|tám|chín|mười|mươi|trăm|lẻ|linh|mốt|\d+) )+'
  r'(?:(?:nghìn|ngàn|triệu)(?: đồng)?|đồng)[.!]?)$',
);

String resolveVoiceDescription(String text, Float32List samples) {
  final restored = restoreVoiceAccents(text);
  if (restored != text) return restored;
  final match = _mealPrice.firstMatch(text);
  if (match == null || !_hasOpenVowel(samples)) return text;
  return 'ăn trưa ${match[1]}';
}

// Conservative acoustic check for the initial vowel of ăn vs em. On the
// Vietnamese synthetic speech samples in #173, the former has a strong
// second formant around 1.5 kHz and the latter near 2 kHz. Require separation
// in three consecutive frames. Uncertain speech keeps the ASR result.
bool _hasOpenVowel(Float32List samples) {
  final onset = samples.indexWhere((value) => value.abs() > 0.005);
  const frameSize = 320; // 20 ms at 16 kHz, 50 Hz per bin.
  if (onset < 0 || onset + 160 + 3 * frameSize > samples.length) return false;
  for (var i = 0; i < 3; i++) {
    final start = onset + 160 + i * frameSize;
    final frame = Float32List.sublistView(samples, start, start + frameSize);
    final energy = frame.fold<double>(0, (sum, x) => sum + x * x);
    final lower = _bandEnergy(frame, 26, 35);
    final upper = _bandEnergy(frame, 37, 46);
    if (energy < 0.01 || lower < 0.2 * energy || lower < 5 * upper) {
      return false;
    }
  }
  return true;
}

// Goertzel recurrence for the positive-frequency bins in a small band.
double _bandEnergy(Float32List frame, int first, int last) {
  var power = 0.0;
  for (var bin = first; bin <= last; bin++) {
    final coefficient = 2 * math.cos(2 * math.pi * bin / frame.length);
    var a = 0.0, b = 0.0;
    for (final sample in frame) {
      final next = sample + coefficient * a - b;
      b = a;
      a = next;
    }
    power += a * a + b * b - coefficient * a * b;
  }
  return 2 * power / frame.length;
}
