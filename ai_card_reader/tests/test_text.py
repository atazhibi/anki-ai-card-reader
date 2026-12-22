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
        self.assertEqual(say("females (~40 y.o.)"), "females (about 40 year old)")
        self.assertEqual(say("feeds (q2h)"), "feeds (every 2 hours)")
        self.assertEqual(say("The bundle of His and the His-Purkinje system. His fever"), "The bundle of Hiss and the Hiss-Purkinje system. His fever")
        self.assertEqual(say("teeth (aka notched incisors)"), "teeth (also known as notched incisors)")


if __name__ == "__main__":
    unittest.main()
