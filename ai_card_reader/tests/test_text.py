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


if __name__ == "__main__":
    unittest.main()
