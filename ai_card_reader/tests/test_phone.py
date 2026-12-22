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
