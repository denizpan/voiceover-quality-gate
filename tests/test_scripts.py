"""Tests for the voiceover quality gate.

Audio is synthetic: tones written as WAV files in a temporary folder. The listening check is
tested with transcripts from a file, so no speech-to-text engine is needed. Tests that need
ffmpeg are skipped when it is not installed.

    python -m unittest discover -s tests -v
"""
import json
import math
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "voiceover-quality-gate" / "scripts"
sys.path.insert(0, str(SCRIPTS))

sys.dont_write_bytecode = True

import _audio  # noqa: E402
import _text  # noqa: E402
import tail_check  # noqa: E402
import text_precheck  # noqa: E402
import transcript_check  # noqa: E402

try:
    FFMPEG = _audio.find_ffmpeg()
except _audio.NotMeasured:
    FFMPEG = None

BOAT = "The little boat left the harbour at dawn, and nobody on the quay saw it go. By noon it had reached the lighthouse."


def tone(path, seconds=1.0, fade_out=True, level=0.5, rate=22050, channels=1, width=2, silence_after=0.0, silent=False):
    """Write a 440 Hz tone. With fade_out the last 200 ms die away; without, it stops at full level."""
    count = int(seconds * rate)
    fade = int(0.2 * rate)
    frames = bytearray()
    for index in range(count + int(silence_after * rate)):
        gain = level if index < count and not silent else 0.0
        if fade_out and 0 < count - index <= fade:
            gain *= ((count - index - 1) / fade) ** 2
        value = gain * math.sin(2 * math.pi * 440 * index / rate)
        for _ in range(channels):
            if width == 1:
                frames += struct.pack("<B", int(127 * value) + 128)
            elif width == 2:
                frames += struct.pack("<h", int(32767 * value))
            else:
                frames += int(8388607 * value).to_bytes(3, "little", signed=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(width)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames))


def run(script, *args, env=None):
    result = subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *map(str, args)],
                            capture_output=True, text=True, encoding="utf-8", env=env)
    return result.returncode, result.stdout, result.stderr


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="voice-gate-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write_json(self, name, data):
        path = self.tmp / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path


