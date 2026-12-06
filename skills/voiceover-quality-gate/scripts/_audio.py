"""Audio helpers for the voiceover quality gate. Standard library only.

WAV files with integer samples are read with the standard library. Every other format (MP3,
FLAC, OGG, M4A, float WAV) is decoded by ffmpeg, which must be installed for those files.
"""
import array
import os
import pathlib
import shutil
import subprocess
import sys
import wave

AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac", ".webm"}



class NotMeasured(Exception):
    """The file could not be measured. This is never a verdict about the audio."""


def utf8_stdout():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def find_ffmpeg(explicit=None):
    """Return the ffmpeg program to use, or None. Order: argument, VOICE_GATE_FFMPEG, PATH, imageio-ffmpeg."""
    for candidate in (explicit, os.environ.get("VOICE_GATE_FFMPEG")):
        if candidate:
            if pathlib.Path(candidate).is_file() or shutil.which(candidate):
                return candidate
            raise NotMeasured(f"ffmpeg was not found at {candidate}")
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def collect(paths):
    """Expand files and folders into a sorted list of audio files."""
    out = []
    for item in paths:
        path = pathlib.Path(item)
        if path.is_dir():
            out.extend(sorted(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXT))
        else:
            out.append(path)
    return out


def _read_wav(path):
    """Return (mono samples scaled to -1..1, sample rate), or None when the WAV is not plain integer PCM."""
    try:
        with wave.open(str(path), "rb") as handle:
            channels, width, rate, frames = (handle.getnchannels(), handle.getsampwidth(),
                                             handle.getframerate(), handle.getnframes())
            raw = handle.readframes(frames)
    except (wave.Error, EOFError):
        return None
    if width == 1:
        values = [byte - 128 for byte in raw]
        scale = 128.0
    elif width == 2:
        values = array.array("h")
        values.frombytes(raw[: len(raw) - len(raw) % 2])
        if sys.byteorder == "big":
            values.byteswap()
        scale = 32768.0
    elif width == 3:
        values = [int.from_bytes(raw[i:i + 3], "little", signed=True) for i in range(0, len(raw) - 2, 3)]
        scale = 8388608.0
    elif width == 4:
        values = array.array("i")
        values.frombytes(raw[: len(raw) - len(raw) % 4])
        if sys.byteorder == "big":
            values.byteswap()
        scale = 2147483648.0
    else:
        return None
    if channels > 1:
        usable = len(values) - len(values) % channels
        values = [sum(values[i:i + channels]) / channels for i in range(0, usable, channels)]
    return [value / scale for value in values], rate


def load_mono(path, ffmpeg=None):
    """Return (samples, sample rate). Samples are floats between -1 and 1, one channel."""
    path = pathlib.Path(path)
    if not path.is_file():
        raise NotMeasured("file not found")
    if path.stat().st_size == 0:
        raise NotMeasured("file is empty")
    if path.suffix.lower() == ".wav":
        decoded = _read_wav(path)
        if decoded is not None:
            return decoded
    program = find_ffmpeg(ffmpeg)
    if not program:
        raise NotMeasured("ffmpeg is needed to read this format and was not found")
    # 16-bit WAV on standard output, at the file's own sample rate and channel count, so that the
    # measuring windows fall on the same samples whatever the source format was.
    result = subprocess.run(
        [program, "-v", "error", "-nostdin", "-i", str(path), "-vn", "-f", "wav", "-c:a", "pcm_s16le", "-"],
        capture_output=True)
    if result.returncode != 0 or not result.stdout:
        reason = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise NotMeasured(f"ffmpeg could not decode it ({reason[-1] if reason else 'no output'})")
    parsed = _parse_piped_wav(result.stdout)
    if parsed is None:
        raise NotMeasured("ffmpeg returned audio in a form that could not be parsed")
    return parsed


def _parse_piped_wav(data):
    """Read a 16-bit WAV that came through a pipe. Its size fields are not reliable, so chunks are walked by hand."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    position, channels, rate = 12, None, None
    while position + 8 <= len(data):
        name = data[position:position + 4]
        size = int.from_bytes(data[position + 4:position + 8], "little")
        body = position + 8
        if name == b"fmt ":
            channels = int.from_bytes(data[body + 2:body + 4], "little")
            rate = int.from_bytes(data[body + 4:body + 8], "little")
        elif name == b"data":
            if not channels or not rate:
                return None
            raw = data[body:]
            values = array.array("h")
            values.frombytes(raw[: len(raw) - len(raw) % 2])
            if sys.byteorder == "big":
                values.byteswap()
            if channels > 1:
                usable = len(values) - len(values) % channels
                return [sum(values[i:i + channels]) / channels / 32768.0 for i in range(0, usable, channels)], rate
            return [value / 32768.0 for value in values], rate
        position = body + size + (size & 1)
    return None


def window_levels(samples, rate, window_ms=10):
    """RMS level of each consecutive window, counted from the start. A last partial window is dropped."""
    size = max(1, int(rate * window_ms / 1000))
    levels = []
    for start in range(0, len(samples) - size + 1, size):
        total = 0.0
        for value in samples[start:start + size]:
            total += value * value
        levels.append((total / size) ** 0.5)
    return levels


def counted(number, singular, plural=None):
    """'1 file', '2 files'."""
    return f"{number} {singular if number == 1 else (plural or singular + 's')}"
