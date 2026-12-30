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


class Names(unittest.TestCase):
    """Letters and numbers that are part of a name."""

    def test_a_letter_joined_to_a_name_is_the_letter(self):
        A = g.letters["A"]
        self.assertEqual(g.phonemes("C3a, C4a, and C5a").count(A), 3)
        self.assertTrue(g.phonemes("A1c of 7").startswith(A))
        self.assertEqual(g.phonemes("A-a"), A + " " + A)
        self.assertIn("(" + A + ")", g.phonemes("Lp(a)"))
        # the little word is still the little word
        self.assertTrue(g.phonemes("a C3a level and a dog").startswith("ɐ "))
        self.assertIn(" ɐ ", g.phonemes("and a dog"))

    def test_people_organisms_and_drugs(self):
        self.assertEqual(g.phonemes("DiGeorge"), "dɪʤˈɔɹʤ")
        self.assertEqual(g.phonemes("DiGeorge's"), "dɪʤˈɔɹʤᵻz")
        self.assertTrue(g.phonemes("Crohn's").startswith("kɹˈOn"))
        self.assertEqual(g.phonemes("Chagas"), "ʧˈɑɡəs")
        self.assertEqual(g.phonemes("Listeria monocytogenes").split()[1], "mˌɑnOsItˈɑʤəniz")
        self.assertEqual(g.phonemes("Bacteroides"), "bˌæktəɹˈYdiz")
        self.assertEqual(g.phonemes("metoprolol"), "mətˈOpɹəlˌɔl")
        self.assertEqual(g.phonemes("Metoprolol"), "mətˈOpɹəlˌɔl")
        self.assertNotIn("tˌɛst", g.phonemes("dehydroepiandrosterone"))

    def test_numbers_inside_names(self):
        said = lambda words: " ".join(g.phonemes(w) for w in words.split())
        self.assertEqual(g.phonemes("P450"), said("P four fifty"))
        self.assertEqual(g.phonemes("gp120"), g.phonemes("gp") + " " + said("one twenty"))
        self.assertTrue(g.phonemes("FK506").endswith(said("five oh six")))
        self.assertTrue(g.phonemes("V600E").startswith(said("V six hundred")))
        self.assertIn(said("two zero two one zero"), g.phonemes("G20210A"))
        self.assertEqual(g.phonemes("CD4"), g.phonemes("CD") + " " + said("four"))
        self.assertEqual(g.phonemes("450 mg"), said("four hundred fifty") + " " + g.phonemes("mg"))  # a plain number

    def test_symbols_and_small_names(self):
        self.assertEqual(g.phonemes("Na"), g.phonemes("sodium"))
        self.assertEqual(g.phonemes("Fe"), g.phonemes("iron"))
        self.assertEqual(g.phonemes("Gi"), g.spell("GI"))
        self.assertEqual(g.phonemes("Vd"), g.spell("VD"))
        self.assertEqual(g.phonemes("mRNAs"), g.phonemes("mRNA") + "z")
        self.assertEqual(g.phonemes("Cas9"), "kˈæs " + g.phonemes("nine"))


class Roles(unittest.TestCase):
    """Words that sound different as a verb and as a noun or adjective."""

    def says(self, sentence, word, sound):
        words = sentence.split()
        self.assertEqual(g.phonemes(sentence).split()[words.index(word)].strip(".,?"), sound, sentence)

    def test_verbs(self):
        self.says("The pituitary gland consists of two lobes", "consists", "kənsˈɪsts")
        self.says("How does dengue fever affect bleeding time", "affect", "əfˈɛkt")
        self.says("Purkinje cells project to the deep nuclei", "project", "pɹəʤˈɛkt")
        self.says("The septum separates the atria", "separates", "sˈɛpəɹˌAts")
        self.says("Poliovirus replicates in the gut", "replicates", "ɹˈɛpləkˌAts")
        self.says("It rash and presents with fever", "presents", "pɹizˈɛnts")
        self.says("Condylomata rarely progress to carcinoma", "progress", "pɹəɡɹˈɛs")
        self.says("When does the neural tube close", "close", "klˈOz")
        self.says("Lipids diffuse across the membrane", "diffuse", "dəfjˈuz")

    def test_nouns_and_adjectives(self):
        self.says("Flat affect and apathy", "affect", "ˈæfˌɛkt")
        self.says("This causes an increase in preload", "increase", "ˈɪnkɹˌis")
        self.says("Signs of volume overload", "overload", "ˈOvəɹlˌOd")
        self.says("Exam shows diffuse muscle tenderness", "diffuse", "dəfjˈus")
        self.says("Does IgM fix complement proteins", "complement", "kˈɑmpləmənt")
        self.says("Do live attenuated vaccines work", "live", "lˈIv")
        self.says("A stimulator of tears, sweat and saliva", "tears,", "tˈɪɹz")
        self.says("Unvaccinated close contacts", "close", "klˈOs")

    def test_roles_told_from_the_sentence(self):
        self.says("How does gout present", "present", "pɹizˈɛnt")
        self.says("Symptoms may be present at birth", "present", "pɹˈɛzᵊnt")
        self.says("Urea rises (ADH present)", "present)", "pɹˈɛzᵊnt)")
        self.says("This leads to diffuse edema", "diffuse", "dəfjˈus")
        self.says("Esophageal tears follow vomiting", "tears", "tˈɛɹz")
        self.says("Tears are produced in the lacrimal gland", "Tears", "tˈɪɹz")
        self.says("Treat moderate pain", "moderate", "mˈɑdəɹət")
        self.says("Shared by people in close relationships", "close", "klˈOs")
        self.says("Injuries that separate midface from skull", "separate", "sˈɛpəɹˌAt")
        self.says("Two separate lesions", "separate", "sˈɛpəɹət")
        self.says("What are the clinical correlates", "correlates", "kˈɔɹələts")
        self.says("The patient does not object", "object", "əbʤˈɛkt")
        self.says("Stress precipitates an attack", "precipitates", "pɹisˈɪpətˌAts")