class TailCheck(Base):
    def test_clean_cut_and_silent(self):
        tone(self.tmp / "clean.wav")
        tone(self.tmp / "cut.wav", fade_out=False)
        tone(self.tmp / "silent.wav", silent=True)
        code, out, _ = run("tail_check.py", self.tmp / "clean.wav")
        self.assertEqual(code, 0, out)
        self.assertIn("RESULT: 1 file: 1 OK.", out)
        code, out, _ = run("tail_check.py", self.tmp)
        self.assertEqual(code, 1)
        self.assertRegex(out, r"CUT\s+\S*cut\.wav")
        self.assertRegex(out, r"SILENT\s+\S*silent\.wav")
        self.assertRegex(out, r"OK\s+\S*clean\.wav")
        self.assertIn("1 CUT, 1 OK, 1 SILENT", out)

    def test_measure_values(self):
        tone(self.tmp / "clean.wav", seconds=1.0, silence_after=0.5)
        tone(self.tmp / "cut.wav", fade_out=False)
        clean = tail_check.measure(self.tmp / "clean.wav")
        self.assertAlmostEqual(clean["duration"], 1.5, places=2)
        self.assertLess(clean["tail_ratio"], 0.001)
        self.assertAlmostEqual(clean["quiet_end"], 0.5, delta=0.06)
        self.assertGreater(tail_check.measure(self.tmp / "cut.wav")["tail_ratio"], 0.9)
        self.assertTrue(tail_check.is_cut(self.tmp / "cut.wav"))

    def test_sample_formats(self):
        for name, options in (("stereo.wav", {"channels": 2}), ("eight.wav", {"width": 1}), ("twentyfour.wav", {"width": 3}),
                              ("fast.wav", {"rate": 48000})):
            tone(self.tmp / name, fade_out=False, **options)
            self.assertGreater(tail_check.measure(self.tmp / name)["tail_ratio"], 0.9, name)
            tone(self.tmp / name, **options)
            self.assertLess(tail_check.measure(self.tmp / name)["tail_ratio"], 0.05, name)

    def test_not_measured_is_not_a_pass(self):
        tone(self.tmp / "clean.wav")
        (self.tmp / "broken.wav").write_bytes(b"this is not audio")
        (self.tmp / "empty.wav").write_bytes(b"")
        code, out, _ = run("tail_check.py", self.tmp / "clean.wav", self.tmp / "missing.wav", self.tmp / "empty.wav", self.tmp / "broken.wav",
                           "--ffmpeg", sys.executable)   # a program that is certainly not ffmpeg
        self.assertEqual(code, 2, out)
        self.assertRegex(out, r"NOT MEASURED\s+\S*missing\.wav\s+file not found")
        self.assertRegex(out, r"NOT MEASURED\s+\S*empty\.wav\s+file is empty")
        self.assertRegex(out, r"NOT MEASURED\s+\S*broken\.wav\s+ffmpeg could not decode it")
        self.assertIn("That is not a pass.", out)
        code, out, err = run("tail_check.py", self.tmp / "nothing-here")
        self.assertEqual(code, 2)

    def test_silence_limits_allow_file_and_long_files(self):
        tone(self.tmp / "long-end.wav", silence_after=2.0)
        tone(self.tmp / "cut.wav", fade_out=False)
        code, out, _ = run("tail_check.py", self.tmp / "long-end.wav")
        self.assertEqual(code, 0, out)
        code, out, _ = run("tail_check.py", self.tmp / "long-end.wav", "--max-trailing-silence", "1.0")
        self.assertEqual(code, 1)
        self.assertIn("QUIET END TOO LONG", out)
        allow = self.write_json("allow.json", {"cut.wav": "ends on a shout; listened to on purpose"})
        code, out, _ = run("tail_check.py", self.tmp / "cut.wav", "--allow", allow)
        self.assertEqual(code, 0, out)
        self.assertIn("ACCEPTED", out)
        self.assertIn("ends on a shout", out)
        code, out, _ = run("tail_check.py", self.tmp / "cut.wav", "--skip-longer-than", "0.5")
        self.assertEqual(code, 2, out)      # nothing was measured, so it is not a pass
        self.assertIn("SKIPPED", out)
        self.assertIn("no tail was measured", out)
        tone(self.tmp / "short.wav", seconds=0.3)
        code, out, _ = run("tail_check.py", self.tmp / "cut.wav", self.tmp / "short.wav", "--skip-longer-than", "0.5")
        self.assertEqual(code, 0, out)
        self.assertIn("1 OK, 1 SKIPPED", out)

    def test_save_verified_takes_another_take(self):
        tone(self.tmp / "a.wav", fade_out=False)
        tone(self.tmp / "b.wav")
        takes = [(self.tmp / "a.wav").read_bytes(), (self.tmp / "b.wav").read_bytes()]
        calls = []

        def generate():
            calls.append(1)
            return takes[min(len(calls), 2) - 1]

        result = tail_check.save_verified(generate, self.tmp / "out" / "line.wav")
        self.assertEqual((result["ok"], result["tries"]), (True, 2))
        self.assertFalse(tail_check.is_cut(self.tmp / "out" / "line.wav"))

        result = tail_check.save_verified(lambda: takes[0], self.tmp / "out" / "always.wav", tries=3)
        self.assertEqual((result["ok"], result["tries"]), (False, 3))
        self.assertTrue((self.tmp / "out" / "always.wav").is_file())

    @unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
    def test_mp3_keeps_the_verdict(self):
        for name, fade in (("clean", True), ("cut", False)):
            tone(self.tmp / f"{name}.wav", fade_out=fade, rate=44100)
            subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(self.tmp / f"{name}.wav"), "-b:a", "128k",
                            str(self.tmp / f"{name}.mp3")], check=True)
        self.assertLess(tail_check.measure(self.tmp / "clean.mp3", ffmpeg=FFMPEG)["tail_ratio"], 0.05)
        self.assertGreater(tail_check.measure(self.tmp / "cut.mp3", ffmpeg=FFMPEG)["tail_ratio"], 0.05)


