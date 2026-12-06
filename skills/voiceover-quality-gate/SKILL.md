---
name: voiceover-quality-gate
description: Check narration text before generation and voiceover audio before publication. Use before text-to-speech generation (ElevenLabs or any other engine) to check the text, and after it when the user asks whether a clip is cut off, whether the voice said the right words, whether clips are equally loud, or wants a voiceover batch verified. Four checks over a manifest of clips and texts. A text check (digits, symbols, very short texts, screen text that differs from spoken text). A tail check for clips that stop at full level. A listening check that transcribes each clip with local Whisper or ElevenLabs Speech to Text and compares the words in order. A loudness and peak check with ffmpeg. A self-test proves the checks see known-bad input. With production lessons on wrong-language readings of short texts, cut tails and unreliable transcripts.
---

# Voiceover quality gate

Generated speech fails in ways that are easy to miss if all you check is that the file exists: the last syllable
is cut, a short text is read with another language's sounds, a word is swallowed, one clip is
twice as loud as the next. This skill measures those things, clip by clip, and says plainly
what it could not measure.

## Three rules

1. **Not measured is not a pass.** Every script has three outcomes: passed (exit code 0), failed
   (1), not measured (2). A missing program, a service error or a file that a check cannot read
   is reported as NOT MEASURED and never counted as clean. Listening with `--engine file` does
   not open the audio at all: it compares transcripts you supply. A file that cannot be decoded
   passes there. The tail and level checks report it as NOT MEASURED, so run them too.
2. **A measurement does not replace a person listening.** The gate shows that a clip does not
   stop at full level, that its words can be understood and that its level is in range. It cannot hear a wrong stress, a
   flat tone or a mispronounced name. Report "generated", "passed the gate" and
   "listened to by a person" as three separate facts.
3. **You do not accept a failing clip yourself.** Two JSON files list clips that a person has
   listened to and accepted, each with the reason: the allow file (`--allow`) for the tail check
   and the exceptions file (`--exceptions`) for the listening check. Add an entry only when the
   user says so, and write their reason into it.

## Before the first use on a machine

```
python "${CLAUDE_SKILL_DIR}/scripts/gate.py" --self-test
```

It feeds every check one good and one faulty input. If it does not end with SELF-TEST PASSED,
stop: a check that cannot see a planted fault will not see a real one. Run it again after
editing a default in the scripts.

What the checks need:

| Check | Needs |
|---|---|
| text check; tail check on WAV files | Python 3 only |
| tail check on MP3 and other formats; level check | ffmpeg: `--ffmpeg <path>`, or the `VOICE_GATE_FFMPEG` variable, or on the PATH, or the `imageio-ffmpeg` Python package |
| listening with `--engine whisper` | `pip install faster-whisper`; the first run downloads the model (several hundred megabytes for `small`) |
| listening with `--engine scribe` | `ELEVENLABS_API_KEY` in the environment; uploads the audio and uses credits. Ask the user before every run |
| listening with `--engine file` | transcripts the user made with any other tool; the audio itself is not opened |

## The manifest

One JSON file lists the clips and the text each one should say. Example:
`references/manifest.example.json`.

```json
{
  "language": "en",
  "aliases": { "harbor": "harbour" },
  "ignore_words": [],
  "clips": [
    { "file": "audio/intro.mp3", "text": "The little boat left the harbour at dawn." },
    { "file": "audio/map.mp3", "text": "Fold the yellow map and follow me.", "screen_text": "Fold the yellow map" }
  ]
}
```

- `file` is relative to the manifest's folder (or to `base_dir`, if the manifest sets it). `text`
  is exactly what is sent to the speech engine, audio tags included.
- `language`, `aliases`, `ignore_words` and `mode` can be set for the whole manifest and on a single clip.
  `ignore_words` lists words left out of the comparison. `mode` is `narration` or `clip` and
  overrides the choice by text length described under Listening.
- `screen_text` is the text shown on screen while the clip plays, if there is one.

Write the manifest from the source texts the audio is generated from. Do not write it from memory
and do not write it from a transcript.

## Order of work

If the project's `CLAUDE.md` has a section "Voiceover checks for this project" (the block from
this package's README), take the languages, the listening engine, the loudness target and who
approves paid runs from it.

### 1. Text, before anything is generated

```
python "${CLAUDE_SKILL_DIR}/scripts/text_precheck.py" --manifest clips.json
```

