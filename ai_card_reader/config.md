**AI Card Reader** reads cards aloud during review with a natural voice that runs on this Mac (free, offline, no account), and can put the readings on your iPhone and iPad. Most of this is easier to change in **Tools > AI Card Reader**.

- `enabled`: master switch. Also Tools > AI Card Reader, or `toggle_shortcut` during review.
- `local_voice`: the voice, such as `af_heart` (American female), `am_michael` (American male) or `bm_george` (British male). All 28 are in Tools > AI Card Reader > Voice.
- `speed`: playback speed, 0.5 to 3 (also in the Tools menu). The stored audio is reused at any speed.
- `read_question` / `read_answer`: which sides are read automatically.
- `answer_whole_sentence`: on cloze cards, `false` reads just the hidden answer; `true` reads the full sentence with the answer filled in.
- `read_extra_after_answer`: also read the Extra field after the answer. Otherwise press `extra_shortcut` to hear it.
- `blank_word`: what is said in place of the hidden answer.
- `question_fields`, `answer_fields`, `extra_fields`: field names to read; the first one that exists on the note and has text is used. Notes with none of the question fields (image occlusion) are skipped.
- `one_by_one_fields`: on AnKing-style notes, a field that makes the card reveal its answers one click at a time. On such cards each answer is read only when you reveal it, never all at once.
- `prefetch_cards`: how many upcoming cards to prepare ahead so audio starts instantly. 0 turns it off.
- `max_chars`: longer text is cut at a sentence end.
- `max_cache_mb`: stored audio is trimmed (least recently played first) above this size.
- `local_offered`: kept by the add-on (whether it has offered to install the voice).

Anki's own replay key (R) replays the reading; 5 pauses it.

## Pronunciation

The voice looks each word up before saying it: first in `lexicon/medical.json` (about 3,300 terms, drug names, organisms and eponyms from the AnKing Step deck), then in a general English dictionary, and only guesses from the spelling when a word is in neither. If you hear a word said wrong, use **Tools > AI Card Reader > Fix a pronunciation…**: type the word and how it should sound (plain syllables such as `diff iss ill ee`), listen, and save. Your fixes are kept in `user_files/pronunciations.json` and survive add-on updates. Audio already made for cards that contain the word is made again the next time they are read or prepared for the phone.

## iPhone and iPad (Tools > AI Card Reader > iPhone and iPad)

AnkiMobile can't run add-ons, so this Mac makes one small audio file per card side, named after the card (`_acr_<card id>_q.m4a`), and Anki's normal sync carries them over. A hidden line at the end of your card templates plays them. **Show progress…** says how far along it is and when to sync.

- `phone_sync`: whether this is on. Turn it on and off from the menu, not here: the menu also changes the card templates.
- `phone_auto_days`: cards due within this many days are prepared automatically in the background after Anki opens and after each sync. `-1` turns that off.
- `phone_auto_new`: how many upcoming new cards to prepare along with them.
- `phone_notetypes`, `phone_tts_was_on`: kept by the add-on so "Turn off" can undo its template changes.

The reading speed is built into the files (the phone has no speed setting for card audio), so after changing `speed` or the voice, files are remade the next time their cards are prepared. On this Mac the add-on keeps the files quiet while it reads the cards itself. Cards that reveal their answers one at a time get a question file only, so the phone never gives the answers away.