class Text(unittest.TestCase):
    def test_numbers_in_words(self):
        self.assertEqual(_text.number_to_words(4870, "en"), "four thousand eight hundred seventy")
        self.assertEqual(_text.number_to_words(21, "en"), "twenty one")
        self.assertEqual(_text.number_to_words(4870, "tr"), "dört bin sekiz yüz yetmiş")
        self.assertEqual(_text.number_to_words(1100, "tr"), "bin yüz")
        self.assertEqual(_text.number_to_words(105, "tr"), "yüz beş")
        self.assertIsNone(_text.number_to_words(5, "de"))
        self.assertEqual(_text.words("Eight hundred and seventy birds, and one cat", "en"), "eight hundred seventy birds and one cat".split())

    def test_normalising(self):
        self.assertEqual(_text.words("We counted 4,870 birds; 2.5 more", "en"),
                         "we counted four thousand eight hundred seventy birds two point five more".split())
        self.assertEqual(_text.words("Toplam 4.870 kuş, 2,5 kilo", "tr"),
                         "toplam dört bin sekiz yüz yetmiş kuş iki virgül beş kilo".split())
        self.assertEqual(_text.words("İSTANBUL ILIK; hâlâ kâğıt, Ali'nin", "tr"), "istanbul ılık hala kağıt alinin".split())
        self.assertEqual(_text.words("[whispers] Don't <break time=\"1s\"/> stop\nnow", "en"), "dont stop now".split())
        self.assertEqual(_text.words("Es sind 4.870 Vögel", "de"), "es sind 4870 vögel".split())
        self.assertEqual(_text.words("The quay, the key", "en", ignore=["THE"]), ["quay", "key"])
        self.assertEqual(_text.language_code("eng"), "en")
        self.assertEqual(_text.language_code("TR-tr"), "tr")
        self.assertEqual(_text.three_letter_code("en"), "eng")
        self.assertEqual(_text.three_letter_code("TR"), "tur")
        self.assertEqual(_text.three_letter_code("xx"), "")


