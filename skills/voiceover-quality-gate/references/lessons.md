# Lessons from production

What went wrong with generated speech in production, how it was found and what fixed it. The
audio in question came from ElevenLabs models in 2026: many short clips of one sentence or less
and some long narration, in English and Turkish. Other engines will differ in degree. The
examples are invented; the failures are not.

## 1. A text of one or two words is read in the wrong language

A single short Turkish word, sent as a clip of its own, came back with English sounds: the
speech-to-text engine wrote an unrelated English word. The same word inside a sentence, with the same voice,
was read correctly. Sending the language code with the request did not prevent it. The same
class of failure showed up in English with one-word exclamations.

- Do not generate a clip from fewer than three words. `text_precheck.py` reports it.
- When a single word is really needed, generate it inside a short sentence, then cut at
  the pauses and keep only that word.
- A word cut out this way is a one-word clip again. Leave the text check's word limit off for
  that manifest (`--min-words 0`), and list the clip in the exceptions file once a person has
  heard it.
- Inline phonetic spelling made things worse, not better.
- The check for it: transcribe clips under two seconds without a language hint and compare the
  language the engine detects with the language of the text. `transcript_check.py` does this.

## 2. The end of a clip is cut

Some takes stop while the voice is still at full level. On playback the last syllable sounds
chopped off. It happens more often with short texts and with texts that end on a stressed word.

- Measure every take. `tail_check.py` divides the level of the last 10 ms by the level of the
  loudest 10 ms.
  The threshold of 0.05 was set from reference clips: one known to be cut measured several times
  higher, and clips known to be clean measured far lower. Real batches also contain clips close
  to the threshold; those need a listen. Check your own engine with one clip you know is clean
  and one you know is cut.
- Generate again when a take is cut. `save_verified` does it, up to three takes.
- If the same text keeps coming back cut, add a few extra words at the end of the spoken text
  (up to four; the scripts call them carrier words), so that the cut, if it comes, falls on words that do not matter. The text shown on screen does not include them. `text_precheck.py` allows that many extra spoken
  words after the screen text and reports any beyond that as a PROBLEM.
- A loud exclamation at the very end can measure as cut when it is not. Listen to it. If it is
  fine, a person puts it in the allow file with the reason.
- Measure at the file's own sample rate. When the audio was resampled before measuring, clips
  near the threshold changed sides.

## 3. The words differ from the text

Engines that add expression can drop a short word or swallow a name. On long
narration this is easy to miss by ear.

- Compare in order. A comparison of word sets missed a dropped word that also occurred elsewhere
  in the text.
- Two or more missing or added words in a row are a failure. Single-word differences each need a look: they are either a real slip or the listener's own spelling.
- When a feature of the engine rewrites or tags the text before speaking, build the text to be
  sent afresh from the approved text, and compare the two word for word before generating.

## 4. The listener is not neutral

Speech-to-text is a measuring instrument with its own errors.

- **Normalise both sides before comparing.** Circumflex letters, line breaks inside the text,
  numbers written as digits and audio tags each produced false failures until both sides were
  brought to the same form.
- **It spells words its own way.** Regional spellings and homophones come back differently from
  the text ("harbour" as "harbor", "quay" as "key"). Put such pairs into
  `aliases`, the listener's spelling first: `"harbor": "harbour"`.
- **One wrong word can hide in a right sentence.** A single word read with another language's
  sounds passed a similarity check, because the rest of the sentence matched. For short clips
  every word of three or more letters has to be heard.
- **The same file can get two verdicts.** An online speech-to-text engine heard the same clip
  differently from
  one request to the next. Ask again for failing clips and decide by majority (`--repeat`).
- **An error is not a transcript.** Once a billing problem made every request fail, and the
  error text was compared as if it were what the voice had said: every clip looked broken. A
  failed request is NOT MEASURED, with its own exit code, and never a verdict.

## 5. A transcript does not prove pronunciation

The listener writes what it expects. It wrote an unusual name as a common first name
that sounds similar, although the voice had said the name correctly. The text was then changed
to a phonetic spelling to make the transcript match, and the audio that had been right became
wrong.

- Never change the text to please the listener. Add an alias for the name.
- Names, stress and tone are checked by a person listening.

## 6. A gate that reports nothing may see nothing

A check was wired into one path without the option that makes it strict, and faulty clips
passed with a clean report until one of them was noticed in use.

- Test every check against input that is known to be faulty. `gate.py --self-test` does it.
- "0 findings" is a result only when the check has been shown to find something.
- Count what was skipped and print it. A clip that was left out silently looks like a clip that
  passed.

## 7. Loudness drifts between takes and sessions

Clips generated on different days, with different voices or settings, differ in level by
several LU. In a sequence the audience hears every jump.

- Measure the batch (`level_check.py`) and normalise before mixing.
- Decide on one level for speech clips before the mix and one for the final mix, write both
  into the project's rules, and measure against them. Platforms publish their own targets; use
  those where they exist.

## 8. Say what a person has heard

"Generated", "passed the gate" and "listened to by a person" are three different states. A
report that merges them hides the one that matters most. The gate does not judge timing,
feeling or whether the voice fits the picture.
