"""The dictionary-first pronunciation of the local voice. Runs without the voice itself."""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import local_g2p  # noqa: E402

g = local_g2p.G2P(os.path.join(HERE, "lexicon"))


class Words(unittest.TestCase):
    def test_medical_words_come_from_the_dictionary(self):
        self.assertEqual(g.phonemes("achalasia"), "ˌAkəlˈAʒiə")
        self.assertEqual(g.phonemes("pruritus"), "pɹʊɹˈIɾəs")
        self.assertEqual(g.guessed, {})

    def test_the_medical_lexicon_fills_the_gaps(self):
        for word in ("difficile", "imatinib", "Haemophilus", "gonorrhoeae", "Willebrand"):
            self.assertIn("ˈ", g.phonemes(word), word)
        self.assertEqual(g.guessed, {})

    def test_endings_and_beginnings(self):
        self.assertEqual(g.phonemes("podocytes"), g.phonemes("podocyte") + "s")
        self.assertTrue(g.phonemes("hypercalcemia").startswith("hˌIpəɹ"))

    def test_acronyms(self):
        self.assertEqual(g.phonemes("SLE"), "ˌɛsˌɛlˈi")
        self.assertEqual(g.phonemes("IgA"), "ˌIʤˌiˈA")
        self.assertEqual(g.phonemes("RBCs"), "ˌɑɹbˌisˈiz")
        self.assertEqual(g.phonemes("HAART"), "hˈɑɹt")       # said as a word
        self.assertEqual(g.phonemes("WITHOUT"), g.phonemes("without"))  # emphasis, not letters
        self.assertEqual(g.phonemes("CD4"), "sˌidˈi fˈɔɹ")

    def test_numbers(self):
        self.assertEqual(local_g2p.number_words("7.5"), ["seven", "point", "five"])
        self.assertEqual(local_g2p.number_words("1,200"), ["one", "thousand", "two", "hundred"])
        self.assertEqual(local_g2p.number_words("3rd"), ["third"])
        self.assertEqual(local_g2p.number_words("20th"), ["twentieth"])

    def test_sound_depends_on_the_neighbours(self):
        self.assertIn("pɹizˈɛnts", g.phonemes("A man presents with fever."))
        self.assertIn("lˈɛd", g.phonemes("lead poisoning"))
        self.assertIn("lˈid", g.phonemes("lead two"))
        self.assertTrue(g.phonemes("the artery").startswith("ði"))
        self.assertTrue(g.phonemes("the vein").startswith("ðə"))

    def test_only_sounds_the_voice_knows(self):
        allowed = set("AIOWYbdfhijklmnpstuvwzæðŋɑɔəɛɜɡɪɹɾʃʊʌʒʤʧˈˌθᵊᵻɐ ,.;:!?—…()\"“”")
        for ps in g.medical.values():
            self.assertFalse(set(ps) - allowed, ps)


if __name__ == "__main__":
    unittest.main()
