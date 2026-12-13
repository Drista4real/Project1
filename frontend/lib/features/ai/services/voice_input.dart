import 'dart:typed_data';

/// Valid captured speech that the on-device recognizer could not transcribe.
class UntranscribedAudio implements Exception {
  const UntranscribedAudio(this.pcm);
  final Uint8List pcm;
}

abstract interface class VoiceInput {
  bool get supported;
  Future<void> start();
  Future<String> stop();
  Future<void> cancel();
  Future<void> dispose();
}

class VoiceInputException implements Exception {
  const VoiceInputException(this.message);
  final String message;
  @override
  String toString() => message;
}