class Listening(Base):
    def judge(self, text, heard, manifest=None, **clip):
        heard_entry = {"text": heard, "language": clip.pop("heard_language", "en"), "duration": clip.pop("duration", 6.0)}
        return transcript_check.judge(dict({"file": "x.wav", "text": text}, **clip), heard_entry, manifest or {"language": "en"})

    def test_narration(self):
        self.assertTrue(self.judge(BOAT, BOAT)[0])
        self.assertTrue(self.judge(BOAT, BOAT.upper().replace(",", ""))[0])
        passed, mode, lines = self.judge(BOAT, BOAT.replace("at dawn, ", ""))
        self.assertEqual((passed, mode), (False, "narration"))
        self.assertTrue(any(line.startswith("FAIL") and "at dawn" in line for line in lines))
        self.assertFalse(self.judge(BOAT, BOAT.replace("By noon", "By noon by noon"))[0])
        self.assertFalse(self.judge(BOAT, BOAT[:40])[0])

    def test_single_word_differences_and_aliases(self):
        heard = BOAT.replace("harbour", "harbor").replace("quay", "key")
        passed, _, lines = self.judge(BOAT, heard)
        self.assertFalse(passed)
        self.assertTrue(any("add the pair to \"aliases\"" in line for line in lines))
        self.assertTrue(any("text has \"quay\", heard \"key\"" in line for line in lines))
        manifest = {"language": "en", "aliases": {"harbor": "harbour", "key": "quay"}}
        self.assertTrue(self.judge(BOAT, heard, manifest)[0])
        # A real "key" in the text still matches a heard "key", and the report names the word as written.
        self.assertTrue(self.judge("Take the key and the yellow map with you now, then come back to the quay again.",
                                   "Take the key and the yellow map with you now, then come back to the key again.", manifest)[0])
        passed, _, lines = self.judge("Take the key.", "Fold the map.", manifest)
        self.assertFalse(passed)
        self.assertTrue(any("not heard: take, key" in line for line in lines))
        _, _, lines = self.judge(BOAT, BOAT, {"language": "en", "aliases": {"light house": "lighthouse"}})
        self.assertTrue(any("aliases must be single words" in line for line in lines))

    def test_numbers_tags_and_turkish(self):
        self.assertTrue(self.judge("We counted 4,870 birds on the island that morning, and wrote every one of them down.",
                                   "We counted four thousand eight hundred seventy birds on the island that morning and wrote every one of them down.")[0])
        self.assertTrue(self.judge("[softly] Fold the yellow map.", "Fold the yellow map")[0])
        self.assertTrue(self.judge("İstanbul'da 105 kitap hâlâ kâğıt üzerinde.", "istanbulda yüz beş kitap hala kağıt üzerinde",
                                   {"language": "tr"}, heard_language="tr")[0])

    def test_short_clips(self):
        self.assertEqual(self.judge("Fold the yellow map.", "Fold the yellow map")[:2], (True, "clip"))
        passed, _, lines = self.judge("Fold the green map.", "Fold the yellow map")
        self.assertFalse(passed)
        self.assertIn("not heard: green", lines[0])
        passed, _, lines = self.judge("Gel, bak!", "Gel bak", {"language": "tr"}, heard_language="en", duration=1.2)
        self.assertFalse(passed)
        self.assertTrue(any("heard as 'en'" in line for line in lines))
        self.assertTrue(self.judge("Gel, bak!", "Gel bak", {"language": "tr"}, heard_language="en", duration=4.0)[0])
        self.assertTrue(self.judge("Gel, bak!", "Gel bak", {"language": "tr"}, heard_language="tur", duration=1.2)[0])
        # A known limit: words of one or two letters are not checked one by one in a short clip.
        self.assertTrue(self.judge("Go on.", "Goon")[0])
        self.assertFalse(self.judge("Go on.", "Stop it")[0])
        self.assertEqual(self.judge("Fold the yellow map.", "Fold the yellow map", mode="narration")[1], "narration")

    def test_language_codes_the_table_does_not_know(self):
        # "bg" and "bul" name the same language, but neither is in the table: the languages are not compared,
        # a note says so, and the clip passes.
        text, heard, manifest = "Ela, vizh!", "Ela vizh", {"language": "bg"}
        passed, _, lines = self.judge(text, heard, manifest, heard_language="bul", duration=1.2)
        self.assertTrue(passed)
        self.assertTrue(any(line.startswith("note: language not compared") for line in lines))
        passed, _, lines = self.judge(text, heard, {"language": "bul"}, heard_language="bg", duration=1.2)
        self.assertTrue(passed)
        self.assertTrue(any(line.startswith("note: language not compared") for line in lines))
        # A code the table knows is another language than a code it does not know, in any form.
        for written, reported in (("bg", "en"), ("bg", "eng"), ("bul", "eng"), ("bul", "ru")):
            passed, _, lines = self.judge(text, heard, {"language": written}, heard_language=reported, duration=1.2)
            self.assertFalse(passed, (written, reported))
            self.assertTrue(any("was heard as" in line for line in lines))
        # Two different codes of the same length are treated as two languages; the same code is one.
        self.assertFalse(self.judge(text, heard, manifest, heard_language="sr", duration=1.2)[0])
        passed, _, lines = self.judge(text, heard, manifest, heard_language="bg", duration=1.2)
        self.assertEqual((passed, lines), (True, []))
        same = _text.same_language
        self.assertEqual([same("tr", "tur"), same("TR-tr", "tr"), same("de", "ger"), same("bul", "bul")], [True] * 4)
        self.assertEqual([same("tr", "en"), same("tur", "eng"), same("bg", "eng"), same("bul", "sr")], [False, False, False, None])
        self.assertEqual([same("bg", "bul"), same("", "en"), same("en", None)], [None, None, None])
        # Every code the table holds for one language is that language, in either direction.
        for pair in ("no nor", "no nob", "no nno", "no nb", "no nn", "nb nn", "nb nob", "nn nno", "nb-NO nor",
                     "ro ron", "ro rum", "ro mo", "ro mol", "mo ron", "zh zho", "zh cmn", "zh chi", "ar ara", "ar arb",
                     "cs ces", "cs cze", "el ell", "el gre", "de deu", "fr fre", "nl dut"):
            first, second = pair.split()
            self.assertIs(same(first, second), True, pair)
            self.assertIs(same(second, first), True, pair)
        self.assertIs(same("nb", "sv"), False)
        self.assertIs(same("mol", "ru"), False)
        self.assertTrue(self.judge(text, heard, {"language": "nb"}, heard_language="no", duration=1.2)[0])
        self.assertTrue(self.judge(text, heard, {"language": "ro"}, heard_language="mol", duration=1.2)[0])
        # On the command line the note is printed with a clip that passed.
        clips = self.manifest([{"file": "a.wav", "text": text}], language="bg")
        transcripts = self.write_json("heard.json", {"a.wav": {"text": heard, "language": "bul", "duration": 1.0}})
        code, out, _ = run("transcript_check.py", "--manifest", clips, "--engine", "file", "--transcripts", transcripts)
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"PASS\s+a\.wav")
        self.assertIn("note: language not compared", out)
        self.assertIn("The language was not compared for 1 short clip", out)
        self.assertIn("The audio itself was not opened", out)

    def manifest(self, clips, **extra):
        for clip in clips:
            tone(self.tmp / clip["file"], seconds=0.3)
        return self.write_json("clips.json", dict({"language": "en", "clips": clips}, **extra))

    def test_command_line_verdicts_and_exit_codes(self):
        manifest = self.manifest([{"file": "a.wav", "text": BOAT}, {"file": "b.wav", "text": "Fold the yellow map."}])
        good = self.write_json("heard.json", {"a.wav": BOAT, "b.wav": {"text": "Fold the yellow map", "language": "en", "duration": 1.8}})
        code, out, _ = run("transcript_check.py", "--manifest", manifest, "--engine", "file", "--transcripts", good)
        self.assertEqual(code, 0, out)
        self.assertIn("RESULT: 2 clips: 2 PASS.", out)

        bad = self.write_json("bad.json", {"a.wav": BOAT.replace("at dawn, ", ""), "b.wav": "Fold the yellow map"})
        code, out, _ = run("transcript_check.py", "--manifest", manifest, "--engine", "file", "--transcripts", bad)
        self.assertEqual(code, 1)
        self.assertRegex(out, r"FAIL\s+a\.wav")
        self.assertIn("1 PASS, 1 FAIL", out)

        exceptions = self.write_json("exceptions.json", {"a.wav": "the two words are sung, not spoken"})
        code, out, _ = run("transcript_check.py", "--manifest", manifest, "--engine", "file", "--transcripts", bad,
                           "--exceptions", exceptions)
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"EXCEPTION\s+a\.wav")
        self.assertIn("accepted: the two words are sung", out)

        partial = self.write_json("partial.json", {"a.wav": BOAT})
        code, out, _ = run("transcript_check.py", "--manifest", manifest, "--engine", "file", "--transcripts", partial)
        self.assertEqual(code, 2, out)
        self.assertRegex(out, r"NOT MEASURED\s+b\.wav")
        self.assertIn("That is not a pass.", out)

    def test_missing_audio_file_is_not_measured(self):
        manifest = self.write_json("clips.json", {"language": "en", "clips": [{"file": "gone.wav", "text": BOAT}]})
        heard = self.write_json("heard.json", {"gone.wav": BOAT})
        code, out, _ = run("transcript_check.py", "--manifest", manifest, "--engine", "file", "--transcripts", heard)
        self.assertEqual(code, 2, out)
        self.assertIn("file not found", out)

    def test_repeat_decides_by_majority(self):
        manifest = self.manifest([{"file": "a.wav", "text": "Fold the yellow map."}])
        flaky = self.write_json("flaky.json", {"a.wav": ["Fold the mellow map", "Fold the yellow map", "Fold the yellow map"]})
        code, out, _ = run("transcript_check.py", "--manifest", manifest, "--engine", "file", "--transcripts", flaky)
        self.assertEqual(code, 1, out)
        code, out, _ = run("transcript_check.py", "--manifest", manifest, "--engine", "file", "--transcripts", flaky, "--repeat", "2")
        self.assertEqual(code, 0, out)
        self.assertIn("heard 3 times: 1 failed, 2 passed", out)
        wrong = self.write_json("wrong.json", {"a.wav": ["Fold the mellow map", "Fold the yellow map", "Fold the mellow map"]})
        code, out, _ = run("transcript_check.py", "--manifest", manifest, "--engine", "file", "--transcripts", wrong, "--repeat", "2")
        self.assertEqual(code, 1, out)
        self.assertIn("heard 3 times: 2 failed, 1 passed", out)

    def test_empty_manifest_empty_audio_and_manifest_level_mode(self):
        empty = self.write_json("empty.json", {"language": "en", "clips": []})
        heard = self.write_json("heard.json", {"a.wav": "Fold the yellow map"})
        for script, extra in (("transcript_check.py", ["--engine", "file", "--transcripts", heard]), ("text_precheck.py", [])):
            code, out, err = run(script, "--manifest", empty, *extra)
            self.assertEqual(code, 2, script + out)
            self.assertIn("the manifest lists no clips", err)
        manifest = self.write_json("clips.json", {"language": "en", "clips": [{"file": "a.wav", "text": "Fold the yellow map."}]})
        (self.tmp / "a.wav").write_bytes(b"")
        code, out, _ = run("transcript_check.py", "--manifest", manifest, "--engine", "file", "--transcripts", heard)
        self.assertEqual(code, 2, out)
        self.assertRegex(out, r"NOT MEASURED\s+a\.wav")
        self.assertIn("file is empty", out)
        tone(self.tmp / "a.wav", seconds=0.3)
        manifest = self.write_json("clips.json", {"language": "en", "mode": "narration",
                                                  "clips": [{"file": "a.wav", "text": "Fold the yellow map."}]})
        code, out, _ = run("transcript_check.py", "--manifest", manifest, "--engine", "file", "--transcripts", heard)
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"PASS\s+a\.wav\s+\[narration\]")
        bad = self.write_json("clips.json", {"mode": "story", "clips": [{"file": "a.wav", "text": "Fold the yellow map."}]})
        code, _, err = run("transcript_check.py", "--manifest", bad, "--engine", "file", "--transcripts", heard)
        self.assertEqual(code, 2)
        self.assertIn("\"mode\" must be", err)
        bad = self.write_json("clips.json", {"clips": [{"file": "a.wav", "text": "Fold the yellow map.", "mode": "Narration"}]})
        code, _, err = run("transcript_check.py", "--manifest", bad, "--engine", "file", "--transcripts", heard)
        self.assertEqual(code, 2)
        self.assertIn("\"mode\" must be", err)

    def test_engines_that_cannot_run_report_not_measured(self):
        manifest = self.manifest([{"file": "a.wav", "text": "Fold the yellow map."}])
        env = {key: value for key, value in os.environ.items() if key != "ELEVENLABS_API_KEY"}
        code, out, err = run("transcript_check.py", "--manifest", manifest, "--engine", "scribe", env=env)
        self.assertEqual(code, 2)
        self.assertIn("ELEVENLABS_API_KEY", err)
        self.assertIn("nothing was measured", out)
        code, out, err = run("transcript_check.py", "--manifest", manifest, "--engine", "file")
        self.assertEqual(code, 2)
        code, out, err = run("transcript_check.py", "--manifest", self.tmp / "none.json", "--engine", "file")
        self.assertEqual(code, 2)


