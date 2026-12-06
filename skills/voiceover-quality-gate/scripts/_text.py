"""Text helpers for the voiceover quality gate: bring the written text and the heard text into
one form, then compare them word by word. Standard library only."""
import difflib
import re
import unicodedata

TAG = re.compile(r"\[[^\[\]\n]{1,60}\]")            # audio tags such as [whispers] or [pause]
MARKUP = re.compile(r"<[^<>\n]{1,200}>")            # SSML and break markup
WORD = re.compile(r"[^\W_]+")
NUMBER = re.compile(r"(?<![^\W_])\d{1,3}(?:[.,]\d{3})+(?![^\W_])|(?<![^\W_])\d+(?:[.,]\d+)?(?![^\W_])")

_EN_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
            "fifteen sixteen seventeen eighteen nineteen").split()
_EN_TENS = "x x twenty thirty forty fifty sixty seventy eighty ninety".split()
_TR_ONES = "sıfır bir iki üç dört beş altı yedi sekiz dokuz".split()
_TR_TENS = "x on yirmi otuz kırk elli altmış yetmiş seksen doksan".split()
_CIRCUMFLEX = str.maketrans("âîûÂÎÛ", "aiuAIU")
_THREE_TO_TWO = {"eng": "en", "tur": "tr", "deu": "de", "ger": "de", "fra": "fr", "fre": "fr", "spa": "es",
                 "ita": "it", "por": "pt", "nld": "nl", "dut": "nl", "pol": "pl", "rus": "ru", "ara": "ar",
                 "arb": "ar", "jpn": "ja", "kor": "ko", "zho": "zh", "cmn": "zh", "chi": "zh", "swe": "sv",
                 "dan": "da", "nor": "no", "nob": "no", "nno": "no", "fin": "fi", "ces": "cs", "cze": "cs",
                 "ell": "el", "gre": "el", "hun": "hu", "ron": "ro", "rum": "ro", "ukr": "uk", "hin": "hi"}


_TWO_TO_THREE = {"en": "eng", "tr": "tur", "de": "deu", "fr": "fra", "es": "spa", "it": "ita", "pt": "por", "nl": "nld",
                 "pl": "pol", "ru": "rus", "ar": "ara", "ja": "jpn", "ko": "kor", "zh": "zho", "sv": "swe", "da": "dan",
                 "no": "nor", "fi": "fin", "cs": "ces", "el": "ell", "hu": "hun", "ro": "ron", "uk": "ukr", "hi": "hin"}
# Languages whose numbers can be spelled out: thousands mark, decimal mark, the word said for the decimal mark.
# A new language needs a line here and a branch in number_to_words.
NUMBER_LANGUAGES = {"en": (",", ".", "point"), "tr": (".", ",", "virgül")}


def three_letter_code(code):
    """'en' -> 'eng'. Empty when the language is not in the table, so that no wrong hint is sent."""
    return _TWO_TO_THREE.get(language_code(code), "")


# Further codes for languages in the table, used only to decide whether two codes name one
# language: the two written forms of Norwegian, and the retired codes for Romanian.
_OTHER_CODES = {"nb": "no", "nn": "no", "mo": "ro", "mol": "ro"}


def _plain(code):
    """'EN-us' -> 'en': lower case, without the region."""
    return (code or "").strip().lower().replace("_", "-").split("-")[0]


def language_code(code):
    """Bring codes such as 'en', 'EN-us' and 'eng' to a two-letter form where one is known."""
    code = _plain(code)
    return _THREE_TO_TWO.get(code, code)


def same_language(first, second):
    """Do two language codes name one language? True, False, or None when that cannot be told.

    Codes in the table are compared by language, so 'tr' and 'tur' are the same, and so are the
    other two-letter codes and the retired codes of the table's languages ('nb', 'nn', 'mo',
    'mol'). A code that is in neither list is taken to be none of the table's languages, so it
    differs from every code that is.
    Two codes outside the table are compared as written when they have the same length. One with
    two letters and one with three cannot be compared: the answer is None. It is also None when
    a code is missing."""
    first, second = _plain(first), _plain(second)
    if not first or not second:
        return None
    known = dict(_THREE_TO_TWO, **_OTHER_CODES, **{two: two for two in _THREE_TO_TWO.values()})
    if first in known or second in known:
        return known.get(first) == known.get(second)
    if len(first) == len(second):
        return first == second
    return None


