#!/usr/bin/env python3
"""Run every check of the voiceover quality gate over one manifest.

    python gate.py --manifest clips.json                       text, tails, listening (whisper), levels
    python gate.py --manifest clips.json --engine scribe --repeat 2 --target -16 --max-peak -1
    python gate.py --manifest clips.json --no-listen           without the listening check
    python gate.py --self-test                                 prove that the checks see known-bad input

Order: the text check (free), the tail check, the listening check, the level check. Each step
prints its own report. A step that cannot run (no ffmpeg, no speech-to-text engine) is reported
as NOT MEASURED and the gate does not pass.

Exit code: 0 every step passed, 1 at least one step failed, 2 nothing failed but something was
not measured. With --self-test: 0 the checks caught every planted fault, 1 a check is blind,
2 a check could not be tested.

A gate that reports nothing may be a gate that sees nothing. Run --self-test after installing
and after editing a default in the scripts.
"""
import argparse
import json
import math
import pathlib
import struct
import sys
import tempfile
import wave

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import level_check  # noqa: E402
import tail_check  # noqa: E402
import text_precheck  # noqa: E402
import transcript_check  # noqa: E402
from _audio import NotMeasured, find_ffmpeg, utf8_stdout  # noqa: E402


def write_tone(path, seconds=1.0, fade_out=True, level=0.5, rate=22050, silent=False):
    """A test tone as 16-bit WAV. With fade_out the last 200 ms die away; without, it stops at full level."""
    count = int(seconds * rate)
    fade = int(0.2 * rate)
    frames = bytearray()
    for index in range(count):
        gain = 0.0 if silent else level
        if fade_out and count - index <= fade:
            gain *= ((count - index - 1) / fade) ** 2
        frames += struct.pack("<h", int(32767 * gain * math.sin(2 * math.pi * 440 * index / rate)))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames))


def self_test():
    """Feed each check one good and one faulty input and require the right verdict for both."""
    results = []
    untested = False

    def expect(name, got, wanted):
        results.append((name, got == wanted))
        print(f"  {'ok ' if got == wanted else 'BLIND'}  {name}")

    with tempfile.TemporaryDirectory() as folder:
        folder = pathlib.Path(folder)
        write_tone(folder / "clean.wav")
        write_tone(folder / "cut.wav", fade_out=False)
        write_tone(folder / "silent.wav", silent=True)
        expect("tail: a clip that fades out passes", tail_check.measure(folder / "clean.wav")["tail_ratio"] <= tail_check.THRESHOLD, True)
        expect("tail: a clip that stops at full level is caught", tail_check.is_cut(folder / "cut.wav"), True)
        expect("tail: a file without signal is reported silent", tail_check.measure(folder / "silent.wav")["silent"], True)

        long_text = "The little boat left the harbour at dawn and nobody on the quay saw it go."
        manifest = {"language": "en"}

        def listen(text, heard, **clip):
            entry = dict({"file": "x.wav", "text": text}, **clip)
            return transcript_check.judge(entry, {"text": heard, "language": clip.get("heard_language", "en"),
                                                  "duration": clip.get("duration", 5.0)}, manifest)[0]

        expect("listening: the same words pass", listen(long_text, long_text), True)
        expect("listening: two missing words in a row are caught",
               listen(long_text, long_text.replace("at dawn ", "")), False)
        expect("listening: a repeated phrase is caught",
               listen(long_text, long_text.replace("at dawn", "at dawn at dawn")), False)
        expect("listening: a number written as digits matches the spoken words",
               listen("We counted 4,870 birds on the island that morning and wrote every one of them down.",
                      "We counted four thousand eight hundred seventy birds on the island that morning and wrote every one of them down."), True)
        expect("listening: a short clip with the wrong word is caught", listen("Fold the map.", "Fold the mat."), False)
        expect("listening: a short clip heard as another language is caught",
               listen("Gel, bak!", "Gel bak", language="tr", heard_language="en", duration=1.1), False)

        expect("text: digits are a problem", bool(text_precheck.check("Chapter 3 begins here.", "en")[0]), True)
        expect("text: a one-word text is a problem", bool(text_precheck.check("Hurrah!", "en")[0]), True)
        expect("text: a plain sentence is clean", text_precheck.check("The boat left the harbour at dawn.", "en"), ([], []))
        expect("text: spoken text that departs from the screen text is a problem",
               bool(text_precheck.check("Fold the green map now.", "en", screen_text="Fold the yellow map")[0]), True)

        try:
            ffmpeg = find_ffmpeg()
        except NotMeasured:
            ffmpeg = None      # a wrong path in VOICE_GATE_FFMPEG: the level check cannot be tested
        if ffmpeg:
            write_tone(folder / "loud.wav", seconds=3.0, level=0.9)
            write_tone(folder / "quiet.wav", seconds=3.0, level=0.05)
            loud = level_check.measure(folder / "loud.wav", ffmpeg)[0]
            quiet = level_check.measure(folder / "quiet.wav", ffmpeg)[0]
            expect("level: a tone 25 dB quieter measures about 25 LU lower", 23.0 < loud - quiet < 27.0, True)
        else:
            untested = True
            print("  --     level: NOT TESTED, ffmpeg was not found")

    blind = [name for name, good in results if not good]
    print()
    if blind:
        print(f"SELF-TEST FAILED: {len(blind)} of {len(results)} cases did not give the expected verdict.")
        return 1
    if untested:
        print(f"SELF-TEST INCOMPLETE: all {len(results)} cases that ran gave the expected verdict, but the level check was not tested.")
        return 2
    print(f"SELF-TEST PASSED: all {len(results)} cases gave the expected verdict.")
    return 0