Fix every PROBLEM before generating: write digits and symbols out in words, put a text of one or
two words into a short sentence, and make the spoken text begin with the screen text. Make a
decision on each NOTE (abbreviations, words in capitals). This step is free; generation is not.

### Generate (between steps 1 and 2)

Use whatever the project uses. If you write the generation script yourself, save each take
through `save_verified` from `tail_check.py`: it measures the tail of every take and, when the end is cut,
asks for another, up to three takes in all.

### 2. Tails

```
python "${CLAUDE_SKILL_DIR}/scripts/tail_check.py" audio/
```

CUT means the clip stops while the voice is still loud. Generate it again. If the same text
keeps coming back cut, change the text as the lessons file describes. Music beds and loops end
loud on purpose: leave them out, or use `--skip-longer-than`.

### 3. Listening

```
python "${CLAUDE_SKILL_DIR}/scripts/transcript_check.py" --manifest clips.json --engine whisper
```

A clip whose text has twelve words or more is judged as narration: the words are compared in
order, and the clip fails when two or more words in a row are missing or added, or when the word
match is below 0.97. A clip with a shorter text fails when a word of three or more letters was
not heard, when the character match is below 0.6, or when the clip is under two seconds long and
was heard as another language. The two language codes are compared through a table of common
languages in `_text.py`, so "tr" and "tur" count as one language. When neither code is in the
table and one has two letters and the other three, the script cannot compare them: a note under
the clip says so, and the clip does not fail for it. To have such a pair compared, add the
language to `_THREE_TO_TWO` and `_TWO_TO_THREE` in `_text.py`.

When only single words differ, look at each pair. If the audio is right and the listener (the
speech-to-text engine) merely writes the word its own way (another spelling, a homophone, a
name), add the pair to `aliases`, the listener's spelling first: `"harbor": "harbour"`.
If the audio is wrong, generate again. Never change the text to make the transcript match.
With an online listening engine, `--repeat 2` listens twice more to a failing clip and decides by majority.

### 4. Levels

```
python "${CLAUDE_SKILL_DIR}/scripts/level_check.py" audio/ --target -16 --max-peak -1
```

Without `--target` it reports every clip and fails the ones more than 3 LU away from the batch median, when at least three clips were measured. Take the target from the project's rules or the platform's specification; do not
invent one.

### All at once

```
python "${CLAUDE_SKILL_DIR}/scripts/gate.py" --manifest clips.json --engine whisper --target -16 --max-peak -1
```

## What to do with each verdict

| Verdict | Meaning | Next step |
|---|---|---|
| CUT | ends at full level | generate again; if it repeats, change the text (lessons, section 2) |
| SILENT | no signal | the generation failed; generate again |
| QUIET END TOO LONG / QUIET START TOO LONG | silence at the end or the start beyond the limit you set | trim, or generate again |
| FAIL (listening) | words missing, added or not understood | read the lines under it; add an alias, or generate again |
| OUTSIDE (levels) | too loud, too quiet or with a peak above the limit | normalise, then measure again |
| SKIPPED (tails) | longer than the `--skip-longer-than` limit; the tail was not measured | check that it is music or a loop and not speech |
| NOT MEASURED | the check did not run for this clip | fix the cause and run again; do not report the clip as checked |
| ACCEPTED / EXCEPTION | a person listened and accepted it | nothing; the reason is printed with it |

## Report

Report to the user in this form:

```
BATCH: <manifest>, <n> clips, language <code>
SELF-TEST: passed on <date> / not run
TEXT: <result line>
TAILS: <result line>
LISTENING: <engine and model>, <result line>
LEVELS: <target or "no target">, <result line>
FAILED: <clip: what and what was done>
NOT MEASURED: <clip or step: why>
ACCEPTED BY A PERSON: <clip: who and why>
LISTENED TO BY A PERSON: <which clips, or "none yet">
```

## More

- `references/lessons.md`: what went wrong in production and what fixed it. Read it before
  writing narration text for a speech engine and when a clip keeps failing.
- Every script prints its options with `--help`.

## Limits

- The tail check finds an end that is cut at full level. It does not detect a clip that was cut
  and then faded out, nor a stray breath or echo after the last word.
- In a short clip, words of one or two letters are not checked one by one.
- Numbers are turned into words for English and Turkish only. In other languages write numbers
  as words in the text, or expect differences where the listener writes digits.
- A transcript cannot tell whether a name is pronounced correctly. The listener writes what it
  expects to hear.
