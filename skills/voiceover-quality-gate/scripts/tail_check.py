#!/usr/bin/env python3
"""Find speech clips that were cut off at the end.

    python tail_check.py FILE_OR_FOLDER [...]
    python tail_check.py audio/ --max-trailing-silence 1.5 --allow accepted.json

A text-to-speech clip that ends properly fades out: its last 10 ms are almost silent. A clip
whose end was cut stops while the voice is still loud. The check divides the level of the last
10 ms by the level of the loudest 10 ms in the file. Above the threshold (0.05) the clip is
reported as CUT.

Verdicts: OK, CUT, SILENT (no signal at all), QUIET END TOO LONG / QUIET START TOO LONG (only
with the two silence options), SKIPPED (longer than --skip-longer-than; the tail was not measured),
ACCEPTED (listed in the allow file), NOT MEASURED (the file could
not be read; never a verdict about the audio).

Exit code: 0 all clean, 1 at least one clip failed, 2 nothing failed but something was not measured.

As a module, save_verified(generate, target) writes generated audio and regenerates it when the
tail is cut; see its docstring.
"""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _audio import NotMeasured, collect, counted, load_mono, utf8_stdout, window_levels  # noqa: E402

THRESHOLD = 0.05
WINDOW_MS = 10
QUIET = 0.01       # a window below 1 % of the loudest window (-40 dB) counts as quiet
TRIES = 3


def measure(path, window_ms=WINDOW_MS, ffmpeg=None):
    """Return duration, tail ratio and the quiet time at both ends. Raises NotMeasured."""
    samples, rate = load_mono(path, ffmpeg)
    levels = window_levels(samples, rate, window_ms)
    if not levels:
        raise NotMeasured("shorter than one measuring window")
    peak = max(levels)
    step = window_ms / 1000.0
    if peak <= 0:
        return {"duration": len(samples) / rate, "tail_ratio": 0.0, "silent": True,
                "quiet_end": len(levels) * step, "quiet_start": len(levels) * step}
    loud = [index for index, level in enumerate(levels) if level >= peak * QUIET]
    return {
        "duration": len(samples) / rate,
        "tail_ratio": levels[-1] / peak,
        "silent": False,
        "quiet_end": (len(levels) - 1 - loud[-1]) * step,
        "quiet_start": loud[0] * step,
    }


def is_cut(path, threshold=THRESHOLD, ffmpeg=None):
    return measure(path, ffmpeg=ffmpeg)["tail_ratio"] > threshold


def save_verified(generate, target, tries=TRIES, threshold=THRESHOLD, ffmpeg=None):
    """Write generated audio to target and make sure its tail is not cut.

    generate is a function without arguments that returns the audio bytes of one fresh take.
    It is called up to `tries` times. The first take with a clean tail is kept. If every take is
    cut, the take with the lowest tail ratio is kept and the result says so: change the text
    (see the lessons file) instead of generating again and again.

    Returns {"ok": bool, "tries": n, "tail_ratio": float}.
    """
    target = pathlib.Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    best = None
    for attempt in range(1, tries + 1):
        data = generate()
        target.write_bytes(data)
        ratio = measure(target, ffmpeg=ffmpeg)["tail_ratio"]
        if best is None or ratio < best[0]:
            best = (ratio, data)
        if ratio <= threshold:
            return {"ok": True, "tries": attempt, "tail_ratio": ratio}
    target.write_bytes(best[1])
    return {"ok": False, "tries": tries, "tail_ratio": best[0]}


def judge(path, args, allowed):
    """Return (verdict, detail line, failed, not_measured) for one file."""
    try:
        result = measure(path, args.window_ms, args.ffmpeg)
    except NotMeasured as error:
        return "NOT MEASURED", str(error), False, True
    detail = (f"{result['duration']:6.2f} s  tail {result['tail_ratio']:.3f}  "
              f"quiet start {result['quiet_start']:.2f} s  quiet end {result['quiet_end']:.2f} s")
    if args.skip_longer_than and result["duration"] > args.skip_longer_than:
        return "SKIPPED", detail + "  (longer than the limit; music or a loop?)", False, False
    verdict = "OK"
    if result["silent"]:
        verdict = "SILENT"
    elif result["tail_ratio"] > args.threshold:
        verdict = "CUT"
    elif args.max_trailing_silence is not None and result["quiet_end"] > args.max_trailing_silence:
        verdict = "QUIET END TOO LONG"
    elif args.max_leading_silence is not None and result["quiet_start"] > args.max_leading_silence:
        verdict = "QUIET START TOO LONG"
    if verdict != "OK" and allowed is not None:
        return "ACCEPTED", f"{detail}  ({verdict.lower()}; allow file: {allowed})", False, False
    return verdict, detail, verdict != "OK", False


def main(argv=None):
    utf8_stdout()
    parser = argparse.ArgumentParser(description="Find speech clips that were cut off at the end.")
    parser.add_argument("paths", nargs="+", help="audio files or folders")
    parser.add_argument("--threshold", type=float, default=THRESHOLD, help=f"tail ratio above this is CUT (default {THRESHOLD})")
    parser.add_argument("--window-ms", type=int, default=WINDOW_MS, help=f"measuring window in milliseconds (default {WINDOW_MS})")
    parser.add_argument("--skip-longer-than", type=float, help="skip files longer than this many seconds (music beds and loops end loud on purpose)")
    parser.add_argument("--max-trailing-silence", type=float, help="fail when the silence at the end is longer than this many seconds")
    parser.add_argument("--max-leading-silence", type=float, help="fail when the silence at the start is longer than this many seconds")
    parser.add_argument("--allow", help="JSON file {\"path or file name\": \"reason\"} of clips that were listened to and accepted")
    parser.add_argument("--ffmpeg", help="path to the ffmpeg executable (needed for everything except plain WAV)")
    args = parser.parse_args(argv)

    allow = {}
    if args.allow:
        try:
            allow = json.loads(pathlib.Path(args.allow).read_text(encoding="utf-8"))
            if not isinstance(allow, dict):
                raise ValueError("it must be a JSON object")
        except (OSError, ValueError) as error:
            print(f"The allow file cannot be used: {error}", file=sys.stderr)
            return 2
    files = collect(args.paths)
    if not files:
        print("No audio files found.", file=sys.stderr)
        return 2

    failed = unmeasured = 0
    counts = {}
    for path in files:
        key = next((name for name in (path.as_posix(), path.name) if name in allow), None)
        verdict, detail, bad, missing = judge(path, args, allow.get(key) if key else None)
        failed += bad
        unmeasured += missing
        counts[verdict] = counts.get(verdict, 0) + 1
        print(f"{verdict:<22}{path.as_posix()}  {detail}")
    print()
    summary = ", ".join(f"{count} {verdict}" for verdict, count in sorted(counts.items()))
    print(f"RESULT: {counted(len(files), 'file')}: {summary}.")
    if failed:
        if counts.get("CUT") or counts.get("SILENT"):
            print("Generate each cut or silent clip again. If the same text keeps coming back cut, change the text: see the lessons file.")
        if counts.get("QUIET END TOO LONG") or counts.get("QUIET START TOO LONG"):
            print("Trim the silence, or generate the clip again.")
        return 1
    if unmeasured:
        print("Nothing failed, but not every file was measured. That is not a pass.")
        return 2
    if not (counts.get("OK") or counts.get("ACCEPTED")):
        print("Every file was skipped, so no tail was measured. That is not a pass.")
        return 2
    print("A clean tail does not mean the clip sounds right. Listen before publishing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
