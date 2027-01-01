// Only restore whole phrases with a clear meaning in a transaction. Single
// syllables like "ban" or "tra" and unfamiliar names are left for the user.
const _phrases = {
  'cat toc': 'cắt tóc',
  'goi dau': 'gội đầu',
  'lam toc': 'làm tóc',
  'nhuom toc': 'nhuộm tóc',
  'an sang': 'ăn sáng',
  'an trua': 'ăn trưa',
  'an toi': 'ăn tối',
  'an vat': 'ăn vặt',
  'com trua': 'cơm trưa',
  'com tam': 'cơm tấm',
  'bun bo': 'bún bò',
  'banh mi': 'bánh mì',
  'ca phe': 'cà phê',
  'tra sua': 'trà sữa',
  'di cho': 'đi chợ',
  'sieu thi': 'siêu thị',
  'do xang': 'đổ xăng',
  'gui xe': 'gửi xe',
  'sua xe': 'sửa xe',
  've xe': 'vé xe',
  'xe buyt': 'xe buýt',
  'tien nha': 'tiền nhà',
  'tien tro': 'tiền trọ',
  'tien dien': 'tiền điện',
  'tien nuoc': 'tiền nước',
  'dien nuoc': 'điện nước',
  'hoc phi': 'học phí',
  'kham benh': 'khám bệnh',
  'mua thuoc': 'mua thuốc',
  'mua sam': 'mua sắm',
  'quan ao': 'quần áo',
  've phim': 'vé phim',
  'sinh nhat': 'sinh nhật',
  'nhan luong': 'nhận lương',
  'tien luong': 'tiền lương',
  'tien mat': 'tiền mặt',
  'chuyen khoan': 'chuyển khoản',
};

final _phrasePattern = RegExp(
  r'(?<![\p{L}\p{M}\p{N}_#@])(?:' +
      _phrases.keys.join('|') +
      r')(?![\p{L}\p{M}\p{N}_])',
  caseSensitive: false,
  unicode: true,
);
final _thousands = RegExp(
  r'(?<![\p{L}\p{N}_#@])(\d+(?:[.,]\d+)?)k(?![\p{L}\p{N}_])',
  unicode: true,
);

String reviewDescription(String text) {
  final restored = text.replaceAllMapped(_phrasePattern, (match) {
    final original = match[0]!;
    final lower = original.toLowerCase();
    final accented = _phrases[lower];
    if (accented == null || original == lower) return accented ?? original;
    return List.generate(
      accented.length,
      (i) => original[i] == lower[i] ? accented[i] : accented[i].toUpperCase(),
    ).join();
  });
  return restored.replaceAllMapped(_thousands, (match) => '${match[1]}K');
}

// A local recognizer may return only one accented word in a known phrase.
// Only complete that accent before an amount. Never replace sound-alikes.
final _voicePhrases = <String, String>{
  for (final phrase in _phrases.entries)
    if (phrase.key.split(' ') case [final first, final second])
      if (phrase.value.split(' ') case [final left, final right]) ...{
        '$first $right': phrase.value,
        '$left $second': phrase.value,
      },
};

final _voicePrefix = RegExp(
  r'^(\p{L}+ \p{L}+) (?=\d|(?:một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|trăm|nghìn|ngàn|triệu)(?:\s|$))',
  unicode: true,
);

String restoreVoiceAccents(String transcript) {
  final match = _voicePrefix.firstMatch(transcript);
  if (match == null) return transcript;
  final phrase = _voicePhrases[match[1]];
  if (phrase == null) return transcript;
  return phrase + transcript.substring(match[1]!.length);
}