class TextPrecheck(Base):
    def test_problems(self):
        problems, notes = text_precheck.check("Chapter 3 costs 5% more, e.g. at 9 a.m. approx. five NATO ships.", "en")
        self.assertEqual(len(problems), 2)
        self.assertIn("digits (3, 5, 9)", problems[0])
        self.assertIn("symbols (%)", problems[1])
        self.assertIn("abbreviations (e.g., a.m., approx.)", notes[0])
        self.assertIn("all capitals (NATO)", notes[1])
        self.assertEqual(text_precheck.check("The boat left the harbour at dawn. Nobody saw it go.", "en"), ([], []))
        self.assertEqual(text_precheck.check("[whispers] <break time=\"2s\"/> The boat left quietly.", "en"), ([], []))

    def test_short_texts(self):
        self.assertIn("only 1 word", text_precheck.check("Hurrah!", "en")[0][0])
        self.assertIn("only 2 words", text_precheck.check("[shouts] Well done!", "en")[0][0])
        self.assertEqual(text_precheck.check("Hurrah!", "en", min_words=0), ([], []))
        self.assertIn("no words: use a short sentence instead", text_precheck.check("[sighs]", "en")[0][0])
        self.assertEqual(text_precheck.check("One more time.", "en"), ([], []))

    def test_missing_diacritics_note(self):
        self.assertIn("no accented or special letters", text_precheck.check("Bugun hava cok guzel ve sicak olacak", "tr")[1][0])
        self.assertEqual(text_precheck.check("Bugün hava çok güzel ve sıcak olacak", "tr"), ([], []))
        self.assertEqual(text_precheck.check("Today the weather will be warm and fine", "en"), ([], []))

    def test_screen_text_parity(self):
        check = text_precheck.check
        self.assertEqual(check("Fold the yellow map.", "en", screen_text="Fold the yellow map"), ([], []))
        self.assertEqual(check("Fold the yellow map to go on.", "en", screen_text="Fold the yellow map"), ([], []))
        self.assertIn("differs from the spoken text at word 3", check("Fold the green map.", "en", screen_text="Fold the yellow map")[0][0])
        self.assertIn("5 spoken words after the end", check("Fold the yellow map, and then come back here.", "en",
                                                           screen_text="Fold the yellow map")[0][0])
        self.assertIn("differs", check("Fold the yellow.", "en", screen_text="Fold the yellow map")[0][0])

    def test_command_line(self):
        manifest = self.write_json("clips.json", {"language": "en", "clips": [
            {"file": "a.wav", "text": "The boat left the harbour at dawn."},
            {"file": "b.wav", "text": "Chapter 3 begins."},
            {"file": "c.wav", "text": "The NATO ships left at dawn."}]})
        code, out, _ = run("text_precheck.py", "--manifest", manifest)
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 3 texts: 1 with problems, 1 with notes only, 1 clean.", out)
        code, out, _ = run("text_precheck.py", "--text", "The boat left the harbour at dawn.", "--language", "en")
        self.assertEqual(code, 0, out)
        code, _, err = run("text_precheck.py")
        self.assertEqual(code, 2)
        code, _, err = run("text_precheck.py", "--manifest", self.tmp / "none.json")
        self.assertEqual(code, 2)


