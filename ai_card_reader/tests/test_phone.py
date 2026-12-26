"""The template lines for phone audio, and the wording rules."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from ai_card_reader import phone, text as T  # noqa: E402

FRONT = "<div>{{tts en_US voices=Apple_Samantha speed=1.3:cloze:Text }}{{cloze:Text}}</div>\n<!--\nANKIHUB_END\n-->"


class TemplateLines(unittest.TestCase):
    def test_added_at_the_end_with_tts_off(self):
        out = phone.add_audio_line(FRONT, "q")
        self.assertTrue(out.endswith("<!-- /AI Card Reader -->"))
        self.assertIn("[sound:_acr_{{CardID}}_q.m4a]", out)
        self.assertLess(out.index("ANKIHUB_END"), out.index("[sound:"))
        self.assertFalse(phone.has_tts(out))
        self.assertIn("<!--tts en_US voices=Apple_Samantha speed=1.3:cloze:Text -->", out)

    def test_adding_twice_changes_nothing(self):
        once = phone.add_audio_line(FRONT, "q")
        self.assertEqual(phone.add_audio_line(once, "q"), once)

    def test_removing_puts_the_template_back(self):
        added = phone.add_audio_line(FRONT, "a")
        self.assertEqual(phone.remove_audio_line(added, tts_back_on=True), FRONT)
        self.assertFalse(phone.has_tts(phone.remove_audio_line(added, tts_back_on=False)))

    def test_file_names(self):
        self.assertEqual(phone.file_name(12, "question"), "_acr_12_q.m4a")
        self.assertTrue(phone.FILE.match(phone.file_name(12, "answer")))
        self.assertFalse(phone.FILE.match("_acr_notes.m4a"))


class OpenFiles(unittest.TestCase):
    def test_the_records_file_is_closed_after_every_use(self):
        import shutil, subprocess, tempfile
        folder = tempfile.mkdtemp()
        try:
            media = os.path.join(folder, "media")
            os.makedirs(media)
            wav = os.path.join(folder, "a.wav")
            subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16", "/System/Library/Sounds/Tink.aiff", wav], check=True)
            phones = phone.Phone(folder)
            phones.export(wav, media, phone.file_name(1, "question"), 1.0)
            before = len(os.listdir("/dev/fd"))
            for i in range(60):
                phones.export(wav, media, phone.file_name(i % 3, "question"), 1.0)
                phones.cards()
            phones.forget([phone.file_name(1, "question")])
            self.assertLessEqual(len(os.listdir("/dev/fd")), before + 2)
        finally:
            shutil.rmtree(folder, ignore_errors=True)


class SuspendedCards(unittest.TestCase):
    def test_which_files_are_not_needed(self):
        names = [phone.file_name(1, "question"), phone.file_name(1, "answer"), phone.file_name(22, "question")]
        self.assertEqual(phone.card_of(names[2]), 22)
        self.assertEqual(phone.not_needed(names, {22}), names[:2])
        self.assertEqual(phone.not_needed(names, {1, 22}), [])

    def test_their_audio_is_deleted_and_shared_readings_stay(self):
        import shutil, subprocess, tempfile
        folder = tempfile.mkdtemp()
        try:
            media, audio = os.path.join(folder, "media"), os.path.join(folder, "audio")
            os.makedirs(media)
            stored = []
            for letter in "ab":
                name = letter * 64 + ".wav"
                os.makedirs(os.path.join(audio, name[:2]))
                stored.append(os.path.join(audio, name[:2], name))
                subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16", "/System/Library/Sounds/Tink.aiff", stored[-1]], check=True)
            other = os.path.join(media, "lecture.m4a")
            shutil.copy(stored[0], other)
            phones = phone.Phone(folder)
            q1, a1, q2 = phone.file_name(1, "question"), phone.file_name(1, "answer"), phone.file_name(2, "question")
            phones.export(stored[0], media, q1, 1.0)  # card 1 alone uses reading a
            phones.export(stored[1], media, a1, 1.0)  # reading b is shared with card 2
            phones.export(stored[1], media, q2, 1.0)
            with phones._db() as db:  # as files made by earlier versions were recorded
                db.execute("update files set source = null")
            freed = phones.remove(phone.not_needed(phone.files_in(media), {2}), media, audio)
            self.assertGreater(freed, 0)
            self.assertEqual(sorted(os.listdir(media)), sorted([q2, "lecture.m4a"]))
            self.assertFalse(os.path.exists(stored[0]))
            self.assertTrue(os.path.exists(stored[1]))
            self.assertEqual(phones.cards(), 1)
            # the card comes back: its file is made again
            subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16", "/System/Library/Sounds/Tink.aiff", stored[0]], check=True)
            self.assertTrue(phones.export(stored[0], media, q1, 1.0))
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _stored(self, folder, letters):
        import subprocess
        audio, stored = os.path.join(folder, "audio"), {}
        for letter in letters:
            name = letter * 64 + ".wav"
            os.makedirs(os.path.join(audio, name[:2]))
            stored[letter] = os.path.join(audio, name[:2], name)
            subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16", "/System/Library/Sounds/Tink.aiff", stored[letter]], check=True)
        return audio, stored

    def test_a_replaced_reading_is_dropped_unless_shared(self):
        import shutil, tempfile
        folder = tempfile.mkdtemp()
        try:
            media = os.path.join(folder, "media")
            os.makedirs(media)
            audio, stored = self._stored(folder, "abc")
            phones = phone.Phone(folder)
            q1, q2 = phone.file_name(1, "question"), phone.file_name(2, "question")
            phones.export(stored["a"], media, q1, 1.0)
            phones.export(stored["a"], media, q2, 1.0)
            # the same reading at another speed: nothing is replaced
            self.assertTrue(phones.export(stored["a"], media, q1, 1.5))
            self.assertTrue(os.path.exists(stored["a"]))
            # card 1 is worded differently now; card 2 still uses the old reading
            phones.export(stored["b"], media, q1, 1.5)
            self.assertTrue(os.path.exists(stored["a"]))
            # card 2 changes too: now nothing uses it
            phones.export(stored["c"], media, q2, 1.0)
            self.assertFalse(os.path.exists(stored["a"]))
            self.assertTrue(os.path.exists(stored["b"]) and os.path.exists(stored["c"]))
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_older_files_learn_which_reading_they_came_from(self):
        import shutil, tempfile
        folder = tempfile.mkdtemp()
        try:
            media = os.path.join(folder, "media")
            os.makedirs(media)
            audio, stored = self._stored(folder, "d")
            phones = phone.Phone(folder)
            phones.export(stored["d"], media, phone.file_name(7, "question"), 1.35)
            with phones._db() as db:
                db.execute("update files set source = null")
                db.execute("insert into files (name, made_from) values ('_acr_8_q.m4a', 'unknown')")
            self.assertEqual(phones.note_sources(audio), 1)
            with phones._db() as db:
                self.assertEqual(dict(db.execute("select name, source from files")),
                                 {"_acr_7_q.m4a": os.path.basename(stored["d"]), "_acr_8_q.m4a": ""})
            self.assertEqual(phones.note_sources(audio), 0)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_older_records_gain_the_new_column(self):
        import shutil, sqlite3, tempfile
        folder = tempfile.mkdtemp()
        try:
            db = sqlite3.connect(os.path.join(folder, "phone.db"))
            db.execute("create table files (name text primary key, made_from text not null)")
            db.execute("insert into files values ('_acr_5_q.m4a', 'x')")
            db.commit(); db.close()
            phones = phone.Phone(folder)
            self.assertEqual(phones.cards(), 1)
            self.assertEqual(phones.remove(["_acr_5_q.m4a"], folder, folder), 0)
            self.assertEqual(phones.cards(), 0)
        finally:
            shutil.rmtree(folder, ignore_errors=True)


class PlainWording(unittest.TestCase):
    def test_symbols_become_words_and_marks_stay(self):
        text = f"t(9;22) → ↑ activity; treat with {T.OPEN}imatinib{T.CLOSE}. PaO2 < 60 mmHg, 7.5%. CN VII palsy, lasts 3-5 days"
        out = T.plain_speakable(text)
        for said in ("translocation 9 22", "leads to", "increased", "less than 60 millimeters of mercury",
                     "7.5 percent", "cranial nerve seven", "3 to 5 days"):
            self.assertIn(said, out)
        self.assertTrue(T.marks_match(text, out))

    def test_deck_shorthand(self):
        for text, said in (
            ("sodium (Na^+) is 136-146 mEq/L", "sodium is 136 to 146 milliequivalents per liter"),
            ("Factors II, VII, IX, and X", "Factors two, seven, nine, and ten"),
            (f"type {T.OPEN}I{T.CLOSE} hypersensitivity", f"type {T.OPEN}one{T.CLOSE} hypersensitivity"),
            ("chest X-ray; penicillin V; administered IV", "chest X-ray; penicillin V; administered IV"),
            ("S. aureus spp.", "S aureus species"),
            ("CD4+ T cells in an HIV+ patient", "CD4 positive T cells in an HIV positive patient"),
            ("lower 1/3; BP 140/90; BRCA1/2", "lower one third; BP 140 over 90; BRCA1 or 2"),
            ("Sjögren", "Sjogren"),
        ):
            self.assertEqual(T.plain_speakable(text), said)

    def test_the_users_own_fixes(self):
        self.assertEqual(T.say_as("C difficile toxin", {"Difficile": "diff iss ill ee"}), "C diff iss ill ee toxin")


if __name__ == "__main__":
    unittest.main()
