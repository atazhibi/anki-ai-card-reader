"""The pipeline from card text to cached audio, with a stand-in for the voice."""

import os
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from ai_card_reader import text as T  # noqa: E402
from ai_card_reader.pipeline import Lines, Pipeline, Settings  # noqa: E402

S = Settings(voice="af_heart", voice_model="test", blank_word="blank", answer_whole_sentence=False,
             max_chars=1200, max_cache_mb=10)
CLOZE = Lines(question=f"{T.OPEN}Imatinib{T.CLOSE} treats CML with t(9;22); also give {T.OPEN}Na+{T.CLOSE}.", extra="Ca2+ ↑")


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.p = Pipeline(self.dir.name)
        self.said = []

        def speak_to(voice, text, wav_path):
            self.said.append((voice, text))
            with wave.open(wav_path, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(b"\0\0" * 2400)

        self.p.local.speak_to = speak_to

    def tearDown(self):
        self.dir.cleanup()

    def test_question_then_answer(self):
        self.assertTrue(os.path.exists(self.p.read(S, CLOZE, "question")))
        self.p.read(S, CLOZE, "answer")
        self.assertEqual([t for _, t in self.said],
                         ["blank treats CML with translocation 9 22; also give blank.", "Imatinib. sodium"])

    def test_leftovers_are_readings_no_card_uses(self):
        made = [self.p.read(S, CLOZE, side) for side in ("question", "answer", "extra")]
        self.p.prepare_reveals(S, CLOZE)
        earlier = self.p.audio(S, "an earlier wording of the question")
        current = self.p.readings_of(S, CLOZE)
        self.assertEqual(len(current), 5)  # question, answer, Extra and the two hidden answers
        self.assertEqual(self.p.leftovers(current), [])  # nothing made in the last hour is touched
        found = self.p.leftovers(current, younger_than=-1)
        self.assertEqual([path for path, _ in found], [earlier])
        self.assertGreater(found[0][1], 0)
        self.assertTrue(all(os.path.exists(path) for path in made))

    def test_everything_is_cached(self):
        first = self.p.read(S, CLOZE, "question")
        self.assertEqual(self.p.read(S, CLOZE, "question"), first)
        self.assertEqual(len(self.said), 1)
        self.p.read(S, CLOZE, "question") if False else None
        other = Settings(**{**S.__dict__, "voice": "bm_george"})
        self.assertNotEqual(self.p.read(other, CLOZE, "question"), first)

    def test_whole_sentence_answer_and_extra(self):
        whole = Settings(**{**S.__dict__, "answer_whole_sentence": True})
        self.p.read(whole, CLOZE, "answer")
        self.p.read(S, CLOZE, "extra")
        self.assertEqual([t for _, t in self.said],
                         ["Imatinib treats CML with translocation 9 22; also give sodium.", "calcium increased"])

    def test_front_back_card(self):
        card = Lines(question="What causes CML?", answer="t(9;22)")
        self.p.read(S, card, "question"); self.p.read(S, card, "answer")
        self.assertEqual([t for _, t in self.said], ["What causes CML?", "translocation 9 22"])

    def test_nothing_to_say(self):
        self.assertIsNone(self.p.read(S, Lines(question="What?", answer=" - "), "answer"))
        self.assertEqual(self.said, [])

    def test_one_answer_at_a_time(self):
        self.p.read_revealed(S, CLOZE, 1, 2, "Na+")
        self.p.read_revealed(S, CLOZE, 0, 2, "Imatinib")
        self.assertEqual([t for _, t in self.said], ["sodium", "Imatinib"])
        # the card shows a different number of answers than we count: say what it shows
        self.p.read_revealed(S, CLOZE, 2, 3, "↑ K+")
        self.assertEqual(self.said[-1][1], "increased potassium")
        self.assertIsNone(self.p.read_revealed(S, CLOZE, 5, 3, ""))

    def test_the_users_fixes_change_what_is_said(self):
        self.p.set_user_word("Imatinib", "ih mat in ib")
        self.p.read(S, CLOZE, "answer")
        self.assertEqual(self.said[-1][1], "ih mat in ib. sodium")
        self.p.set_user_word("imatinib", None)
        self.assertEqual(self.p.user_words(), {})

    def test_readings_ending_in_oh_are_made_again(self):
        from ai_card_reader import pipeline as P
        for spoken, again in (("No", True), ("vertigo", True), ("blood type O", True), ("No.", False), ("Yes", False), ("sodium", False)):
            self.assertEqual(bool(P._RESOUNDED8.search(spoken)), again, spoken)

    def test_swallowed_vowels_are_made_again(self):
        from ai_card_reader import pipeline as P
        for spoken, again in (("Coarctation of the aorta", True), ("Toxoid", True), ("the aortic valve", True),
                              ("omohyoid", True), ("steroid use", False), ("thyroid", False), ("sarcoidosis", False)):
            self.assertEqual(bool(P._RESOUNDED9.search(spoken)), again, spoken)
        for spoken, again in (("Streptococcus pneumoniae is a lancet-shaped diplococcus", True), ("larvae", True),
                              ("vertebrae", False), ("algae", False), ("Mae", False), ("pneumonia", False)):
            self.assertEqual(bool(P._RESOUNDED10.search(spoken)), again, spoken)

    def test_trim(self):
        for i in range(30):
            self.p.read(S, Lines(question=f"Card number {i} " + "word " * 5), "question")
        before = self.p.size_mb()
        self.p.trim(0)
        self.assertLess(self.p.size_mb(), before)


if __name__ == "__main__":
    unittest.main()
