#!/usr/bin/env python3
"""Check narration text before any audio is generated.

    python text_precheck.py --manifest clips.json
    python text_precheck.py --text "Chapter 3 costs 5% more." --language en

It costs nothing to run and catches what makes speech engines stumble:

  PROBLEM  digits                     write the number in words, in the language of the text
  PROBLEM  symbols such as % & + @    write the word
  PROBLEM  fewer than three words     very short texts are the ones read in the wrong language
                                      and the ones whose end gets cut (--min-words 0 switches it off)
  PROBLEM  screen text differs        when a clip has "screen_text": the spoken text must begin with
                                      exactly those words; up to --max-carrier extra words may follow
  NOTE     abbreviations, capitals    decide how each one should be said and write it that way
  NOTE     no diacritics at all       in a language that uses them: was the text typed without them?

Audio tags in square brackets and markup in angle brackets are not counted as text.
Exit code: 0 no problems (notes may exist), 1 problems, 2 the input could not be read.
"""
import argparse
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _audio import counted, utf8_stdout  # noqa: E402
from _text import language_code, spoken_text, words  # noqa: E402

SYMBOLS = re.compile(r"[%&+=@#€$£°/\\<>|~^*]")
DOTTED = re.compile(r"(?<![^\W_])(?:[^\W\d_]\.){2,}")
SHORT_WITH_DOT = re.compile(r"(?<![^\W_])[^\W\d_]{1,6}\.(?=\s)")
LETTERS = re.compile(r"(?<![^\W_])[^\W\d_]{2,6}(?![^\W_])")
DIACRITIC_LANGUAGES = {"tr", "de", "fr", "es", "pt", "pl", "cs", "sv", "da", "no", "fi", "hu", "ro", "vi", "sk", "hr"}


def check(text, language="", screen_text=None, min_words=3, max_carrier=4):
    """Return (problems, notes) for one text."""
    problems, notes = [], []
    language = language_code(language)
    plain = spoken_text(text)
    count = len(re.findall(r"[^\W\d_]+", plain))
    digits = re.findall(r"\d+(?:[.,:]\d+)*", plain)
    if digits:
        problems.append(f"digits ({', '.join(dict.fromkeys(digits))}): write them in words")
    symbols = SYMBOLS.findall(plain)
    if symbols:
        problems.append(f"symbols ({' '.join(dict.fromkeys(symbols))}): write the word")
    if min_words and count < min_words:
        problems.append(("no words" if count == 0 else f"only {counted(count, 'word')}") + ": use a short sentence instead")
    # An abbreviation: letters with dots between them ("e.g."), or a short word with a dot that is
    # followed by a lower-case word, so the dot did not end a sentence ("approx. five").
    spans = [match.span() for match in DOTTED.finditer(plain)]
    abbreviations = [match.group(0) for match in DOTTED.finditer(plain)]
    for match in SHORT_WITH_DOT.finditer(plain):
        inside = any(start <= match.start() < end for start, end in spans)
        if not inside and plain[match.end():].lstrip()[:1].islower():
            abbreviations.append(match.group(0))
    abbreviations = list(dict.fromkeys(abbreviations))
    if abbreviations:
        notes.append(f"abbreviations ({', '.join(abbreviations)}): write them the way they should be said")
    capitals = list(dict.fromkeys(token for token in LETTERS.findall(plain) if token.isupper()))
    if capitals:
        notes.append(f"all capitals ({', '.join(capitals)}): spelled letter by letter or read as a word? Write it that way")
    if language in DIACRITIC_LANGUAGES and count >= 6 and plain.isascii():
        notes.append("no accented or special letters in the whole text: check that it was not typed without them")
    if screen_text is not None:
        shown, said = words(screen_text, language), words(text, language)
        if said[:len(shown)] != shown:
            position = next((i for i, (a, b) in enumerate(zip(shown, said)) if a != b), min(len(shown), len(said)))
            problems.append("screen text differs from the spoken text at word "
                            f"{position + 1}: screen \"{' '.join(shown[position:position + 4])}\", "
                            f"spoken \"{' '.join(said[position:position + 4])}\"")
        elif len(said) - len(shown) > max_carrier:
            problems.append(f"{counted(len(said) - len(shown), 'spoken word')} after the end of the screen text (limit {max_carrier})")
    return problems, notes


def main(argv=None):
    utf8_stdout()
    parser = argparse.ArgumentParser(description="Check narration text before any audio is generated.")
    parser.add_argument("--manifest", help="JSON file that lists the clips and their texts")
    parser.add_argument("--text", help="one text to check, instead of a manifest")
    parser.add_argument("--language", default="", help="language code for --text, for example en or tr")
    parser.add_argument("--min-words", type=int, default=3, help="fewest words a text may have (default 3; 0 switches the check off)")
    parser.add_argument("--max-carrier", type=int, default=4, help="extra spoken words allowed after the screen text (default 4)")
    args = parser.parse_args(argv)

    if bool(args.manifest) == bool(args.text):
        print("Pass either --manifest or --text.", file=sys.stderr)
        return 2
    if args.text:
        entries = [("(text)", {"text": args.text, "language": args.language})]
        default_language = args.language
    else:
        try:
            manifest = json.loads(pathlib.Path(args.manifest).read_text(encoding="utf-8"))
            entries = [(clip["file"], clip) for clip in manifest["clips"]]
            if not all(isinstance(clip.get("text"), str) for _, clip in entries):
                raise ValueError("every clip needs \"text\"")
            if not entries:
                raise ValueError("the manifest lists no clips")
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"The manifest cannot be used: {error}", file=sys.stderr)
            return 2
        default_language = manifest.get("language", "")

    with_problems = with_notes = 0
    for name, clip in entries:
        problems, notes = check(clip["text"], clip.get("language") or default_language, clip.get("screen_text"),
                                args.min_words, args.max_carrier)
        with_problems += bool(problems)
        with_notes += bool(notes) and not problems
        if problems or notes:
            print(f"{'PROBLEM' if problems else 'NOTE':<9}{name}")
            for line in problems:
                print(f"    PROBLEM  {line}")
            for line in notes:
                print(f"    note     {line}")
    if with_problems or with_notes:
        print()
    print(f"RESULT: {counted(len(entries), 'text')}: {with_problems} with problems, {with_notes} with notes only, "
          f"{len(entries) - with_problems - with_notes} clean.")
    return 1 if with_problems else 0


if __name__ == "__main__":
    sys.exit(main())
