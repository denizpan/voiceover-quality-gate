#!/usr/bin/env python3
"""Listen to generated speech with a speech-to-text engine and compare it with the written text.

    python transcript_check.py --manifest clips.json --engine whisper --model small
    python transcript_check.py --manifest clips.json --engine scribe --repeat 2
    python transcript_check.py --manifest clips.json --engine file --transcripts heard.json

Engines
  whisper  faster-whisper on this computer (pip install faster-whisper). No key, no upload.
  scribe   ElevenLabs Speech to Text. Needs ELEVENLABS_API_KEY in the environment; uploads the
           audio and uses credits.
  file     no listening: reads transcripts you made with any other tool. The audio is not opened;
           only that each file exists and is not empty is checked. A file that cannot be decoded
           passes here; the tail and level checks report it as NOT MEASURED.

Two ways of judging, chosen per clip ("mode" in the manifest, or by length):
  narration  (12 words or more) the words are compared in order. FAIL when two or more words in
             a row are missing or added, or when the word match is below 0.97.
  clip       (shorter) FAIL when the character match is below 0.6, or a word of three or more
             letters from the text was not heard, or a clip under two seconds was heard as
             another language. The two language codes are compared through a table of common
             languages. When neither code is in the table and one has two letters and the other
             three, they are not compared, and a note under the clip says so.

Verdicts: PASS, FAIL, EXCEPTION (listed in the exceptions file), NOT MEASURED (engine error,
missing file; never a verdict about the audio).
Exit code: 0 all passed, 1 at least one FAIL, 2 nothing failed but something was not measured.

A transcript shows which words can be understood. It does not show that a name, a stress or a
tone is right. Listen before publishing.
"""
import argparse
import http.client
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _audio import NotMeasured, counted, utf8_stdout  # noqa: E402
from _text import alias_table, compare, language_code, same_language, same_spelling, three_letter_code, words  # noqa: E402

NARRATION_MIN_WORDS = 12
NARRATION_RATIO = 0.97
NARRATION_BLOCK = 2
CLIP_RATIO = 0.6
CLIP_WORD_LETTERS = 3
CLIP_SHORT_SECONDS = 2.0
SCRIBE_URL = "https://api.elevenlabs.io/v1/speech-to-text"


class Whisper:
    def __init__(self, model, model_dir):
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise NotMeasured("the whisper engine needs the faster-whisper package: pip install faster-whisper")
        try:
            self.model = WhisperModel(model, device="cpu", compute_type="int8",
                                      download_root=model_dir, local_files_only=bool(model_dir))
        except Exception as error:  # the library raises several unrelated types here
            raise NotMeasured(f"the whisper model could not be loaded ({error})")

    def listen(self, path, language, name=None):
        try:
            segments, info = self.model.transcribe(str(path), language=language or None, beam_size=5)
            text = " ".join(segment.text.strip() for segment in segments)
        except Exception as error:
            raise NotMeasured(f"whisper failed on this file ({error})")
        return {"text": text, "language": info.language, "duration": float(info.duration or 0)}


