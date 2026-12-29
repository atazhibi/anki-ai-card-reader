# StepSpeak: AnKing Step Deck Reader for Anki

Reads your cards aloud during review in a natural, human-sounding voice that runs on your own
computer. It is free, works offline, and needs no account or API key. Built for medical students
using the AnKing Step deck, and it works with any deck.

Formerly "AI Card Reader". An independent project, not affiliated with or endorsed by AnKing.

## What it does

- **Natural voice, on your own computer.** Uses the open Kokoro voice model (28 English voices,
  American and British). Nothing is sent anywhere; there is nothing to pay.
- **Says medical text the way a physician would.** `t(9;22)` is "translocation 9 22",
  `↑ Ca2+` is "increased calcium", `CN VII` is "cranial nerve seven", `mEq/L` is "milliequivalents per liter".
- **Medical pronunciation dictionary.** Every word is looked up before it is spoken. About
  3,300 terms, drug names, organisms and eponyms from the AnKing Step deck were added on top of
  a general English dictionary, so *difficile*, *ceftriaxone* and *Sjogren* come out right.
- **Fix a pronunciation.** If a word still sounds wrong, type how it should sound
  (`diff iss ill ee`), listen, save. It applies to every card.
- **Cloze-aware.** The question side says "blank" for the hidden answer; the answer side says
  the answer. On AnKing "one by one" cards each answer is read only when you reveal it.
- **iPhone and iPad.** AnkiMobile can't run add-ons, so your computer prepares a small audio file
  per card and Anki's normal sync carries it to your phone. A "Phone audio" link in Anki's top
  bar shows how far along it is and when to sync.
- Speed control (1x to 2.5x), a replay key, a key to hear the Extra field, and audio prepared
  ahead so cards start speaking at once.

## Requirements

- **macOS, Windows or Linux.** Developed and used daily on an Apple-silicon Mac. Windows and
  Linux support is new: the voice is installed and a card read on both at every change (by
  automated tests, on 64-bit Intel/AMD machines), but it has had little everyday use there yet.
  Please report problems.
- **Anki 25.07 or later** is recommended (the voice is built with the Python that ships with
  it). On older versions a Python 3.10 to 3.13 installed on the computer is used instead.
- About 600 MB of disk space and an internet connection for the one-time voice download.
- Nothing else to install: the audio tool that phone audio needs (ffmpeg) comes with the voice.

## Install

From [AnkiWeb](https://ankiweb.net/shared/info/495706806): in Anki choose Tools > Add-ons > Get Add-ons and enter the code **495706806**.
Or download `ai_card_reader.ankiaddon` from the Releases page and double-click it.

Restart Anki. The add-on offers to download the voice (about 500 MB, a few minutes; you can
keep studying). After that, start a review: cards are read aloud.

## Use

Everything is under **Tools > StepSpeak**:

| Item | What it does |
| --- | --- |
| Read cards aloud | On/off (also `Shift+R` during review) |
| Speed, Voice | Reading speed and one of 28 voices |
| Fix a pronunciation… | Teach the voice a word |
| Test the voice | Reads a sample sentence |
| iPhone and iPad | Turn phone audio on, see progress, prepare a whole deck |
| Remove unneeded audio… | Frees disk space: deletes audio for suspended cards and readings that are no longer used |

During review: `R` replays, `X` reads the Extra field, `5` pauses.

### iPhone and iPad

Choose *Tools > StepSpeak > iPhone and iPad > Read cards on iPhone and iPad too*. The add-on
adds one hidden line to the end of your card templates (a backup is saved first, and "Turn off"
removes it again), switches off the templates' own text-to-speech so cards aren't read twice, and
starts preparing the cards due in the next few days, today's cards first. When "Phone audio" in
Anki's top bar says "sync now", sync the computer, then sync the phone.

If something goes wrong, *Tools > StepSpeak > Show error log* has the details.

## How it works

1. The card's text is taken from the note's fields, with the active cloze marked.
2. `text.py` turns symbols, units and shorthand into words.
3. `local_g2p.py` turns each word into sounds: the medical lexicon first, then the general
   dictionary, then word endings and prefixes, and only as a last resort a guess from the spelling.
4. The Kokoro model speaks the sounds, in its own Python environment under `user_files/local`.
5. Audio is cached per sentence, so a card is only ever generated once per voice.

## Development

    python3 ai_card_reader/tests/test_text.py      # and test_pipeline, test_phone, test_g2p
    ./build.sh                                     # makes dist/ai_card_reader.ankiaddon

## Credits and licences

- This add-on: GNU AGPL v3 or later (see `LICENSE`), the same licence as Anki.
- Voice: [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) (Apache 2.0), run with
  [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) (MIT). Both are downloaded when
  the voice is installed, along with espeak-ng (GPL v3), which is used only for words found in
  no dictionary.
- Dictionaries: [Misaki](https://github.com/hexgrad/misaki) (Apache 2.0), unchanged, in
  `ai_card_reader/lexicon`.
- Not affiliated with Anki, AnKing or AnkiHub. The medical pronunciations were generated and
  cross-checked by software, not recorded from clinicians; a few will be wrong, which is what
  "Fix a pronunciation" is for.
