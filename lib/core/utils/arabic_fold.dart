/// Spelling-insensitive form of an Arabic/English name for search: drops
/// diacritics and tatweel, folds alef/ta-marbuta/alef-maqsura variants and case.
/// "الاميريه" and "الأميرية" fold to the same string. Mirrors the web's search.
String foldArabic(String s) => s
    .replaceAll(RegExp('[ً-ْٰـ]'), '')
    .replaceAll(RegExp('[أإآٱ]'), 'ا')
    .replaceAll('ة', 'ه')
    .replaceAll('ى', 'ي')
    .toLowerCase()
    .trim();