def main(argv=None):
    utf8_stdout()
    parser = argparse.ArgumentParser(description="Run every check of the voiceover quality gate over one manifest.")
    parser.add_argument("--manifest", help="JSON file that lists the clips and their texts")
    parser.add_argument("--self-test", action="store_true", help="check the checks against known-good and known-bad input")
    parser.add_argument("--no-listen", action="store_true", help="skip the listening check")
    parser.add_argument("--engine", choices=("whisper", "scribe", "file"), default="whisper",
                        help="speech-to-text engine: whisper (local), scribe (ElevenLabs, uses credits) or file (transcripts from another tool)")
    parser.add_argument("--model", default="small", help="faster-whisper model name (default small)")
    parser.add_argument("--model-dir", help="folder that already holds the whisper model; nothing is downloaded when given")
    parser.add_argument("--transcripts", help="for --engine file: JSON {file: text} or {file: {text, language, duration}}")
    parser.add_argument("--repeat", type=int, default=0, help="listen this many more times to a failing clip and decide by majority")
    parser.add_argument("--scribe-model", default="scribe_v1", help="speech-to-text model for the scribe engine")
    parser.add_argument("--exceptions", help="JSON file of clips a person accepted, for the listening check")
    parser.add_argument("--allow", help="JSON file of clips a person accepted, for the tail check")
    parser.add_argument("--min-words", type=int, default=3, help="fewest words a text may have (default 3; 0 switches the check off)")
    parser.add_argument("--target", type=float, help="target integrated loudness in LUFS, for example -16")
    parser.add_argument("--tolerance", type=float, default=1.0, help="allowed distance from the target in LU (default 1.0)")
    parser.add_argument("--max-peak", type=float, help="highest allowed true peak in dBTP, for example -1.0")
    parser.add_argument("--ffmpeg", help="path to the ffmpeg executable")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.manifest:
        print("Pass --manifest or --self-test.", file=sys.stderr)
        return 2
    manifest_path = pathlib.Path(args.manifest)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        base = pathlib.Path(manifest.get("base_dir") or ".")
        base = base if base.is_absolute() else manifest_path.resolve().parent / base
        files = [str(base / clip["file"]) for clip in manifest["clips"]]
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"The manifest cannot be used: {error}", file=sys.stderr)
        return 2
    if not files:
        print("The manifest lists no clips.", file=sys.stderr)
        return 2
    ffmpeg = ["--ffmpeg", args.ffmpeg] if args.ffmpeg else []

    codes = {}

    def step(title, function, arguments):
        print(f"===== {title} =====")
        codes[title] = function(arguments)
        print()

    step("1 TEXT", text_precheck.main, ["--manifest", str(manifest_path), "--min-words", str(args.min_words)])
    step("2 TAILS", tail_check.main, files + ffmpeg + (["--allow", args.allow] if args.allow else []))
    if args.no_listen:
        print("===== 3 LISTENING =====\nskipped on request (--no-listen). The words were not checked.\n")
        codes["3 LISTENING"] = 2
    else:
        arguments = ["--manifest", str(manifest_path), "--engine", args.engine, "--model", args.model,
                     "--repeat", str(args.repeat), "--scribe-model", args.scribe_model]
        for flag, value in (("--model-dir", args.model_dir), ("--transcripts", args.transcripts), ("--exceptions", args.exceptions)):
            if value:
                arguments += [flag, value]
        step("3 LISTENING", transcript_check.main, arguments)
    arguments = files + ffmpeg + ["--tolerance", str(args.tolerance)]
    if args.target is not None:
        arguments += ["--target", str(args.target)]
    if args.max_peak is not None:
        arguments += ["--max-peak", str(args.max_peak)]
    step("4 LEVELS", level_check.main, arguments)

    names = {0: "passed", 1: "FAILED", 2: "NOT FULLY MEASURED"}
    print("===== GATE =====")
    for title, code in codes.items():
        print(f"  {title:<14}{names.get(code, 'FAILED')}")
    if any(code == 1 for code in codes.values()):
        print("RESULT: the gate FAILED.")
        return 1
    if any(code != 0 for code in codes.values()):
        print("RESULT: nothing failed, but not every step was measured. That is not a pass.")
        return 2
    print("RESULT: every step passed. What remains is a person listening to the clips.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
