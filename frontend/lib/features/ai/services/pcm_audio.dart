import 'dart:typed_data';

Float32List pcm16Samples(Uint8List pcm) {
  if (pcm.isEmpty || pcm.length.isOdd) {
    throw const FormatException('PCM16 audio must contain complete samples');
  }
  final data = ByteData.sublistView(pcm);
  return Float32List.fromList([
    for (var i = 0; i < pcm.length; i += 2)
      data.getInt16(i, Endian.little) / 32768.0,
  ]);
}

/// At 16 kHz, retain 100 ms of pre-roll to protect quiet initial consonants.
/// Long waits before speech change the short-utterance Whisper prediction.
/// Leave pauses, trailing context and the original fallback recording intact.
Float32List speechSamples(Float32List samples) {
  const preRoll = 1600;
  final start = samples.indexWhere((sample) => sample.abs() > 0.005);
  if (start <= preRoll) return samples;
  return Float32List.sublistView(samples, start - preRoll);
}