def number_to_words(number, language):
    """Whole numbers below one million in English or Turkish. Returns None for anything else."""
    if number < 0 or number >= 1_000_000:
        return None
    if language == "en":
        def say(n):
            if n < 20:
                return _EN_ONES[n]
            if n < 100:
                return _EN_TENS[n // 10] + ("" if n % 10 == 0 else " " + _EN_ONES[n % 10])
            if n < 1000:
                return _EN_ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + say(n % 100))
            return say(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + say(n % 1000))
        return say(number)
    if language == "tr":
        def say(n):
            if n < 10:
                return _TR_ONES[n]
            if n < 100:
                return _TR_TENS[n // 10] + ("" if n % 10 == 0 else " " + _TR_ONES[n % 10])
            if n < 1000:
                head = "yüz" if n // 100 == 1 else _TR_ONES[n // 100] + " yüz"
                return head + ("" if n % 100 == 0 else " " + say(n % 100))
            head = "bin" if n // 1000 == 1 else say(n // 1000) + " bin"
            return head + ("" if n % 1000 == 0 else " " + say(n % 1000))
        return say(number)
    return None


def _spell_number(match, language):
    raw = match.group(0)
    group_mark, decimal_mark, decimal_word = NUMBER_LANGUAGES[language]
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", raw) and group_mark in raw and decimal_mark not in raw:
        raw = raw.replace(group_mark, "")
    whole, _, fraction = raw.replace(",", ".").partition(".")
    if not whole.isdigit():
        return match.group(0)
    words = number_to_words(int(whole), language)
    if words is None:
        return match.group(0)
    if fraction:
        digits = " ".join(number_to_words(int(digit), language) for digit in fraction)
        return f" {words} {decimal_word} {digits} "
    return f" {words} "


def lower(text, language):
    if language == "tr":
        text = text.replace("I", "ı").replace("İ", "i")
    text = unicodedata.normalize("NFC", text.lower())
    return text.replace("i̇", "i")


def spoken_text(text):
    """The words a voice is expected to say: audio tags and markup removed, line breaks as spaces."""
    text = MARKUP.sub(" ", TAG.sub(" ", text))
    return " ".join(text.split())


def words(text, language="", ignore=()):
    """Normalised word list: tags out, numbers spelled (English, Turkish), lower case, no punctuation."""
    language = language_code(language)
    text = spoken_text(text)
    if language in NUMBER_LANGUAGES:
        text = NUMBER.sub(lambda match: _spell_number(match, language), text)
    else:
        text = re.sub(r"(?<=\d)[.,](?=\d{3}(?!\d))", "", text)     # 4.870 and 4,870 -> 4870; digits stay digits
    text = lower(text, language)
    if language == "tr":
        text = text.translate(_CIRCUMFLEX)
    text = re.sub(r"(?<=[^\W_])['’`](?=[^\W_])", "", text)       # don't -> dont, Ali'nin -> alinin
    skip = {lower(item, language) for item in ignore}
    result = [word for word in WORD.findall(text) if word not in skip]
    if language == "en":
        # "eight hundred and seventy" and "eight hundred seventy" are the same number.
        result = [word for index, word in enumerate(result)
                  if not (word == "and" and index > 0 and result[index - 1] in ("hundred", "thousand"))]
    return result


def alias_table(aliases, language=""):
    """Turn {"harbor": "harbour"} into a lookup of normalised single words. Returns (table, rejected keys)."""
    table, rejected = {}, []
    for source, target in (aliases or {}).items():
        left, right = words(str(source), language), words(str(target), language)
        if len(left) == 1 and len(right) == 1:
            table[left[0]] = right[0]
        else:
            rejected.append(str(source))
    return table, rejected


def same_spelling(word_list, table):
    """Bring every word to its alias target. Applied to the text and to what was heard alike, so
    the lists stay the same length and a word that really is in the text still equals itself."""
    return [table.get(word, word) for word in word_list]


def compare(expected, heard):
    """Return (word ratio, character ratio, differences). A difference is the index ranges
    (start, end) in the expected list and (start, end) in the heard list."""
    matcher = difflib.SequenceMatcher(None, expected, heard, autojunk=False)
    differences = [(i1, i2, j1, j2) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"]
    characters = difflib.SequenceMatcher(None, " ".join(expected), " ".join(heard), autojunk=False).ratio()
    return matcher.ratio(), characters, differences
