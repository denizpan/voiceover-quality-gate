# Voiceover quality gate

A Claude Code skill and five scripts that check generated narration before it is published.
Text-to-speech fails quietly: the file exists, it plays, and the last syllable is cut, or a short text is read with another language's sounds, or a word is missing, or one clip is far
louder than the next. The gate measures these things clip by clip and says plainly what it
could not measure.

It works with audio from any engine. The lessons behind it come from production work with
ElevenLabs voices in English and Turkish.

## What it checks

| Step | Script | Finds | Needs |
|---|---|---|---|
| Text, before generating | `text_precheck.py` | digits, symbols, texts of one or two words, spoken text that departs from the text on screen | Python 3 |
| Tails | `tail_check.py` | clips that stop while the voice is still loud; optional limits on silence at either end | Python 3; ffmpeg for anything but plain WAV |
| Listening | `transcript_check.py` | missing, added or misheard words, by transcribing each clip and comparing in order; short clips heard as another language | faster-whisper on your machine, or an ElevenLabs key, or transcripts from any tool |
| Levels | `level_check.py` | clips outside a loudness target, peaks above a limit, one clip far from the rest of its batch | ffmpeg |
| All of it | `gate.py` | runs the four steps over one manifest; `--self-test` proves the checks see known-bad input | as above |

Every script has three outcomes: passed (exit code 0), failed (1), not measured (2). A missing
program or a failed request is never counted as a pass.

## Install

In Claude Code:

```
/plugin marketplace add denizpan/voiceover-quality-gate
/plugin install voiceover-quality-gate@voiceover-quality-gate
```

Then ask Claude to check a folder of clips. To run the scripts yourself, clone this repository
and run them from `skills/voiceover-quality-gate/scripts/`:

```
python gate.py --self-test
python gate.py --manifest clips.json --engine whisper --target -16 --max-peak -1
```

ffmpeg is looked for in this order: the `--ffmpeg` option, the `VOICE_GATE_FFMPEG` variable, the
PATH, and the `imageio-ffmpeg` Python package if it is installed.

For the listening check with local Whisper: `pip install faster-whisper`. The first run downloads
the model. With `--engine scribe` the audio is uploaded to ElevenLabs Speech to Text, which uses
credits; the key is read from the `ELEVENLABS_API_KEY` environment variable and is never written
anywhere.

## The manifest

One JSON file lists the clips and the text each one should say. A full example is in
`skills/voiceover-quality-gate/references/manifest.example.json`.

```json
{
  "language": "en",
  "aliases": { "harbor": "harbour" },
  "clips": [
    { "file": "audio/intro.mp3", "text": "The little boat left the harbour at dawn." },
    { "file": "audio/map.mp3", "text": "Fold the yellow map and follow me.", "screen_text": "Fold the yellow map" }
  ]
}
```

`aliases` holds single words that the listener (the speech-to-text engine) writes differently
from your text even though the audio is right: another spelling, a homophone, a name. The
listener's spelling comes first. `screen_text` is the text shown on screen while the clip plays.
The spoken text must begin with exactly those words; up to four extra words may follow.

## Customise for your project

The gate knows nothing about your voices, your languages or your loudness target. Put those in
the `CLAUDE.md` file at the root of your project. Copy this block and fill it in:

```markdown
## Voiceover checks for this project

- Audio lives in: <folder>; the manifest is: <path, or how it is built from the source texts>
- Languages: <codes, for example en, tr>
- Listening engine: <whisper with model small / scribe / transcripts from another tool>
- Paid listening engines: <who approves each run>
- Loudness: <target in LUFS and maximum true peak in dBTP, or "report only">
- Shortest text: <three words, or your own rule>
- Names and words the listener writes differently: <kept in "aliases" in the manifest>
- Accepted clips: <where the allow file (tail check, `--allow`) and the exceptions file (listening check, `--exceptions`) are; who may add to them>
- Listening by a person: <who listens, and which clips always get a listen>
```

Thresholds are set with command-line options of the individual scripts (`--threshold`,
`--min-words`, `--target`, `--tolerance`, `--max-spread`, `--repeat`). The self-test uses the
defaults: if you edit a default inside a script, run `python gate.py --self-test` again.