@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class LevelCheck(Base):
    def test_levels_targets_and_outliers(self):
        tone(self.tmp / "a.wav", seconds=3.0, level=0.5)
        tone(self.tmp / "b.wav", seconds=3.0, level=0.5)
        tone(self.tmp / "c.wav", seconds=3.0, level=0.5)
        code, out, _ = run("level_check.py", self.tmp, "--ffmpeg", FFMPEG)
        self.assertEqual(code, 0, out)
        self.assertIn("3 OK, 0 OUTSIDE, 0 NOT MEASURED", out)
        tone(self.tmp / "d.wav", seconds=3.0, level=0.03)
        code, out, _ = run("level_check.py", self.tmp, "--ffmpeg", FFMPEG)
        self.assertEqual(code, 1)
        self.assertRegex(out, r"OUTSIDE\s+\S*d\.wav.*LU from the batch median")
        code, out, _ = run("level_check.py", self.tmp / "a.wav", "--ffmpeg", FFMPEG, "--target", "-40")
        self.assertEqual(code, 1)
        self.assertIn("LU from the target", out)
        code, out, _ = run("level_check.py", self.tmp / "a.wav", "--ffmpeg", FFMPEG, "--max-peak", "-12")
        self.assertEqual(code, 1)
        self.assertIn("peak above -12.0 dBTP", out)

    def test_a_sine_measures_what_the_standard_says(self):
        import level_check
        tone(self.tmp / "full.wav", seconds=3.0, level=1.0, fade_out=False, rate=48000)
        loudness, peak = level_check.measure(self.tmp / "full.wav", FFMPEG)
        self.assertAlmostEqual(peak, 0.0, delta=0.3)
        tone(self.tmp / "half.wav", seconds=3.0, level=0.5, fade_out=False, rate=48000)
        self.assertAlmostEqual(loudness - level_check.measure(self.tmp / "half.wav", FFMPEG)[0], 6.0, delta=0.3)

    def test_two_clips_are_too_few_for_the_outlier_rule(self):
        tone(self.tmp / "a.wav", seconds=3.0, level=0.5)
        tone(self.tmp / "d.wav", seconds=3.0, level=0.03)
        code, out, _ = run("level_check.py", self.tmp, "--ffmpeg", FFMPEG)
        self.assertEqual(code, 0, out)
        self.assertIn("2 OK, 0 OUTSIDE", out)
        self.assertIn("Fewer than three files were measured", out)

    def test_too_short_is_not_measured(self):
        tone(self.tmp / "blip.wav", seconds=0.2)
        code, out, _ = run("level_check.py", self.tmp / "blip.wav", "--ffmpeg", FFMPEG)
        self.assertEqual(code, 2, out)
        self.assertIn("NOT MEASURED", out)