class Reviewed(unittest.TestCase):
    """Words corrected when every word on the cards' fronts was reviewed."""

    def test_stress_and_vowels(self):
        for word, sound in (
            ("nephropathy", "nəfɹˈɑpəθi"), ("axillary", "ˈæksəlˌɛɹi"), ("lipase", "lˈIpˌAs"), ("trisomy", "tɹˈIsOmi"),
            ("patent", "pˈAtᵊnt"), ("aqueous", "ˈAkwiəs"), ("villi", "vˈɪlˌI"), ("ribosomal", "ɹˌIbəsˈOmᵊl"),
            ("sclerosing", "skləɹˈOsɪŋ"), ("molluscum", "məlˈʌskəm"), ("multiforme", "mˌʌltifˈɔɹmi"),
            ("hypothermia", "hˌIpOθˈɜɹmiə"), ("chancre", "ʃˈæŋkəɹ"), ("bruit", "bɹˈui"), ("prion", "pɹˈiˌɑn"),
            ("thrombolysis", "θɹɑmbˈɑləsɪs"), ("biopsied", "bˈIɑpsid"), ("metatarsals", "mˌɛɾətˈɑɹsᵊlz"),
        ):
            self.assertEqual(g.phonemes(word), sound, word)
        self.assertEqual(g.phonemes("torsades de pointes"), "tɔɹsˈɑd də pwˈænt")

    def test_word_beginnings_are_not_glued_to_endings(self):
        self.assertIsNone(g.compound("gastropathy" + "x"))
        self.assertEqual(g.phonemes("vasogenic"), "vˌAzOʤˈɛnɪk")

    def test_abbreviations_said_as_words(self):
        for word, sound in (("HOCM", "hˈOkəm"), ("FENa", "fˈinɑ"), ("SCFE", "skˈɪfi"), ("PIPs", "pˈɪps"),
                            ("TURP", "tˈɜɹp"), ("VBAC", "vˈibæk"), ("SNPs", "snˈɪps"), ("MAD", "mˈæd")):
            self.assertEqual(g.phonemes(word), sound, word)

    def test_a_final_eye_sound_keeps_its_stress_mark(self):
        for word, sound in (("coli", "kˈOlˌI"), ("tetani", "tˈɛtənˌI"), ("loci", "lˈOsˌI"), ("fungi", "fˈʌnʤˌI"),
                            ("supply", "səplˈI"), ("hi", "hˈI"), ("Golgi", "ɡˈOlʤi")):
            self.assertEqual(g.phonemes(word), sound, word)

    def test_an_opening_vowel_before_a_stressed_one_is_marked(self):
        # unmarked, the "ay" of aorta shrinks to a glide: "yorta"
        for word, sound in (("aorta", "ˌAˈɔɹɾə"), ("aortic", "ˌAˈɔɹɾɪk"), ("iatrogenic", "ˌIˌætɹəʤˈɛnɪk"),
                            ("oasis", "ˌOˈAsɪs"), ("area", "ˈɛɹiə"), ("idea", "Idˈiə")):
            self.assertEqual(g.phonemes(word), sound, word)
        self.assertEqual(g.phonemes("of the aorta"), "ʌv ði ˌAˈɔɹɾə")

    def test_a_last_oy_sound_keeps_its_stress_mark(self):
        for word, sound in (("toxoid", "tˈɑksˌYd"), ("sarcoid", "sˈɑɹkˌYd"), ("corticosteroids", "kˌɔɹɾəkOstˈɛɹˌYdz"),
                            ("thyroid", "θˈIɹˌYd"), ("boy", "bˈY"), ("void", "vˈYd")):
            self.assertEqual(g.phonemes(word), sound, word)

    def test_latin_ae_ends_in_ay(self):
        for word, sound in (("pneumoniae", "numˈOniˌA"), ("influenzae", "ˌɪnfluˈɛnzˌA"), ("larvae", "lˈɑɹvˌA"),
                            ("herpesviridae", "hˌɜɹpizvˈɪɹədˌA"), ("petechiae", "pətˈikiˌA"), ("vertebrae", "vˈɜɹɾəbɹˌA"),
                            ("algae", "ˈælʤi")):
            self.assertEqual(g.phonemes(word), sound, word)
        self.assertEqual(g.phonemes("Streptococcus pneumoniae is").split()[1], "numˈOniˌA")

    def test_the_letter_a(self):
        self.assertEqual(g.phonemes("The a wave of the venous pulse").split()[1], "ˈA")
        self.assertEqual(g.phonemes("the a and v waves").split()[1], "ˈA")
        self.assertEqual(g.phonemes("A band").split()[0], "ˈA")
        self.assertEqual(g.phonemes("A site"), "ˈA sˈIt")
        self.assertEqual(g.phonemes("A wave of depolarization").split()[0], "ɐ")
        self.assertEqual(g.phonemes("It is a wave").split()[2], "ɐ")

    def test_capitals_inside_a_word(self):
        self.assertEqual(g.phonemes("HYPERcalcemia"), g.phonemes("hypercalcemia"))
        self.assertEqual(g.phonemes("CagA"), "kˈæɡ ˈA")
        self.assertEqual(g.phonemes("IgG"), "ˌIʤˌiʤˈi")
        self.assertEqual(g.phonemes("A minus"), "ˈA mˈInəs")


if __name__ == "__main__":
    unittest.main()