Languages: the text check and the tail and level checks do not depend on language. The text check asks for numbers in words in every language. The listening
check can also match digits with spoken words, for English and Turkish only. To add a language, give it a branch in `number_to_words` and a line in `NUMBER_LANGUAGES`, both in `_text.py`.

## What is tested, and what is not

Tested in December 2026 on Windows 10 with Python 3.14 and ffmpeg 8.1:

- 33 automated tests (`python -m unittest discover -s tests`) with synthetic audio and
  transcripts from a file. The ffmpeg tests are skipped when ffmpeg is not installed.
- The tail check against the production script it was ported from, on more than 2,000 real MP3 clips:
  the same verdict and the same ratio on every clip.
- The whole gate on spoken audio (not test tones) made with the Windows speech synthesiser, heard by
  faster-whisper (model `small`) on the same machine: clean clips passed; a clip cut at full level, a clip with a passage removed and a clip with one wrong word in its text each failed
  at the right step.
- Turkish text handling, by unit tests only: dotted and dotless i, circumflex letters, numbers in words.
- The plugin installed from GitHub into an empty Claude Code configuration folder: the installed
  files were the audited ones, and `gate.py --self-test` passed from the installed copy, with
  ffmpeg available.

Not tested:

- The `scribe` engine in this package. Its request is modelled on the one used in production
  (same address, header and field names); no request was sent to the service while this package
  was prepared. The default model name, `scribe_v1`, is the one that was in use then; ElevenLabs
  lists newer ones, which you can pass with `--scribe-model`.
- macOS and Linux.
- The listening check on real Turkish audio in this package. The rules for it come from
  production use; here they are covered by unit tests only.
- The thresholds on audio from speech engines other than ElevenLabs. The tail threshold was set
  on ElevenLabs output.
- Python versions before 3.14.

## Limits

- A measurement does not replace a person listening. The gate cannot hear a wrong stress, a flat tone or
  a mispronounced name.
- The tail check finds an end cut at full level. It does not detect a clip that was cut and then
  faded out, nor a stray breath or echo after the last word.
- Speech-to-text has its own errors. Read
  `skills/voiceover-quality-gate/references/lessons.md` before trusting or distrusting a transcript.

This is an independent tool. It is not affiliated with or endorsed by ElevenLabs, OpenAI or the
authors of faster-whisper and ffmpeg.

## Related

- [elevenlabs-skill](https://github.com/denizpan/elevenlabs-skill): ElevenLabs guide for prompting, voice design and the API
- [kling-ai-skill](https://github.com/denizpan/kling-ai-skill): Kling AI video guide
- [denetci-ajani](https://github.com/denizpan/denetci-ajani): an independent auditor agent that checks work before it is called done (in Turkish)
- [translation-bible](https://github.com/denizpan/translation-bible): professional translation and natural writing standards
- [turkce-dil-uzmanlari](https://github.com/denizpan/turkce-dil-uzmanlari): Turkish and English language experts with a live Turkish dictionary checker
- [chatgpt-claude-bridge](https://github.com/denizpan/chatgpt-claude-bridge): a local mailbox that lets Claude Code and Codex leave each other messages
- [public-release-audit](https://github.com/denizpan/public-release-audit): audits a private skill, plugin or repository before it is published
- [picture-book-kit](https://github.com/denizpan/picture-book-kit): writes the text of a children's picture book and builds a fixed-layout EPUB 3 from finished page images
- [kids-content-review-board](https://github.com/denizpan/kids-content-review-board): AI readers for children's stories and texts, and a safety and privacy check for the pages and apps that carry them

## Licence

MIT. See `LICENSE`.

---

Seslendirme kalite kapısı (İngilizce). Metinden üretilen seslendirmeyi yayından önce denetler:
üretimden önce metne bakar (rakam, simge, çok kısa metin, ekran metniyle uyuşmayan seslendirme
metni); sonu kesilmiş klipleri bulur; sesi yazıya döküp metinle sırayla karşılaştırır; ses
seviyesini ve tepe değerini ölçer. Ölçemediği şeyi "ölçülemedi" diye bildirir, geçti saymaz.
İngilizce ve Türkçe için sayıları yazıya çevirir; Türkçede noktalı ve noktasız i'yi ayırır,
şapkalı harfi şapkasızıyla aynı sayar. Kendi projene uyarlamak için "Customise for your project"
bölümündeki bloğu projenin kökündeki `CLAUDE.md` dosyasına kopyalayıp doldur.
