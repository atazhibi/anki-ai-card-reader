"""Run with:  python3 -m unittest discover -s tests   (from the add-on folder)"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from ai_card_reader import text as T  # noqa: E402

O, C = T.OPEN, T.CLOSE


class Cloze(unittest.TestCase):
    def test_active_marked_others_shown(self):
        f = "{{c1::Minimal change disease}} is the most common {{c2::nephrotic}} syndrome"
        self.assertEqual(T.mark_cloze(f, 1), f"{O}Minimal change disease{C} is the most common nephrotic syndrome")
        self.assertEqual(T.mark_cloze(f, 2), f"Minimal change disease is the most common {O}nephrotic{C} syndrome")

    def test_hint_removed(self):
        self.assertEqual(T.mark_cloze("x {{c1::ACE inhibitors::drug class}} y", 1), f"x {O}ACE inhibitors{C} y")
        self.assertEqual(T.mark_cloze("x {{c2::ACE inhibitors::drug class}} y", 1), "x ACE inhibitors y")

    def test_same_number_twice(self):
        m = T.mark_cloze("{{c1::A}} and {{c1::B}} cause {{c2::C}}", 1)
        self.assertEqual(m, f"{O}A{C} and {O}B{C} cause C")
        self.assertEqual(T.question_text(m), "blank and blank cause C")
        self.assertEqual(T.answer_text(m, False), "A. B")

    def test_nested(self):
        f = "{{c1::outer {{c2::inner}} tail}} end"
        self.assertEqual(T.mark_cloze(f, 1), f"{O}outer inner tail{C} end")
        self.assertEqual(T.mark_cloze(f, 2), f"outer {O}inner{C} tail end")

    def test_html_and_braces_inside(self):
        f = "<b>{{c1::Ca<sup>2+</sup>}}</b> binds {{c2::troponin C}}; t(9;22) {x}"
        m = T.html_to_text(T.mark_cloze(f, 1))
        self.assertEqual(m, f"{O}Ca^2+{C} binds troponin C; t(9;22) {{x}}")

    def test_image_occlusion_cloze_dropped(self):
        self.assertEqual(T.mark_cloze("{{c1::image-occlusion:rect:left=.1:top=.2}}", 1), "")

    def test_question_never_contains_answer(self):
        m = T.mark_cloze("Drug of choice is {{c1::vancomycin}}.", 1)
        self.assertNotIn("vancomycin", T.question_text(m))
        self.assertEqual(T.question_text(m), "Drug of choice is blank.")
        self.assertEqual(T.answer_text(m, False), "vancomycin")
        self.assertEqual(T.answer_text(m, True), "Drug of choice is vancomycin.")

    def test_adjacent_blanks_merge(self):
        self.assertEqual(T.question_text(f"a {O}x{C} {O}y{C} b"), "a blank b")


class Html(unittest.TestCase):
    def test_strips_media_and_tags(self):
        h = 'Sign of <i>X</i><br><img src="a.png">[sound:a.mp3]<div>second&nbsp;line &amp; more</div><style>.a{}</style>'
        self.assertEqual(T.html_to_text(h), "Sign of X. second line & more")

    def test_lists_become_sentences(self):
        self.assertEqual(T.html_to_text("<ul><li>one</li><li>two.</li><li>three</li></ul>"), "one. two. three")

    def test_empty(self):
        self.assertEqual(T.html_to_text('<img src="x.png"><br>'), "")


class Marks(unittest.TestCase):
    def test_marks_match(self):
        self.assertTrue(T.marks_match(f"a {O}b{C}", f"A {O}bee{C}"))
        self.assertFalse(T.marks_match(f"a {O}b{C}", "A bee"))
        self.assertFalse(T.marks_match(f"a {O}b{C}", f"A {C}bee{O}"))
        self.assertTrue(T.marks_match("plain", "plain text"))

    def test_shorten(self):
        s = "First sentence here. Second sentence here. Third."
        self.assertEqual(T.shorten(s, 45), "First sentence here. Second sentence here.")
        self.assertEqual(T.shorten(s, 500), s)
        cut = T.shorten(f"Some words then {O}a long hidden answer{C} more", 25)
        self.assertEqual(cut.count(O), cut.count(C))


class WholeWords(unittest.TestCase):
    def say(self, note, n=1):
        marked = T.html_to_text(T.mark_cloze(note, n))
        return (T.question_text(T.plain_speakable(marked)), T.answer_text(T.plain_speakable(T.whole_words(marked)), False))

    def test_part_of_a_word_is_answered_with_the_whole_word(self):
        note = ("In early diabetic nephropathy, damage results in {{c1::microalbumin}}uria, partly due to "
                "degradation of heparan sulfate by {{c2::heparanase::enzyme}}")
        question, answer = self.say(note)
        self.assertEqual(answer, "microalbuminuria")
        self.assertIn("blank uria", question)
        self.assertEqual(self.say(note, 2)[1], "heparanase")

    def test_start_middle_and_both_ends(self):
        self.assertEqual(self.say("an hyper{{c1::kal}}emia state")[1], "hyperkalemia")
        self.assertEqual(self.say("it {{c1::increase}}s output")[1], "increases")
        self.assertEqual(self.say("pre{{c1::load}} falls")[1], "preload")

    def test_whole_words_and_neighbours_are_left_alone(self):
        self.assertEqual(self.say("caused by {{c1::renal failure}}, mostly")[1], "renal failure")
        self.assertEqual(self.say("{{c1::A}} {{c1::B}}"), self.say("{{c1::A}} {{c1::B}}"))
        self.assertEqual(T.whole_words("x ⟦a⟧ y ⟦b⟧."), "x ⟦a⟧ y ⟦b⟧.")
        self.assertEqual(T.whole_words("⟦a⟧⟦b⟧").count(T.OPEN), 2)
        self.assertEqual(T.whole_words("⟦Na⟧+ and ⟦X⟧-linked"), "⟦Na⟧+ and ⟦X⟧-linked")


class Shorthand(unittest.TestCase):
    def test_cranial_nerves(self):
        say = T.plain_speakable
        self.assertEqual(say("CN III (oculomotor)"), "cranial nerve three (oculomotor)")
        self.assertEqual(say("CNs IX and X"), "cranial nerves nine and ten")
        self.assertEqual(say("⟦CN VII⟧ palsy"), "⟦cranial nerve seven⟧ palsy")
        self.assertIn("CN negative", say("cyanide (CN-)"))

    def test_degrees_that_mean_rank(self):
        say = T.plain_speakable
        self.assertEqual(say("2° to contact lens use"), "secondary to contact lens use")
        self.assertEqual(say("1° hyperparathyroidism"), "primary hyperparathyroidism")
        self.assertEqual(say("3° AV block"), "third-degree AV block")
        self.assertEqual(say("39 °C"), "39 degrees Celsius")
        self.assertEqual(say("a 45° angle"), "a 45 degrees angle")

    def test_chart_shorthand(self):
        say = T.plain_speakable
        self.assertEqual(say("3 days s/p transplant in a 5 y/o with N/V"),
                         "3 days status post transplant in a 5 year old with nausea and vomiting")
        self.assertEqual(say("sentinel LN Bx; IgA Abs"), "sentinel lymph node biopsy; IgA antibodies")


class MoreShorthand(unittest.TestCase):
    def test_numbers_and_names(self):
        say = T.plain_speakable
        self.assertEqual(say("patients in their 20s and 30s"), "patients in their twenties and thirties")
        self.assertEqual(say("2/3rds of cases"), "two thirds of cases")
        self.assertEqual(say("2x normal"), "2 times normal")
        self.assertEqual(say("cytochrome P-450"), "cytochrome P450")
        self.assertEqual(say("NF-κB"), "NF-kappa B")
        self.assertEqual(say("1,25-(OH)2 vitamin D"), "1 25 dihydroxy vitamin D")
        self.assertEqual(say("IgG Ab to the Ag"), "IgG antibody to the antigen")


class CardHabits(unittest.TestCase):
    def test_a_or_an(self):
        say = T.plain_speakable
        self.assertEqual(say("acts as a(n) osmotic laxative"), "acts as an osmotic laxative")
        self.assertEqual(say("is a(n) benign tumor"), "is a benign tumor")
        self.assertEqual(say("a(n) unilateral lesion and a(n) uncommon one"), "a unilateral lesion and an uncommon one")
        self.assertEqual(say("a(n) MRI or a(n) CT"), "an MRI or a CT")
        self.assertEqual(say("a(n) STEMI, a(n) REM stage, a(n) NSTEMI"), "a STEMI, a REM stage, an NSTEMI")
        self.assertEqual(say("a(n) 8-year-old; a(n) one-time dose"), "an 8-year-old; a one-time dose")
        self.assertEqual(say(f"is a(n) {T.OPEN}inhibitor{T.CLOSE}"), f"is a {T.OPEN}inhibitor{T.CLOSE}")

    def test_small_shorthand(self):
        say = T.plain_speakable
        self.assertEqual(say("3'→5' exonuclease"), "3 prime to 5 prime exonuclease")
        self.assertEqual(say("Elderly women (~70 years)"), "Elderly women (about 70 years)")
        self.assertEqual(say("females (~40 y.o.)"), "females (about 40 years old)")
        self.assertEqual(say("feeds (q2h)"), "feeds (every 2 hours)")
        self.assertEqual(say("The bundle of His and the His-Purkinje system. His fever"), "The bundle of Hiss and the Hiss-Purkinje system. His fever")
        self.assertEqual(say("teeth (aka notched incisors)"), "teeth (also known as notched incisors)")


class Reviewed(unittest.TestCase):
    """Wording corrected when every card front was reviewed."""

    def same(self, pairs):
        for written, said in pairs:
            self.assertEqual(T.plain_speakable(written), said, written)

    def test_roman_numerals(self):
        self.same((
            ("CN III, IV, V1, VI", "cranial nerves three, four, V1, six"),
            ("CN II and III", "cranial nerves two and three"),
            ("Grade I-II (out of VI)", "Grade one to two (out of six)"),
            ("V, VI, VII, and VIII", "five, six, seven, and eight"),
            ("angiotensin II-bound", "angiotensin two-bound"),
            ("class IC antiarrhythmics", "class one C antiarrhythmics"),
            ("NFII", "NF two"),
            ("penicillin V", "penicillin V"),
        ))

    def test_greek_letters_are_their_own_word(self):
        self.same((
            ("TGFβ and IκB", "TGF beta and I kappa B"), ("πc", "pi c"), ("11β-hydroxylase", "11 beta-hydroxylase"),
            ("a(n) α2-adrenergic agonist", "an alpha 2-adrenergic agonist"), ("β-blocker", "beta-blocker"),
        ))

    def test_signs(self):
        self.same((
            ("65+ years", "65 plus years"), ("CD4+ count", "CD4 count"), ("CD8+ T cells", "CD8 positive T cells"),
            ("NAD^+", "NAD plus"), ("Na^+-K^+-2Cl^- cotransporter", "sodium-potassium-2chloride cotransporter"),
            ("HPO4^2-", "HPO4 2 minus"), ("less than -2.5", "less than negative 2.5"),
            ("IL-4, -5, and -13", "IL-4, -5, and -13"), ("1 - specificity", "1 minus specificity"),
            ("p^2 + 2pq + q^2 = 1", "p squared plus 2pq plus q squared equals 1"),
            ("Colon >> Gastric", "Colon much greater than Gastric"), ("≥ 2 of the following", "at least 2 of the following"),
        ))

    def test_sums_and_lists(self):
        self.same((
            ("SV = EDV - ESV", "SV equals EDV minus ESV"), ("EF = SV / EDV", "EF equals SV over EDV"),
            ("pain = HTN / MI / stroke", "pain equals hypertension or MI or stroke"),
            ("fever / chills", "fever or chills"), ("stage (3 - 5 years old)", "stage (3 to 5 years old)"),
            ("ampicillin / penicillin", "ampicillin or penicillin"),
            ("piperacillin/tazobactam", "piperacillin-tazobactam"), ("nausea/vomiting", "nausea and vomiting"),
        ))

    def test_ratios_and_rates(self):
        self.same((
            ("BUN:creatinine ratio of 15:1", "BUN to creatinine ratio of 15 to 1"), ("LH:FSH", "LH to FSH"),
            ("O157:H7", "O157:H7"), ("3 waves/minute", "3 waves per minute"), ("T12/L1", "T12/L1"),
            ("HIV-1/2", "HIV-1 or 2"), ("CDK 4/6", "CDK 4 and 6"), ("a 2/6 systolic murmur", "a 2 out of 6 systolic murmur"),
            ("lateral 3 1/2 fingers", "lateral 3 and a half fingers"), ("C5-T1", "C5 to T1"),
            ("between 1 - 3 days", "between 1 and 3 days"), ("2,3-BPG", "2 3-BPG"),
        ))

    def test_units(self):
        self.same((
            ("> 1 cm", "greater than 1 centimeter"), ("2 cm", "2 centimeters"), ("0.1 mg", "0.1 milligrams"),
            ("area > 1 cm^2", "area greater than 1 square centimeter"), ("80 μm^3", "80 cubic micrometers"),
            ("an 8-cm mass", "an 8-centimeter mass"), ("(kg)", "(kilograms)"), ("0.2 mV", "0.2 millivolts"),
            ("40 ms", "40 milliseconds"), ("< 8 y.o.", "less than 8 years old"), ("a 5 y.o. boy", "a 5 year old boy"),
            ("10 yr. risk", "10 year risk"), ("q10y", "every 10 years"), ("70 cm H2O", "70 centimeters of water"),
        ))

    def test_plurals_in_brackets(self):
        self.same((
            ("Which neurotransmitter(s) is/are metabolized", "Which neurotransmitters are metabolized"),
            ("within one day(s)", "within one day"), ("bud(s) contribute(s)", "buds contribute"),
            ("type(s) of receptor(s)", "types of receptors"),
        ))

    def test_shorthand_read_in_full(self):
        self.same((
            ("CXR shows HTN", "chest X-ray shows hypertension"), ("IFN-γ", "interferon-gamma"),
            ("POD 3", "postoperative day 3"), ("SQ injection", "subcutaneous injection"),
            ("given SQ", "given subcutaneously"), ("anti-HBs", "anti-HB S"), ("99mTc-pertechnetate", "technetium 99m-pertechnetate"),
            ("Long buccal n. Mental n.", "Long buccal nerve. Mental nerve."), ("Vibrio spp.?", "Vibrio species?"),
            ("t(9;22) translocation", "9 22 translocation"), ("hemoglobin H (hemoglobin H)", "hemoglobin H"),
            ("None :)", "None"), ('a(n) "onion-skin" appearance', 'an "onion-skin" appearance'), ("a(n) M spike", "an M spike"),
        ))

    def test_subscripts(self):
        self.assertEqual(
            T.html_to_text("R<sub>total</sub> = R<sub>1</sub>; H<sub>2</sub>O; V<sub>d</sub>; P<sub>pulm artery</sub>"),
            "R total = R1; H2O; Vd; P pulm artery",
        )

    def test_picture_credits_are_not_read(self):
        self.assertEqual(T.html_to_text("Koplik spots<br>Photo credit: CDC, via Wikimedia Commons"), "Koplik spots")
        self.assertEqual(T.html_to_text("See www.example.org for more"), "See for more")


class SignsInsideHiddenAnswers(unittest.TestCase):
    """A sign or unit is read the same whether or not a hidden answer starts or ends beside it."""

    def say(self, note, n=1):
        marked = T.html_to_text(T.mark_cloze(note, n))
        return (T.question_text(T.plain_speakable(marked)), T.answer_text(T.plain_speakable(T.whole_words(marked)), False))

    def test_greater_and_less_than(self):
        self.assertEqual(self.say("Screen women {{c1::&gt; 65}} years old"), ("Screen women blank years old", "greater than 65"))
        self.assertEqual(self.say("PSA {{c1::&lt;4}} ng/mL is normal")[1], "less than 4")
        self.assertEqual(self.say("{{c1::>50}} years")[1], "greater than 50")
        self.assertEqual(self.say("Fever {{c1::>}} 38 C"), ("Fever blank 38 C", "greater than"))
        self.assertEqual(self.say("Fever > {{c1::38}} C"), ("Fever greater than blank C", "38"))

    def test_other_signs_and_units(self):
        self.assertEqual(self.say("sodium is {{c1::136 - 146}} mEq/L"), ("sodium is blank milliequivalents per liter", "136 to 146"))
        self.assertEqual(self.say("sodium is {{c1::136}} - {{c1::146}} mEq/L")[0], "sodium is blank to blank milliequivalents per liter")
        self.assertEqual(self.say("there is {{c1::~ 15}} g/dL")[1], "about 15")
        self.assertEqual(self.say("size is {{c1::15}} mm")[0], "size is blank millimeters")
        self.assertEqual(self.say("{{c1::CD8+}} T cells")[1], "CD8 positive")
        self.assertEqual(self.say("CN {{c1::IX}} and X exit"), ("cranial nerves blank and ten exit", "nine"))
        self.assertEqual(self.say("pressure is {{c1::120 / 80 mmHg}}")[1], "120 over 80 millimeters of mercury")

    def test_an_emphatic_no_is_not_nitric_oxide(self):
        self.assertEqual(T.plain_speakable("NO! It does not"), "No! It does not")
        self.assertEqual(T.plain_speakable("NO synthase makes NO"), "NO synthase makes NO")

    def test_marks_stay_on_the_same_words(self):
        self.assertEqual(self.say("{{c1::↓}} platelets. {{c1::↑}} PT. {{c1::↑}} PTT"), ("blank platelets. blank PT. blank PTT", "decreased. increased"))
        self.assertEqual(self.say("blocks β{{c1::1}} receptors")[0], "blocks beta blank receptors")
        self.assertEqual(self.say("{{c1::micro}}albuminuria"), ("blank albuminuria", "microalbuminuria"))
        self.assertEqual(self.say("acts as a(n) {{c1::osmotic}} laxative"), ("acts as a blank laxative", "osmotic"))
        self.assertEqual(self.say("Blow to the knee = {{c1::MCL / LCL}} tear")[1], "MCL or LCL")


class ShorthandSaidInFull(unittest.TestCase):
    def read(self, note, n=1):
        said = T.plain_speakable(T.html_to_text(T.mark_cloze(note, n)))
        return T.question_text(said), T.answer_text(said, False)

    def test_shorthand_is_said_in_full(self):
        self.assertEqual(
            self.read("platelets bind {{c1::vWF}} using the {{c2::GPIb}} receptor"),
            ("platelets bind blank using the GP one B receptor", "von Willebrand factor"),
        )
        self.assertEqual(T.plain_speakable("bradycardia (HR < 110 bpm) and BP 90/60"),
                         "bradycardia (heart rate less than 110 beats per minute) and blood pressure 90 over 60")
        self.assertEqual(T.plain_speakable("Type IV HSRs in type 1 DM and T2DM"),
                         "Type four hypersensitivity reactions in type 1 diabetes mellitus and type 2 diabetes mellitus")
        self.assertEqual(T.plain_speakable("Streptococcus pyogenes (GAS)"), "Streptococcus pyogenes (group A strep)")

    def test_not_twice_when_the_card_spells_it_out(self):
        self.assertEqual(T.plain_speakable("release of von Willebrand factor (vWF) and factor VIII"),
                         "release of von Willebrand factor and factor eight")
        self.assertEqual(T.plain_speakable("heart rate (HR) x blood pressure (BP)"), "heart rate x blood pressure")
        self.assertEqual(T.plain_speakable("group A Strep (GAS) M-protein"), "group A Strep M-protein")
        self.assertEqual(T.plain_speakable("ACE inhibitors (ACEi) or ARBs"), "ACE inhibitors or ARBs")
        self.assertEqual(T.plain_speakable("hypersensitivity reaction (HSRs)"), "hypersensitivity reaction")

    def test_the_cards_own_meaning_wins(self):
        self.assertEqual(T.plain_speakable("the homologous recombination (HR) pathway"),
                         "the homologous recombination (HR) pathway")

    def test_a_hidden_answer_is_not_given_away(self):
        self.assertEqual(self.read("{{c1::von Willebrand factor}} (vWF) carries factor VIII")[0], "blank — vWF — carries factor eight")
        self.assertEqual(self.read("{{c1::von Willebrand factor}} is made here; vWF binds GPIb")[0],
                         "blank is made here; vWF binds GP one B")
        self.assertEqual(self.read("HTN = {{c1::hypertension}}"), ("HTN equals blank", "hypertension"))
        self.assertEqual(T.plain_speakable("vWF binds"), "von Willebrand factor binds")  # nothing left over from the card before

    def test_the_users_own_shorthand_is_not_said_twice_either(self):
        self._users_own()

    def _users_own(self):
        words = {"tPA": "tissue plasminogen activator"}
        self.assertEqual(T.say_as("by tissue plasminogen activator (tPA)", words), "by tissue plasminogen activator")
        self.assertEqual(T.say_as("give tPA", words), "give tissue plasminogen activator")


class ReadLikeSomeoneQuizzingYou(unittest.TestCase):
    def read(self, note, n=1, whole=False):
        said = T.plain_speakable(T.html_to_text(T.mark_cloze(note, n)))
        return T.question_text(said), T.answer_text(said, whole)

    def test_a_question_stops_at_its_question_mark(self):
        self.assertEqual(self.read("What type of vaccine is used for Clostridium tetani?<br>{{c1::Toxoid}}"),
                         ("What type of vaccine is used for Clostridium tetani?", "Toxoid"))
        self.assertEqual(self.read("Which two? {{c1::A}} and {{c1::B}}")[0], "Which two?")
        self.assertEqual(self.read("What is it? {{c1::A}} (most common)")[0], "What is it? blank — most common")
        self.assertEqual(self.read("Is it A? {{c1::Yes}}, because of {{c2::B}}")[0], "Is it A? blank, because of B")
        self.assertEqual(self.read("{{c1::Toxoid}}")[0], "blank")
        import time
        began = time.time()  # a card with a great many blanks must not stall the reader
        many = "Which? " + ", ".join(["⟦a⟧"] * 400)
        self.assertEqual(T.question_text(many + " and more"), "Which? " + ", ".join(["blank"] * 400) + " and more")
        self.assertEqual(T.question_text(many), "Which?")
        self.assertLess(time.time() - began, 1.0)
        self.assertEqual(self.read("What type?<br>{{c1::Toxoid}}", whole=True)[1], "What type? Toxoid")

    def test_an_aside_gets_a_pause_on_each_side(self):
        self.assertEqual(self.read("Syndrome of menopause (atrophic vaginitis) = {{c1::increased}} UTIs")[0],
                         "Syndrome of menopause — atrophic vaginitis — equals blank UTIs")
        self.assertEqual(self.read("The interferon-gamma release assay (IGRA) measures {{c1::interferon-gamma}}")[0],
                         "The interferon-gamma release assay — IGRA — measures blank")
        self.assertEqual(self.read("Median nerve ({{c1::C5-T1}}) injury")[0], "Median nerve — blank — injury")
        self.assertEqual(self.read("{{c1::Amiodarone}} blocks T3 (and is toxic to the thyroid).")[0],
                         "blank blocks T3 — and is toxic to the thyroid.")
        self.assertEqual(self.read("What causes it? {{c1::Acute tubular necrosis (ATN)}}")[1], "Acute tubular necrosis — ATN")
        self.assertEqual(T.asides('the "smiling" muscle (risorius (facial nerve)) lifts'),
                         'the "smiling" muscle — risorius — facial nerve — lifts')

    def test_what_is_not_an_aside_is_left_alone(self):
        self.assertEqual(T.asides("anti-Rh(D) antibodies and V(D)J recombination"), "anti-Rh(D) antibodies and V(D)J recombination")
        self.assertEqual(T.asides("Is it (a) or (b)?"), "Is it a or b?")
        self.assertEqual(T.asides("Treatment: (1) NSAIDs. (2) Steroids (if severe)."), "Treatment: 1, NSAIDs. 2, Steroids — if severe.")
        self.assertEqual(T.asides("no brackets here"), "no brackets here")
        self.assertEqual(T.asides("How does prothrombin time (PT) change?"), "How does prothrombin time — PT — change?")
        self.assertEqual(T.question_text("anemia (X-ray below)? ⟦a⟧. or. ⟦b⟧"), "anemia?")

    def test_notes_for_the_eye_are_left_out(self):
        self.assertEqual(T.asides("What is the diagnosis (pictured below)?"), "What is the diagnosis?")
        self.assertEqual(T.asides("The lesion (see image) and the mass (yellow arrow) are benign"), "The lesion and the mass are benign")
        self.assertEqual(T.asides("lesions (below AV node) slow it"), "lesions — below AV node — slow it")


if __name__ == "__main__":
    unittest.main()
