#!/usr/bin/env python3
"""Measure loudness and peak level of audio files with ffmpeg.

    python level_check.py FILE_OR_FOLDER [...]                          report only, plus an outlier check
    python level_check.py audio/ --target -16 --tolerance 1 --max-peak -1

Integrated loudness (LUFS, EBU R 128) and true peak (dBTP) are read from ffmpeg's ebur128 filter.
Without a target the script still fails a clip that is more than --max-spread LU away from the batch median: one clip that is clearly louder or quieter than its neighbours.
That comparison needs at least three measured clips.

Loudness gating needs some signal to work with. Clips shorter than 0.4 s, and clips for which
ffmpeg reports no value, are NOT MEASURED.

Exit code: 0 all within limits, 1 at least one clip outside, 2 nothing failed but something was not measured.
"""
import argparse
import pathlib
import re
import statistics
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _audio import NotMeasured, collect, counted, find_ffmpeg, utf8_stdout  # noqa: E402

SUMMARY_I = re.compile(r"\bI:\s+(-?\d+(?:\.\d+)?)\s+LUFS")
SUMMARY_PEAK = re.compile(r"\bPeak:\s+(-?\d+(?:\.\d+)?|-?inf)\s+dBFS")


def measure(path, ffmpeg):
    """Return (integrated LUFS, true peak dBTP). Raises NotMeasured."""
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-i", str(path), "-vn",
         "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True)
    text = result.stderr.decode("utf-8", "replace")
    if result.returncode != 0:
        lines = text.strip().splitlines()
        raise NotMeasured(f"ffmpeg could not read it ({lines[-1] if lines else 'no message'})")
    summary = text[text.rfind("Summary:"):] if "Summary:" in text else ""
    loudness, peak = SUMMARY_I.search(summary), SUMMARY_PEAK.search(summary)
    if not loudness or not peak or "inf" in peak.group(1):
        raise NotMeasured("ffmpeg reported no loudness for it (too short or silent)")
    value = float(loudness.group(1))
    if value <= -69.0:
        raise NotMeasured("too short or too quiet for a loudness value")
    return value, float(peak.group(1))


def main(argv=None):
    utf8_stdout()
    parser = argparse.ArgumentParser(description="Measure loudness and peak level of audio files with ffmpeg.")
    parser.add_argument("paths", nargs="+", help="audio files or folders")
    parser.add_argument("--target", type=float, help="target integrated loudness in LUFS, for example -16")
    parser.add_argument("--tolerance", type=float, default=1.0, help="allowed distance from the target in LU (default 1.0)")
    parser.add_argument("--max-peak", type=float, help="highest allowed true peak in dBTP, for example -1.0")
    parser.add_argument("--max-spread", type=float, default=3.0, help="without a target: allowed distance from the batch median in LU (default 3.0)")
    parser.add_argument("--ffmpeg", help="path to the ffmpeg executable")
    args = parser.parse_args(argv)

    try:
        ffmpeg = find_ffmpeg(args.ffmpeg)
    except NotMeasured as error:
        ffmpeg, problem = None, str(error)
    else:
        problem = "ffmpeg was not found. Install it, or pass --ffmpeg, or set VOICE_GATE_FFMPEG."
    if not ffmpeg:
        print(f"NOT MEASURED: {problem}", file=sys.stderr)
        print("RESULT: nothing was measured. That is not a pass.")
        return 2
    files = collect(args.paths)
    if not files:
        print("No audio files found.", file=sys.stderr)
        return 2

    measured, unmeasured = [], []
    for path in files:
        try:
            measured.append((path, *measure(path, ffmpeg)))
        except NotMeasured as error:
            unmeasured.append((path, str(error)))
    median = statistics.median(value for _, value, _ in measured) if measured else None

    failed = 0
    for path, loudness, peak in measured:
        reasons = []
        if args.target is not None and abs(loudness - args.target) > args.tolerance:
            reasons.append(f"{loudness - args.target:+.1f} LU from the target")
        if args.target is None and len(measured) >= 3 and abs(loudness - median) > args.max_spread:
            reasons.append(f"{loudness - median:+.1f} LU from the batch median")
        if args.max_peak is not None and peak > args.max_peak:
            reasons.append(f"peak above {args.max_peak:.1f} dBTP")
        failed += bool(reasons)
        print(f"{'OUTSIDE' if reasons else 'OK':<14}{path.as_posix()}  {loudness:6.1f} LUFS  peak {peak:5.1f} dBTP"
              + (f"  ({'; '.join(reasons)})" if reasons else ""))
    for path, reason in unmeasured:
        print(f"{'NOT MEASURED':<14}{path.as_posix()}  {reason}")
    print()
    if median is not None:
        print(f"Batch median: {median:.1f} LUFS over {counted(len(measured), 'file')}.")
    if args.target is None and 0 < len(measured) < 3:
        print("Fewer than three files were measured, so none was compared with the batch median. Use --target to judge them.")
    print(f"RESULT: {counted(len(files), 'file')}: {len(measured) - failed} OK, {failed} OUTSIDE, {len(unmeasured)} NOT MEASURED.")
    if failed:
        return 1
    if unmeasured:
        print("Nothing failed, but not every file was measured. That is not a pass.")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