class Scribe:
    def __init__(self, model):
        self.key = os.environ.get("ELEVENLABS_API_KEY")
        self.model = model
        if not self.key:
            raise NotMeasured("the scribe engine needs ELEVENLABS_API_KEY in the environment")

    def listen(self, path, language, name=None):
        boundary = uuid.uuid4().hex
        parts = []

        def field(name, value):
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())

        field("model_id", self.model)
        field("tag_audio_events", "false")
        hint = three_letter_code(language)      # the service is sent the three-letter form, as in production
        if hint:
            field("language_code", hint)
        try:
            audio = path.read_bytes()
        except OSError as error:
            raise NotMeasured(f"the file could not be read ({error.strerror or error})")
        parts.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{path.name}\"\r\n"
                      "Content-Type: application/octet-stream\r\n\r\n").encode() + audio + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        request = urllib.request.Request(SCRIBE_URL, data=b"".join(parts), headers={
            "xi-api-key": self.key, "Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raise NotMeasured(f"the speech-to-text service returned HTTP {error.code}")
        except (urllib.error.URLError, TimeoutError, ValueError, OSError, http.client.HTTPException) as error:
            raise NotMeasured(f"the speech-to-text service could not be reached ({error})")
        if not isinstance(payload, dict) or "text" not in payload:
            raise NotMeasured("the speech-to-text service returned no text field")
        duration = max((word.get("end") or 0 for word in payload.get("words") or [{}]), default=0)
        return {"text": payload.get("text") or "", "language": payload.get("language_code") or "", "duration": float(duration)}


class FromFile:
    """Transcripts made elsewhere. A list of entries for one file stands for successive listenings."""

    def __init__(self, transcripts):
        self.transcripts = transcripts
        self.calls = {}

    def listen(self, path, language, name=None):
        for key in (name, path.as_posix(), path.name):
            if key is not None and key in self.transcripts:
                entry = self.transcripts[key]
                if isinstance(entry, list):
                    if not entry:
                        break
                    turn = self.calls.get(key, 0)
                    self.calls[key] = turn + 1
                    entry = entry[min(turn, len(entry) - 1)]
                if isinstance(entry, str):
                    return {"text": entry, "language": "", "duration": 0.0}
                return {"text": entry.get("text", ""), "language": entry.get("language", ""),
                        "duration": float(entry.get("duration") or 0)}
        raise NotMeasured("no transcript for this file in the transcripts file")


def judge(clip, heard, defaults):
    """Return (passed, mode, lines) for one clip and one transcript."""
    language = language_code(clip.get("language") or defaults.get("language") or "")
    ignore = list(defaults.get("ignore_words") or []) + list(clip.get("ignore_words") or [])
    aliases = dict(defaults.get("aliases") or {})
    aliases.update(clip.get("aliases") or {})
    table, rejected = alias_table(aliases, language)
    written = words(clip["text"], language, ignore)
    said = words(heard["text"], language, ignore)
    # Both sides are brought to one spelling for the comparison; the report shows the words as they were.
    expected, got = same_spelling(written, table), same_spelling(said, table)
    mode = clip.get("mode") or defaults.get("mode") or ("narration" if len(expected) >= NARRATION_MIN_WORDS else "clip")
    word_ratio, character_ratio, differences = compare(expected, got)
    lines, passed = [], True
    if rejected:
        lines.append(f"aliases must be single words; not used: {', '.join(rejected)}")
    if not expected:
        return False, mode, ["the text has no words to compare"]
    if mode == "narration":
        blocks = False
        for i1, i2, j1, j2 in differences:
            bad = i2 - i1 >= NARRATION_BLOCK or j2 - j1 >= NARRATION_BLOCK
            blocks = blocks or bad
            before = " ".join(written[max(0, i1 - 3):i1])
            lines.append(f"{'FAIL   ' if bad else 'differs'} after \"{before}\": text has \"{' '.join(written[i1:i2]) or '-'}\", "
                         f"heard \"{' '.join(said[j1:j2]) or '-'}\"")
        if blocks:
            passed = False
        if word_ratio < NARRATION_RATIO:
            passed = False
            lines.insert(0, f"word match {word_ratio:.3f} is below {NARRATION_RATIO}")
            if not blocks:
                lines.append("only single words differ: if the audio is right and the speech-to-text engine merely spells or hears a word "
                             "its own way, add the pair to \"aliases\" in the manifest; if not, the clip is wrong")
    else:
        if character_ratio < CLIP_RATIO:
            passed = False
            lines.append(f"character match {character_ratio:.2f} is below {CLIP_RATIO}")
        heard_words = set(got)
        unheard = [shown for shown, word in zip(written, expected)
                   if len(shown) >= CLIP_WORD_LETTERS and word not in heard_words]
        if unheard:
            passed = False
            lines.append(f"not heard: {', '.join(dict.fromkeys(unheard))}")
        heard_language = language_code(heard.get("language"))
        duration = heard.get("duration") or 0
        if language and heard_language and 0 < duration < CLIP_SHORT_SECONDS:
            same = same_language(language, heard_language)
            if same is False:
                passed = False
                lines.append(f"a {duration:.1f} s clip was heard as '{heard_language}', the text is '{language}'")
            elif same is None:
                # Neither code is in the table, and one has two letters and the other three.
                lines.append(f"note: language not compared. The clip was heard as '{heard_language}' and the text is "
                             f"'{language}'; the script cannot tell whether these name the same language. "
                             "To have them compared, add the language to _THREE_TO_TWO and _TWO_TO_THREE in _text.py.")
    if not passed or any(line.startswith("differs") for line in lines):
        lines.append(f"heard: {heard['text'].strip()}")
    return passed, mode, lines


def main(argv=None):
    utf8_stdout()
    parser = argparse.ArgumentParser(description="Compare generated speech with the written text.")
    parser.add_argument("--manifest", required=True, help="JSON file that lists the clips and their texts")
    parser.add_argument("--engine", choices=("whisper", "scribe", "file"), default="whisper",
                        help="speech-to-text engine: whisper (local), scribe (ElevenLabs, uses credits) or file (transcripts from another tool)")
    parser.add_argument("--model", default="small", help="faster-whisper model name (default small)")
    parser.add_argument("--model-dir", help="folder that already holds the whisper model; nothing is downloaded when given")
    parser.add_argument("--scribe-model", default="scribe_v1", help="speech-to-text model for the scribe engine")
    parser.add_argument("--transcripts", help="for --engine file: JSON {file: text} or {file: {text, language, duration}}")
    parser.add_argument("--repeat", type=int, default=0, help="listen this many more times to a failing clip and decide by majority")
    parser.add_argument("--exceptions", help="JSON file {\"file\": \"reason\"} of clips that were listened to and accepted")
    parser.add_argument("--save-transcripts", help="write what was heard to this JSON file")
    args = parser.parse_args(argv)

    manifest_path = pathlib.Path(args.manifest)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        clips = manifest["clips"]
        if not isinstance(clips, list) or not all(isinstance(c, dict) and c.get("file") and c.get("text") for c in clips):
            raise ValueError("every clip needs \"file\" and \"text\"")
        if not clips:
            raise ValueError("the manifest lists no clips")
        if any(holder.get("mode") not in (None, "narration", "clip") for holder in [manifest] + clips):
            raise ValueError("\"mode\" must be \"narration\" or \"clip\"")
        exceptions = json.loads(pathlib.Path(args.exceptions).read_text(encoding="utf-8")) if args.exceptions else {}
        transcripts = json.loads(pathlib.Path(args.transcripts).read_text(encoding="utf-8")) if args.transcripts else None
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"The input files cannot be used: {error}", file=sys.stderr)
        return 2
    base = pathlib.Path(manifest.get("base_dir") or ".")
    base = base if base.is_absolute() else manifest_path.resolve().parent / base

    try:
        if args.engine == "file":
            if transcripts is None:
                raise NotMeasured("--engine file needs --transcripts")
            engine = FromFile(transcripts)
        elif args.engine == "scribe":
            engine = Scribe(args.scribe_model)
        else:
            engine = Whisper(args.model, args.model_dir)
    except NotMeasured as error:
        print(f"NOT MEASURED: {error}", file=sys.stderr)
        print("RESULT: nothing was measured. That is not a pass.")
        return 2

    counts = {"PASS": 0, "FAIL": 0, "EXCEPTION": 0, "NOT MEASURED": 0}
    saved, not_compared = {}, 0
    for clip in clips:
        path = base / clip["file"]
        language = language_code(clip.get("language") or manifest.get("language") or "")
        listened, verdicts, lines, mode = 0, [], [], "?"
        try:
            if not path.is_file():
                raise NotMeasured("file not found")
            if path.stat().st_size == 0:
                raise NotMeasured("file is empty")
            wanted_mode = clip.get("mode") or manifest.get("mode") or ("narration" if len(words(clip["text"], language)) >= NARRATION_MIN_WORDS else "clip")
            # A short clip is heard without a language hint, so that a wrong-language reading shows.
            hint = language if wanted_mode == "narration" else ""
            heard = engine.listen(path, hint, clip["file"])
            passed, mode, lines = judge(clip, heard, manifest)
            verdicts.append(passed)
            saved[clip["file"]] = heard
            if not passed:
                # The same file can be heard differently from one run to the next: ask again, decide by majority.
                for _ in range(args.repeat):
                    again = engine.listen(path, hint, clip["file"])
                    again_passed, mode, again_lines = judge(clip, again, manifest)
                    verdicts.append(again_passed)
                    if not again_passed:
                        lines, saved[clip["file"]] = again_lines, again
            listened = len(verdicts)
            verdict = "PASS" if verdicts.count(True) > verdicts.count(False) else "FAIL"
        except NotMeasured as error:
            verdict, lines = "NOT MEASURED", [str(error)]
        if verdict == "FAIL" and clip["file"] in exceptions:
            verdict = "EXCEPTION"
            lines.insert(0, f"accepted: {exceptions[clip['file']]}")
        counts[verdict] += 1
        not_compared += any(line.startswith("note: language not compared") for line in lines)
        extra = f"  (heard {listened} times: {verdicts.count(False)} failed, {verdicts.count(True)} passed)" if listened > 1 else ""
        print(f"{verdict:<14}{clip['file']}  [{mode}]{extra}")
        if verdict != "PASS" or any(line.startswith(("differs", "note")) for line in lines):
            for line in lines:
                print(f"    {line}")

    if args.save_transcripts:
        with open(args.save_transcripts, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(saved, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    print()
    print(f"RESULT: {counted(len(clips), 'clip')}: " + ", ".join(f"{count} {name}" for name, count in counts.items() if count) + ".")
    if not_compared:
        print(f"The language was not compared for {counted(not_compared, 'short clip')}: see the notes above.")
    if counts["FAIL"]:
        return 1
    if counts["NOT MEASURED"]:
        print("Nothing failed, but not every clip was measured. That is not a pass.")
        return 2
    if args.engine == "file":
        print("Nothing failed. The audio itself was not opened: this result is about the transcripts you")
        print("supplied. Names, stress and tone still need a person to listen.")
    else:
        print("The words can be understood. Names, stress and tone still need a person to listen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