class LevelCheckWithoutFfmpeg(Base):
    def test_missing_ffmpeg_is_not_a_pass(self):
        tone(self.tmp / "a.wav")
        code, out, err = run("level_check.py", self.tmp / "a.wav", "--ffmpeg", self.tmp / "no-such-ffmpeg")
        self.assertEqual(code, 2)
        self.assertIn("NOT MEASURED", err)
        self.assertIn("nothing was measured", out)


class Gate(Base):
    def test_self_test(self):
        code, out, _ = run("gate.py", "--self-test")
        if FFMPEG:
            self.assertEqual(code, 0, out)
            self.assertIn("SELF-TEST PASSED", out)
        else:
            self.assertEqual(code, 2, out)      # the level check could not be tested: not a pass
            self.assertIn("SELF-TEST INCOMPLETE", out)
        self.assertNotIn("BLIND", out)

    def test_self_test_with_a_wrong_ffmpeg_path_is_incomplete_not_a_crash(self):
        env = dict(os.environ, VOICE_GATE_FFMPEG=str(self.tmp / "no-such-ffmpeg"))
        code, out, err = run("gate.py", "--self-test", env=env)
        self.assertEqual(code, 2, out + err)
        self.assertIn("SELF-TEST INCOMPLETE", out)
        self.assertNotIn("Traceback", err)

    def manifest(self, cut=False, text="The little boat left the harbour at dawn."):
        for name in ("a.wav", "b.wav", "c.wav"):
            tone(self.tmp / name, seconds=3.0, fade_out=not (cut and name == "b.wav"))
        clips = [{"file": name, "text": text} for name in ("a.wav", "b.wav", "c.wav")]
        heard = self.write_json("heard.json", {name: text for name in ("a.wav", "b.wav", "c.wav")})
        return self.write_json("clips.json", {"language": "en", "clips": clips}), heard

    @unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
    def test_all_steps_pass(self):
        manifest, heard = self.manifest()
        code, out, _ = run("gate.py", "--manifest", manifest, "--engine", "file", "--transcripts", heard, "--ffmpeg", FFMPEG)
        self.assertEqual(code, 0, out)
        self.assertIn("RESULT: every step passed.", out)
        code, out, _ = run("gate.py", "--manifest", manifest, "--no-listen", "--ffmpeg", FFMPEG)
        self.assertEqual(code, 2, out)
        self.assertIn("3 LISTENING   NOT FULLY MEASURED", out)
        self.assertIn("That is not a pass.", out)

    def test_one_failing_step_fails_the_gate(self):
        manifest, heard = self.manifest(cut=True)
        code, out, _ = run("gate.py", "--manifest", manifest, "--engine", "file", "--transcripts", heard)
        self.assertEqual(code, 1, out)
        self.assertIn("2 TAILS       FAILED", out)
        self.assertIn("3 LISTENING   passed", out)
        self.assertIn("RESULT: the gate FAILED.", out)
        manifest, heard = self.manifest(text="Chapter 3 begins here.")
        code, out, _ = run("gate.py", "--manifest", manifest, "--engine", "file", "--transcripts", heard)
        self.assertEqual(code, 1, out)
        self.assertIn("1 TEXT        FAILED", out)


if __name__ == "__main__":
    unittest.main()
