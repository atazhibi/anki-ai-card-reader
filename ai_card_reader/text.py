"""Turns a note's fields into the plain text that gets read aloud.

No Anki imports here, so this file can be tested on its own (tests/test_text.py).

A hidden cloze answer is wrapped in OPEN/CLOSE marks. The marks survive the rewriting step,
and are then swapped for the word "blank" (question side) or dropped (answer side), so the
answer can never leak into the question audio.
"""

from __future__ import annotations

import html
import difflib
import re
import threading
import unicodedata
from dataclasses import dataclass

OPEN = "⟦"  # ⟦
CLOSE = "⟧"  # ⟧

_CLOZE_START = re.compile(r"\{\{c(\d+)::")


@dataclass
class _Cloze:
    number: int
    parts: list  # str and _Cloze, in order
    hint: str = ""


def _parse(text: str, pos: int = 0, inside: bool = False) -> tuple[list, int]:
    """Parses text from pos into a list of strings and clozes (clozes can be nested).

    Inside a cloze it stops after the closing braces and returns where it stopped."""
    parts: list = []
    buf: list[str] = []
    while pos < len(text):
        m = _CLOZE_START.match(text, pos)
        if m:
            if buf:
                parts.append("".join(buf))
                buf = []
            inner, pos = _parse(text, m.end(), True)
            parts.append(_Cloze(int(m.group(1)), inner))
            continue
        if inside and text.startswith("}}", pos):
            if buf:
                parts.append("".join(buf))
            return parts, pos + 2
        buf.append(text[pos])
        pos += 1
    if buf:
        parts.append("".join(buf))
    return parts, pos


def _split_hint(cloze: _Cloze) -> None:
    """Moves a trailing "::hint" out of the cloze's text."""
    if cloze.parts and isinstance(cloze.parts[-1], str) and "::" in cloze.parts[-1]:
        head, _, hint = cloze.parts[-1].rpartition("::")
        cloze.parts[-1] = head
        cloze.hint = hint
    elif len(cloze.parts) > 1 and isinstance(cloze.parts[0], str) and "::" in cloze.parts[0]:
        # the hint separator can only sit in plain text; nothing else to do
        pass


def _render(parts: list, active: int, hidden: bool = False) -> str:
    out: list[str] = []
    for part in parts:
        if isinstance(part, str):
            out.append(part)
            continue
        _split_hint(part)
        inner = _render(part.parts, active, hidden or part.number == active)
        if inner.strip().startswith("image-occlusion:"):
            continue
        if part.number == active and not hidden:
            out.append(f"{OPEN}{inner}{CLOSE}")
        else:
            out.append(inner)
    return "".join(out)


def has_cloze(field_html: str) -> bool:
    return bool(_CLOZE_START.search(field_html))


def mark_cloze(field_html: str, cloze_number: int) -> str:
    """The field with the given cloze wrapped in OPEN/CLOSE and every other cloze shown."""
    parts, _ = _parse(field_html)
    return _render(parts, cloze_number)


_DROP_BLOCKS = re.compile(r"(?is)<(style|script|svg|object|audio|video)\b.*?</\1\s*>|<!--.*?-->")
_SOUND = re.compile(r"\[sound:[^\]]*\]|\[anki:[^\]]*\]")
_BREAK = re.compile(r"(?i)<br\s*/?>|</?(div|p|li|tr|h[1-6]|ul|ol|table|blockquote|dd|dt)\b[^>]*>")
_CELL = re.compile(r"(?i)</t[dh]\s*>")
_SUP = re.compile(r"(?is)<sup\b[^>]*>(.*?)</sup\s*>")
_SUB = re.compile(r"(?is)(?<=[A-Za-z\])])<sub\b[^>]*>(.*?)</sub\s*>")
_SUB_WORD = re.compile(r"[A-Za-z]{3,}(?:[ -][A-Za-z]+)*")
_TAG = re.compile(r"(?s)<[^>]*>")
_ENDS_SENTENCE = re.compile(rf"[.!?:;,]{re.escape(CLOSE)}?$")


# What sits under a card's pictures and is not part of what the card teaches: who took the
# photo, its licence, web addresses, journal references. Cut from the mark to the end of the line.
_CREDIT = re.compile(
    r"(?i)(?:\b(?:photos?|images?|figures?|pictures?|illustrations?|videos?|audio|diagrams?|animations?)(?:\(s\))?"
    r"\s+(?:\([^)]*\)\s*)?(?:credit\w*|courtesy\s*:|sources?\s*:)"
    r"|\bimages?(?:\(s\))? (?:provided|licensed) by\b|;?\s*\bthe supplementary image\b|,?\s*\blicensed under\b"
    r"|\(?\bCC[ -]BY\b|,?\s*\bvia Wikimedia Commons\b|\(?©|\(?\bused with permission\b|\bpurchase full access\b"
    r"|\ball rights reserved\b|\bexplicit consent sought\b).*$"
)
_REFERENCE = re.compile(r"(?i)\bdoi:\s*10\.|\bPMC?ID:\s*\w+")
_URL = re.compile(r"(?i)[\[(]?\b(?:https?://|www\.)[^\s\])]+[\])]?|\b[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|edu|gov|nl|uk|ca|io)\b(?:/\S*)?")


def _drop_credit(line: str) -> str:
    if _REFERENCE.search(line):
        return ""
    return _URL.sub(" ", _CREDIT.sub("", line))


def html_to_text(field_html: str) -> str:
    """Plain text of a field: no tags, pictures, sound or picture credits, one sentence per
    line of the card."""
    text = _DROP_BLOCKS.sub(" ", field_html)
    text = _SOUND.sub(" ", text)
    text = _SUP.sub(lambda m: "^" + m.group(1) if m.group(1).strip() else "", text)
    # a word written as a subscript is a word of its own: R<sub>total</sub>, P<sub>pulm artery</sub>
    text = _SUB.sub(lambda m: (" " if _SUB_WORD.fullmatch(_TAG.sub("", m.group(1)).strip()) else "") + m.group(1), text)
    text = _BREAK.sub("\n", text)
    text = _CELL.sub(", ", text)
    text = _TAG.sub("", text)
    text = html.unescape(text).replace("\xa0", " ")
    lines = [re.sub(r"\s+", " ", _drop_credit(line)).strip(" ,") for line in text.split("\n")]
    out = ""
    for line in lines:
        if not line:
            continue
        if out and not _ENDS_SENTENCE.search(out):
            out += "."
        out += (" " if out else "") + line
    return out


def shorten(text: str, limit: int) -> str:
    """Cuts text to at most limit characters, at the end of a sentence where possible."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if cut.count(OPEN) > cut.count(CLOSE):  # never cut inside a hidden answer
        cut = cut[: cut.rindex(OPEN)]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[: end + 1] if end > limit // 2 else cut.rstrip()


MARKED = re.compile(rf"{re.escape(OPEN)}(.*?){re.escape(CLOSE)}", re.S)


def marks_match(original: str, rewritten: str) -> bool:
    """Whether the rewritten text still has the same, well-formed hidden-answer marks."""
    n = original.count(OPEN)
    return (
        rewritten.count(OPEN) == n
        and rewritten.count(CLOSE) == n
        and len(MARKED.findall(rewritten)) == n
    )


def _tidy(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s+([.,;:!?])", r"\1", text)


def question_text(marked: str, blank_word: str = "blank") -> str:
    """What to say on the question side: hidden answers become the blank word."""
    text = MARKED.sub(f" {blank_word} ", marked)
    # two hidden answers side by side are one blank to the listener
    text = re.sub(rf"\b{re.escape(blank_word)}(\s+{re.escape(blank_word)}\b)+", blank_word, text)
    text = _tidy(text)
    # "What type of vaccine is used for tetanus? blank": someone quizzing you stops at the question
    at = text.rfind("?")
    if at > 0 and re.search(r"\w", text[:at]):
        rest = text[at + 1:].lstrip("\"')]")
        cut = len(text) - len(rest)
        # only blanks, "and"/"or" and punctuation after the question? (no pattern that can backtrack)
        words = re.findall(r"\w+", rest)
        if blank_word in words and all(w in (blank_word, "and", "or") for w in words) \
                and not re.search(r"[^\w\s,.;]", rest):
            text = text[:cut].rstrip()
    return asides(text)


# Brackets
########################################################################
# How a person reading a card aloud treats brackets: an aside gets a pause on each side, and a
# note meant for the eye is left out. Measured on 40 card sentences, the voice pauses for
# brackets only some of the time (none at all in a quarter of them); a dash is the mark it
# pauses for most reliably.

_FOR_THE_EYE = re.compile(
    r"(?i)\s*\((?:(?:as )?(?:pictured|shown|seen|picture|image|imaging|figure|photo)(?: below| above| here)?"
    r"|see (?:[\w-]+ ){0,3}(?:image|figure|picture|photo|below|above)|(?:[\w-]+ ){0,3}below(?:; [\w ]*arrows?)?"
    r"|(?:[\w-]+ )?arrows?)\)"
)
_ASIDE = re.compile(r"(?<![^\s\"'—(])\(([^()]*)\)(?=[\s.,;:?!\"')]|$)")
_PAUSE = "—"


def asides(text: str) -> str:
    """Brackets as they are said: "syndrome of menopause (atrophic vaginitis) increases" becomes
    "syndrome of menopause — atrophic vaginitis — increases"."""
    if "(" not in text:
        return text
    text = _FOR_THE_EYE.sub("", text)

    def spoken(m: re.Match) -> str:
        inner = m.group(1).strip(" ,;")
        if not inner:
            return ""
        before = m.string[:m.start()].rstrip()
        after = m.string[m.end():].lstrip()
        opens = "" if not before or before[-1] in ".?!:;—" else _PAUSE + " "
        if re.fullmatch(r"\d{1,2}|[A-Za-z]", inner):  # "(1) NSAIDs. (2) Steroids", "is it (a) or (b)?": said as they are
            return inner if opens or not after or not after[0].isalnum() else inner + ","
        closes = "" if not after or after[0] in ".,;:?!" else " " + _PAUSE
        return opens + inner + closes

    for _ in range(2):  # a bracket inside a bracket
        text = _ASIDE.sub(spoken, text)
    return _tidy(re.sub(rf"{_PAUSE}\s*{_PAUSE}", _PAUSE, text))


_LETTER = r"[^\W_]"  # a letter or digit


def whole_words(marked: str) -> str:
    """Widens each hidden answer to the whole word when only part of a word is hidden:
    "⟦microalbumin⟧uria" becomes "⟦microalbuminuria⟧", so the answer side says the real word.
    For the answer side only; the question still says "blank" for just the hidden part."""
    marked = re.sub(rf"({_LETTER}+){re.escape(OPEN)}(?={_LETTER})", rf"{OPEN}\1", marked)
    return re.sub(rf"(?<={_LETTER}){re.escape(CLOSE)}({_LETTER}+)", rf"\1{CLOSE}", marked)


def hidden_answers(marked: str) -> list[str]:
    return [a for a in (_tidy(a) for a in MARKED.findall(marked)) if a]


def answer_text(marked: str, whole_sentence: bool) -> str:
    """What to say on the answer side: just the hidden answers, or the full sentence."""
    if whole_sentence or OPEN not in marked:
        return asides(_tidy(marked.replace(OPEN, " ").replace(CLOSE, " ")))
    seen: list[str] = []
    for a in hidden_answers(marked):
        if a not in seen:
            seen.append(a)
    return asides(". ".join(seen))


# Wording
########################################################################
# Rules that say symbols, units and shorthand in words, for the voice. They are
# written for how the AnKing Step deck phrases things, and never touch the ⟦ ⟧ marks.

_M = rf"[{OPEN}{CLOSE}]"  # a hidden-answer mark, which may sit between two words of a rule

_CHARS = {
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁺": "+", "⁻": "-", "−": "-", "º": "°",
    "′": " prime", "½": " one half", "“": '"', "”": '"', "‘": "'", "’": "'", "​": "", "‌": "", "‍": "",
    "⊕": " positive ", "⊝": " negative ", "J♥NES": "JONES", "♥": " heart ",
}
_WORDS = {
    "→": " leads to ", "⇒": " leads to ", "←": " comes from ", "↔": " both ways with ",
    "↑": " increased ", "↓": " decreased ",
    "≥": " greater than or equal to ", "≤": " less than or equal to ", "≠": " not equal to ", "≈": " about ",
    "±": " plus or minus ", "×": " times ", "°C": " degrees Celsius", "°F": " degrees Fahrenheit", "°": " degrees",
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "Δ": "delta ", "ε": "epsilon", "ζ": "zeta",
    "η": "eta", "θ": "theta", "κ": "kappa", "λ": "lambda", "μ": "mu", "µ": "mu", "π": "pi", "ρ": "rho",
    "σ": "sigma", "τ": "tau", "φ": "phi", "χ": "chi", "𝜒": "chi", "ψ": "psi", "Ψ": "psi", "ω": "omega",
    "Α": "alpha", "∞": "infinity", "•": ". ", "–": "-", "—": ", ", "#": " number ", "&": " and ",
}
_SYMBOL = re.compile("|".join(re.escape(k) for k in sorted(_WORDS, key=len, reverse=True)))
_GREEK = frozenset("αβγδεζηθκλμµπρστφχ𝜒ψΨωΑ")


def _symbol(m: re.Match) -> str:
    """A symbol in words. A Greek letter written against other letters is still its own word:
    "TGFβ" is TGF beta, "πc" pi c, "IκB" I kappa B."""
    word = _WORDS[m.group(0)]
    if m.group(0) not in _GREEK:
        return word
    before = m.string[m.start() - 1 : m.start()]
    after = m.string[m.end() : m.end() + 1]
    return (" " if before.isalnum() else "") + word + (" " if after.isalnum() else "")


_IONS = [
    (r"HCO3", r"-", "bicarbonate"), (r"PO4", r"3-", "phosphate"), (r"NH4", r"\+", "ammonium"),
    (r"Na", r"\+", "sodium"), (r"K", r"\+", "potassium"), (r"Cl", r"-", "chloride"), (r"Ca", r"2\+", "calcium"),
    (r"Mg", r"2\+", "magnesium"), (r"Fe", r"2\+", "ferrous iron"), (r"Fe", r"3\+", "ferric iron"),
    (r"Zn", r"2\+", "zinc"), (r"Cu", r"2\+", "copper"), (r"Li", r"\+", "lithium"), (r"H", r"\+", "hydrogen"),
]
_ION_RULES = [
    (re.compile(rf"(?<![A-Za-z]){symbol}\^?{charge}(?![A-Za-z0-9+])"), name) for symbol, charge, name in _IONS
]

_ION_NAMES = "|".join(sorted({name for _, _, name in _IONS}))
_ION_PAIR = re.compile(rf"\b({_ION_NAMES})/({_ION_NAMES})\b")

_ONES = {"I": "one", "II": "two", "III": "three", "IV": "four", "V": "five", "VI": "six", "VII": "seven",
         "VIII": "eight", "IX": "nine", "X": "ten", "XI": "eleven", "XII": "twelve", "XIII": "thirteen"}
# A Roman numeral after one of these is a number; elsewhere "I", "V", "X" and "IV" are letters
# (troponin I, penicillin V, fragile X, IV fluids)
_NUMBERED = (
    "CNs?|nerves?|types?|class(?:es)?|MHC|angiotensin|neurofibromatosis|(?:anti-)?factors?|synthetase|leads?|"
    "antithrombin|topoisomerase|phases?|polymerase|zones?|meiosis|complex(?:es)?|grades?|stages?|Chiari|"
    "bipolar|CIN|uroporphyrinogen|coproporphyrinogen|dehydropeptidase|collagen|MEN|hypersensitivity|"
    "deiodinase|Tanner|schedule|category|groups?|levels?|apolipoprotein|hexokinase|carnitine acyltransferase|"
    "Le Fort|Salter-Harris|Gustilo|Mobitz|LeFort|tyrosinemia|glycogen storage disease|mucopolysaccharidosis|"
    "hyperlipidemia|familial dyslipidemia|osteogenesis imperfecta|RTA|renal tubular acidosis|pneumocytes?|"
    "pneumocyte|interferon|somatomedin|cranial nerves?|protease|kinase|isomerase|part|section|step|generation"
)
# Activated clotting factors and drug classes: Xa, VIIa, GPIIb/IIIa, class Ia
_ROMAN_LETTER = re.compile(r"\b(G[Pp])?(XIII|XII|XI|IX|X|VIII|VII|VI|IV|V|III|II|I)([abc])\b")
_ROMAN_CLASS = re.compile(r"\b([Cc]lass(?:es)? )(III|II|I)([ABC])\b")
_ROMAN_ALWAYS = re.compile(r"\b(II|III|VII|VIII|IX|XI|XII|XIII)\b(?!')(?!-(?![a-z]))")
_RN = "I{1,3}|IV|VI{0,3}|IX|XI{0,2}|X"
_ROMAN_RANGE = re.compile(rf"\b({_RN})\s?[-–]\s?({_RN})\b(?![-'])")
_ROMAN_GLUED = re.compile(r"\b(NF|AT|COP)(III|II|I)\b")
_ROMAN_OUT_OF = re.compile(r"\b(out of\s)(IV|VI|V|X|I)\b")
_ROMAN_DRUG_CLASS = re.compile(r"\bI([ABC])(?=\s*(?:=|antiarrhythmics?\b))")
_NUMBER_WORD = "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
_ROMAN_BEFORE = re.compile(rf"\b(VI|V|X|I)(?=(?:,| and| or|, and|, or)\s(?:{_NUMBER_WORD})\b)")
_ROMAN_AFTER_V1 = re.compile(rf"\b(V[123]{CLOSE}?,\s)(VI)\b")
_SEVERAL_NERVES = re.compile(r"\bCN(?=\s(?:[IVX]+|\d+)(?:,|\s?[-–]\s?[IVX\d]|\s(?:and|or|through|to)\b))")
_ROMAN_AFTER = re.compile(rf"\b((?i:{_NUMBERED})\s*{_M}?\s*)(IV|VI|I|V|X)\b(?!-ray)")
_ROMAN_LIST = re.compile(
    rf"\b((?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve){CLOSE}?(?:,| and| or|, and|, or| to| -)\s*{_M}?\s*)(IV|VI|I|V|X)\b"
)

_AMOUNT = {"mg": "milligrams", "g": "grams", "kg": "kilograms", "mcg": "micrograms", "μg": "micrograms",
           "µg": "micrograms", "ng": "nanograms", "pg": "picograms", "mEq": "milliequivalents",
           "mmol": "millimoles", "μmol": "micromoles", "nmol": "nanomoles", "pmol": "picomoles", "mol": "moles", "mL": "milliliters", "L": "liters",
           "U": "units", "IU": "international units", "mIU": "milli international units",
           "mOsm": "milliosmoles", "cells": "cells", "mm": "millimeters"}
_PER = {"kg": "kilogram", "dL": "deciliter", "mL": "milliliter", "L": "liter", "min": "minute", "hr": "hour",
        "h": "hour", "day": "day", "d": "day", "wk": "week", "m^2": "square meter", "m2": "square meter",
        "mm^3": "cubic millimeter", "mm3": "cubic millimeter", "μL": "microliter", "µL": "microliter",
        "uL": "microliter", "hpf": "high power field", "HPF": "high power field", "m": "meter",
        "sec": "second", "s": "second", "H2O": "of water"}
_AFTER_NUMBER = {"mg": "milligrams", "mcg": "micrograms", "μg": "micrograms", "µg": "micrograms",
                 "kg": "kilograms", "mL": "milliliters", "dL": "deciliters", "mm": "millimeters",
                 "cm": "centimeters", "nm": "nanometers", "μm": "micrometers", "µm": "micrometers",
                 "mmol": "millimoles", "nmol": "nanomoles", "pmol": "picomoles", "mEq": "milliequivalents", "mOsm": "milliosmoles", "bpm": "beats per minute",
                 "IU": "international units", "Hz": "hertz", "kcal": "kilocalories", "hr": "hours", "hrs": "hours",
                 "min": "minutes", "sec": "seconds", "wk": "weeks", "wks": "weeks", "yo": "year old",
                 "yr": "years", "yrs": "years", "lbs": "pounds", "lb": "pounds", "oz": "ounces",
                 "mmHg": "millimeters of mercury", "g": "grams", "ng": "nanograms", "μL": "microliters",
                 "ms": "milliseconds", "msec": "milliseconds", "mV": "millivolts"}
_ALONE = {"kg": "kilograms", "kgs": "kilograms", "cm": "centimeters", "cms": "centimeters", "mL": "milliliters",
          "mV": "millivolts", "μg": "micrograms", "µg": "micrograms", "μL": "microliters", "µL": "microliters",
          "μm": "micrometers", "µm": "micrometers", "μM": "micromolar", "µM": "micromolar", "μmol": "micromoles",
          "µmol": "micromoles", "μU": "micro units", "µU": "micro units", "muU": "micro units"}
_AREA = {"cm": "centimeters", "mm": "millimeters", "m": "meters", "μm": "micrometers", "µm": "micrometers"}

# Shorthand that is always read out in full, and memory aids spelled oddly on purpose
_SAY = {
    "CXR": "chest X-ray", "CXRs": "chest X-rays", "XR": "X-ray", "TVUS": "transvaginal ultrasound",
    "LLQ": "left lower quadrant", "RLQ": "right lower quadrant", "RUQ": "right upper quadrant",
    "LUQ": "left upper quadrant", "HTN": "hypertension", "PCN": "penicillin", "IFN": "interferon",
    "IFNs": "interferons", "ACh": "acetylcholine", "AChE": "acetylcholinesterase", "AChR": "acetylcholine receptor",
    "AChRs": "acetylcholine receptors", "Cr": "creatinine", "LCX": "left circumflex", "LMW": "low molecular weight",
    "LMWH": "low molecular weight heparin", "AAA": "triple A", "ddx": "differential diagnosis",
    "DDx": "differential diagnosis", "Ddx": "differential diagnosis", "vCJD": "variant CJD",
    "mtDNA": "mitochondrial DNA", "miRNA": "micro RNA", "miRNAs": "micro RNAs", "hrHPV": "high risk HPV",
    "pRBC": "packed red blood cell", "pRBCs": "packed red blood cells", "ACEI": "ACE inhibitor",
    "ACEIs": "ACE inhibitors", "ACEi": "ACE inhibitor", "ACEis": "ACE inhibitors", "MAPKK": "MAP kinase kinase",
    "MAPK": "MAP kinase", "NE": "norepinephrine", "EPI": "epinephrine", "UNa": "urine sodium",
    "PNa": "plasma sodium", "UOsm": "urine osmolality", "ATTRmt": "ATTR mutant", "ATTRwt": "ATTR wild type",
    "TgAbs": "TG antibodies", "TPOAbs": "TPO antibodies", "TRAbs": "TR antibodies", "TRAb": "TR antibody",
    "HBs": "HB S", "ddl": "DDI", "ddI": "DDI",
    # shorthand that is said in full when read aloud
    "vWF": "von Willebrand factor", "VWF": "von Willebrand factor", "vWD": "von Willebrand disease",
    "VWD": "von Willebrand disease", "BP": "blood pressure", "HR": "heart rate", "HF": "heart failure",
    "HSR": "hypersensitivity reaction", "HSRs": "hypersensitivity reactions", "MSK": "musculoskeletal",
    "T1DM": "type 1 diabetes mellitus", "T2DM": "type 2 diabetes mellitus", "Hct": "hematocrit",
    "SOB": "shortness of breath", "AMS": "altered mental status", "GAS": "group A strep", "5-HT": "serotonin",
    "HAMAARTOMAS": "hamartomas", "DUMBBELSS": "dumbbells", "TRAPSS": "traps", "DRAAINS": "drains",
    "HHELPSSS": "helps", "SSSTOP": "stop", "HHAVOCS": "havocs", "CHuGG": "chug", "HARDASS": "hard ass",
}
# Two drugs given as one: "piperacillin/tazobactam" is not piperacillin or tazobactam
_COMBINED_DRUGS = (
    "(?:piperacillin|ceftolozane)\\s?/\\s?tazobactam|ampicillin\\s?/\\s?sulbactam|(?:amoxicillin|ticarcillin)\\s?/\\s?clavulan"
    "|imipenem\\s?/\\s?cilastatin|ceftazidime\\s?/\\s?avibactam|trimethoprim\\s?/\\s?sulfamethoxazole"
    "|buprenorphine\\s?/\\s?naloxone|levodopa\\s?/\\s?carbidopa|carbidopa\\s?/\\s?levodopa|sacubitril\\s?/\\s?valsartan"
    "|lopinavir\\s?/\\s?ritonavir|emtricitabine\\s?/\\s?tenofovir|ezetimibe\\s?/\\s?simvastatin"
    "|quinupristin\\s?/\\s?dalfopristin|atovaquone\\s?/\\s?proguanil|artemether\\s?/\\s?lumefantrine"
    "|sulfadoxine\\s?/\\s?pyrimethamine|lumacaftor\\s?/\\s?ivacaftor|olanzapine\\s?/\\s?fluoxetine"
)
_alt = lambda d: "|".join(re.escape(k) for k in sorted(d, key=len, reverse=True))  # noqa: E731
_now = threading.local()  # .answers: the hidden answers of the card being worded, in lower case


def _within(words: str, text: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(words)}(?![a-z])", text) is not None


def _say(m: re.Match) -> str:
    """The full words for a piece of shorthand, unless the card uses it for something else or
    saying it in full would give a hidden answer away."""
    short, full = m.group(1), _SAY[m.group(1)]
    low = full.lower()
    respelt = " " not in full and len(short) > 5  # a mnemonic such as "HAMAARTOMAS", not shorthand
    if not respelt and any(_within(a, low) or _within(low, a) for a in getattr(_now, "answers", ())):
        return short  # "HTN is short for [...]": the question must not say "hypertension"
    before, after = m.string[:m.start()], m.string[m.end():]
    if before.endswith("(") and after.startswith(")"):
        # "homologous recombination (HR)" is not heart rate: the card says what it stands for
        letters = [c for c in short.lower() if c.isalpha()]
        words = re.findall(r"[A-Za-z]+", before)[-len(letters):]
        if len(full.split()) == len(letters) and [w[0].lower() for w in words] == letters \
                and " ".join(words).lower().rstrip("s") != low.rstrip("s"):
            return short
    return full


_THIRDS = {"2": "half", "3": "third", "4": "quarter", "5": "fifth", "6": "sixth", "8": "eighth", "10": "tenth"}
_SENTENCE_START = re.compile(r"[.?!;]\s")


def _in_formula(m: re.Match) -> bool:
    """Whether the match sits in a formula: after an "=" in the same sentence."""
    before = m.string[: m.start()]
    ends = [e.end() for e in _SENTENCE_START.finditer(before)]
    return "=" in before[ends[-1] if ends else 0 :]


def _sum(m: re.Match) -> bool:
    """Whether the " / " or " - " matched is arithmetic: it sits after an "=", and has brackets,
    a multiplication, two symbols ("SV / EDV") or the same word ("O2 content - venous O2 content")
    around it. Otherwise it is the card writer's "or" or a dash."""
    if not _in_formula(m):
        return False
    text = m.string
    left, right = text[: m.start()].split(), text[m.end():].split()
    a, b = (left[-1] if left else ""), (right[0] if right else "")
    if a[-1:].isdigit() and b[:1].isdigit() and "-" in m.group(0):
        return False  # "3 - 5 years"
    if a.endswith(")") or b.startswith("("):
        return True
    if "/" in m.group(0) and (" / " in text[m.end(): m.end() + 60] or " / " in text[max(0, m.start() - 60): m.start()]):
        return False  # "HTN / MI / stroke" is a list
    symbol = re.compile(r"[A-Z][A-Za-z0-9]{0,5}$|\d+$")
    if symbol.match(a.strip(CLOSE)) and symbol.match(b.strip(OPEN).rstrip(".,;?)")):
        # "= MCL / LCL tear" names two things
        follows = right[1] if len(right) > 1 else ""
        return not ("/" in m.group(0) and re.fullmatch(r"(?!times|minus|plus|over|where)[a-z]{3,}", follows))
    shared = {w.strip(".,;?()").lower() for w in left[-3:]} & {w.strip(".,;?()").lower() for w in right[:3]}
    return bool(shared - {"", "of", "the", "a", "and", "or", "in"})


def _slash(m: re.Match) -> str:
    return m.group(0).replace("/", "over" if _sum(m) else "or")


def _dash(m: re.Match) -> str:
    return " minus " if _sum(m) else m.group(0)


def _years_old(m: re.Match) -> str:
    """ "a 5 y.o. boy" is a five year old boy; "under 8 y.o." is under eight years old."""
    before, after = m.string[: m.start()], m.string[m.end():]
    one = re.search(r"\b(?:an?|the|this|that|in)\s+\d+[\s-]?$", before, re.I) or re.match(
        r"\s+(?:boy|girl|man|woman|male|female|child|patient|infant|toddler|adolescent|adult|[MF]\b)", after)
    return "year old" if one else "years old"


def _anatomy(word: str):
    """ "ulnar n." is the ulnar nerve; the full stop stays when it also ends the sentence."""
    return lambda m: f" {word}" + ("." if re.match(r"\s+[A-Z]|\s*$", m.string[m.end():]) else "")

_SMALL = "zero one two three four five six seven eight nine".split()


def _fraction(m: re.Match) -> str:
    top, bottom = m.group(1), m.group(2)
    if bottom not in _THIRDS or int(top) >= int(bottom):
        return f"{top} over {bottom}"
    part = _THIRDS[bottom]
    return f"{_SMALL[int(top)]} {part}" + ("" if top == "1" else "s" if part != "half" else "")


_RULES: list[tuple[re.Pattern, object]] = [
    # formulas written in LaTeX
    (re.compile(r"\\(?:text|mathrm|mathbf|left|right|displaystyle|space|quad|qquad)(?![a-z])"), " "),
    (re.compile(r"\\sqrt\b"), " square root of "),
    (re.compile(r"\\[dt]frac\b"), r"\\frac"),
    (re.compile(r"[_^]\{([^{}]*)\}"), r" \1"),
    (re.compile(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}"), r"\1 over \2"),
    (re.compile(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}"), r"\1 over \2"),
    (re.compile(r"\\frac\b"), " "),
    (re.compile(r"\\\(|\\\)|\\[,;! ]"), " "),
    (re.compile(r"\\(?:Delta|delta)\b"), "delta "),
    (re.compile(r"\\(?:times|cdot)\b"), " times "),
    (re.compile(r"\\([A-Za-z]+)"), r"\1 "),
    (re.compile(r"[{}]"), " "),
    # card-writing habits: "a(n)", "arch(es)", "3' end", "Na+ / H2O", "improve / normalize"
    # "a(n) inhibitor" is "an inhibitor"; before a hidden answer it stays "a" ("a blank")
    (re.compile(
        r"\b([Aa])\(n\)(?=\s+[\"']?(?:[aeiAEIαεηω]|[oO](?!ne\b|nce\b)|[uU](?:n(?!i)|[lpmdg]|r[gtnc]|tt)|hour|honest|heir"
        r"|8|11\b|18\b|(?!(?:REM|MEK|STEMI|RAS|SARS|SIRS|MALT|MEN|HELLP|HIDA|FAST|FISH|LASIK|SERM|LEEP|NICU|RAST|SCID|SIDS|MERS|ROS|HIV-?\d)\b)"
        r"[AEFHILMNORSX](?=[A-Z0-9]|-[A-Za-z0-9]|\s[a-z])))"
    ), r"\1n"),
    (re.compile(r"\b([Aa])\(n\)"), r"\1"),
    (re.compile(r"(?<![A-Za-z0-9])([35])'\s*(?:→|->|-|to)\s*([35])'"), r"\1 prime to \2 prime"),
    (re.compile(r"~\s*(?=\d)"), "about "),
    (re.compile(r"\by\.o\.?"), _years_old),
    (re.compile(r"(?<=\d)[ -]?yr\.?(?=[ -](?:risk|survival|mortality|history|follow|period|interval)\b)"), " year"),
    (re.compile(r"\bq(\d+)h\b"), r"every \1 hours"),
    (re.compile(r"\bq(\d+)(?:y|yrs?)\b"), r"every \1 years"),
    (re.compile(r"\bq(\d+)(?:wks?|w)\b"), r"every \1 weeks"),
    (re.compile(r"\bq(\d+)mo\b"), r"every \1 months"),
    (re.compile(r"\bq(\d+)d\b"), r"every \1 days"),
    (re.compile(r"\bchrom\.\s?(?=\d)"), "chromosome "),
    (re.compile(r"\bis\s?/\s?are(?=\s+(?:one|1|a|an)\b)"), "is"),
    (re.compile(r"\s*:-?\)"), ""),
    (re.compile(r":\s*=\s*(?=\d)"), ": "),
    (re.compile(r"(?<=\s)>>(?=\s)"), "much greater than"),
    (re.compile(r"\bNO(?=!)"), "No"),  # an emphatic no, not nitric oxide
    (re.compile(r"≥\s?(\d+) of\b"), r"at least \1 of"),
    (re.compile(r"(?i)\b(conver(?:sion|ts?|ted|ting) (?:of )?[^.;→]{1,80}?)\s*→\s*"), r"\1 to "),
    # "which strain(s) ... is/are", "one week(s)", "bud(s) contribute(s)"
    (re.compile(r"(?i)\b((?:one|1|a|an|each|every|single)\s+(?:[a-z-]+\s+)?[a-z]+)\(e?s\)"), r"\1"),
    (re.compile(r"([a-z])\((e?s)\)((?:\s+[\w-]+){0,6}?\s+)is\s?/\s?are\b"), r"\1\2\3are"),
    (re.compile(
        r"([a-z])\((e?s)\)((?:\s+[\w-]+){0,3}?\s+)(?<!\bof\s)(?<!\bthe\s)(?<!\ba\s)(?<!\band\s)(?<!\bor\s)"
        r"(?<!\bin\s)(?<!\bwith\s)(?<!\bby\s)(?<!\bfor\s)(?<!\bto\s)([a-z]+)\(s\)"), r"\1\2\3\4"),
    (re.compile(r"\band\s?/\s?or\b"), "and or"),
    (re.compile(r"\b([Nn])ausea\s?/\s?vomiting\b"), r"\1ausea and vomiting"),
    (re.compile(rf"(?i)\b(?:{_COMBINED_DRUGS})"), lambda m: re.sub(r"\s?/\s?", "-", m.group(0))),
    (re.compile(r"\b(?!V/Q)([A-Za-z][\w-]*)\s?[/:]\s?([A-Za-z][\w-]*)(?= ratio\b)"), r"\1 to \2"),
    (re.compile(r"(?<=[A-Z0-9+]):(?=(?!H\d)[A-Z][A-Za-z0-9]*\b(?!:))"), " to "),
    (re.compile(r"(?<![*\d:.])(\d{1,3}):(\d{1,2})(?![\d:]|\s?[ap]\.?m)"), r"\1 to \2"),
    (re.compile(r"(?<=[a-z0-9])\s?/\s?(minute|hour|day|week|month|year|second|dose)\b"), r" per \1"),
    (re.compile(r"\bq(annually|daily|weekly|monthly)\b"), r"\1"),
    # the bundle of His is named after Wilhelm His: "hiss"
    (re.compile(r"\b(bundle of |bundle of the )His\b"), r"\1Hiss"),
    (re.compile(r"\bHis(?=[- ]Purkinje| bundle)"), "Hiss"),
    (re.compile(r"\b(?:aka|a\.k\.a\.?)(?=\s)"), "also known as"),
    (re.compile(r"(?<=[a-z])\((e?s)\)"), r"\1"),
    (re.compile(r"(?<![A-Za-z0-9])([35])'(?=[\s\-),.;:]|$)"), r"\1 prime"),
    (re.compile(r"\bcm ?H2O\b"), "centimeters of water"),
    (re.compile(r"\bmm ?H2O\b"), "millimeters of water"),
    (re.compile(r"\bH2O\b"), "water"),
    (re.compile(rf"(?<=[A-Za-z)]){_M}?\s/\s{_M}?(?=[A-Za-z(])"), _slash),
    (re.compile(r"(?<=[A-Za-z0-9)])\s-\s(?=[A-Za-z0-9(])"), _dash),
    (re.compile(r"\b1\s?-\s?(?=(?:specificity|sensitivity|β|α|beta\b|alpha\b|relative risk|RR\b|prevalence|[pq]\b))"), "1 minus "),
    # names of people and bacteria
    (re.compile(r"\b([A-Z])\. (?=[a-z]{4,})"), r"\1 "),
    (re.compile(r"\bspp?\.(?=\s|$|[,;)?])|\bspp\b"), "species"),
    # anatomy and writing shorthand
    (re.compile(r"(?<=[a-z]{4}) nn\.(?=\s|$|[,;)])"), _anatomy("nerves")),
    (re.compile(r"(?<=[a-z]{4}) n\.(?=\s|$|[,;)])"), _anatomy("nerve")),
    (re.compile(r"(?<=[a-z]{4}) aa\.(?=\s|$|[,;)])"), _anatomy("arteries")),
    (re.compile(r"(?<=[a-z]{4}) a\.(?=\s|$|[,;)])"), _anatomy("artery")),
    (re.compile(r"(?<=[a-z]{4}) vv\.(?=\s|$|[,;)])"), _anatomy("veins")),
    (re.compile(r"(?<=[a-z]{4}) v\.(?=\s|$|[,;)])"), _anatomy("vein")),
    (re.compile(r"(?<=[a-z]{4}) mm\.(?=\s|$|[,;)])"), _anatomy("muscles")),
    (re.compile(r"\be\.g\.,?|\beg[.,:]"), "for example,"),
    (re.compile(r"\bi\.e\.,?|\bie[.,:]|\bi\.e(?=\s)"), "that is,"),
    (re.compile(r"\b[Oo]sm\b"), "osmolality"),
    (re.compile(r"\betc\.(?=\s*[A-Z]|\s*$)"), "et cetera."),
    (re.compile(r"\betc\.?"), "et cetera"),
    (re.compile(r"\besp\."), "especially"),
    (re.compile(r"\bvs\.?(?=\s)"), "versus"),
    (re.compile(r"\bCN(s?)\b(?!\s*-)"), r"cranial nerve\1"),
    (re.compile(r"\b(P|CYP|p)-450\b"), r"\g<1>450"),
    (re.compile(r"\b1,25-?\(OH\)2\b-?"), "1 25 dihydroxy "),
    (re.compile(r"\b25-?\(?OH\)?(?=[\s-]*(?:vitamin|D\d?\b|chole))-?"), "25 hydroxy "),
    (re.compile(r"\b([2-9])0s\b"), lambda m: _DECADES[m.group(1)]),
    (re.compile(r"\b([12])/3(?:rds?)?(?=\s+of\b)|\b([12])/3rds?\b"), lambda m: "one third" if (m.group(1) or m.group(2)) == "1" else "two thirds"),
    (re.compile(r"\b(\d+(?:\.\d+)?)x\b(?=\s+[a-z])"), r"\1 times"),
    (re.compile(r"\bm[Oo]sm(?:ol)?(?:es)?\b"), "milliosmoles"),
    (re.compile(r"\bAb\b(?!-)"), "antibody"),
    (re.compile(r"\bAg\b(?!-)"), "antigen"),
    (re.compile(r"\bPo2\b"), "PO2"),
    (re.compile(r"\bs/p\b"), "status post"),
    (re.compile(r"\by/o\b"), "year old"),
    (re.compile(r"\b[Nn]/[Vv]\b"), "nausea and vomiting"),
    (re.compile(r"\bBx\b"), "biopsy"),
    (re.compile(r"\bAbs\b"), "antibodies"),
    (re.compile(r"\bLN(s?)\b"), r"lymph node\1"),
    (re.compile(r"\bw/o\b"), "without"),
    (re.compile(r"\bw/(?=\s|\w)"), "with "),
    (re.compile(r"\bU/S\b"), "ultrasound"),
    (re.compile(r"\b([UPS]) [Oo]sm\b"), lambda m: {"U": "urine", "P": "plasma", "S": "serum"}[m.group(1)] + " osmolality"),
    (re.compile(r"\bEW(?= nucle)"), "Edinger-Westphal"),
    (re.compile(r"\bpulm\.?(?= (?:arter|vein|vasc|capill))"), "pulmonary"),
    (re.compile(r"\banti-Sm\b"), "anti-Smith"),
    (re.compile(r"\bSQ(?= (?!and\b|or\b|is\b|it\b|but\b|for\b|in\b|to\b|every\b|daily\b|once\b|twice\b)[a-z])"), "subcutaneous"),
    (re.compile(r"\bSQ\b"), "subcutaneously"),
    (re.compile(r"\bPOD(?=\s?#?\d)"), "postoperative day"),
    (re.compile(r"\bAQP-?(?=\d)"), "aquaporin "),
    (re.compile(r"\brT3\b"), "reverse T3"),
    (re.compile(r"\^?\b99mTc\b"), "technetium 99m"),
    (re.compile(r"(?<![A-Za-z\d])\^?(123|125|131)I\b"), r"iodine \1"),
    (re.compile(r"\bkB(?= (?:elements?|sites?|binding))"), "kappa B"),
    (re.compile(r"(?<=[a-z])-DH\b"), " dehydrogenase"),
    (re.compile(r"\bHE-MAN\b"), "he-man"),
    (re.compile(rf"(?<![A-Za-z0-9])({_alt(_SAY)})(?![A-Za-z0-9])"), _say),
    (re.compile(r"\b([Tt]ype (?:1|2|one|two) )DM\b"), r"\1diabetes mellitus"),
    (re.compile(r"\bHbA1c\b"), "hemoglobin A1c"),
    (re.compile(r"\bHb(?=[A-Z]{1,2}\d?\b)"), "hemoglobin "),
    (re.compile(r"\bHBsAg\b"), "hepatitis B surface antigen"),
    (re.compile(r"\bHBeAg\b"), "hepatitis B e antigen"),
    (re.compile(r"\bHep([ABCDE])\b"), r"hepatitis \1"),
    (re.compile(r"\bc(AMP|GMP)\b"), r"cyclic \1"),
    (re.compile(r"\bds(DNA|RNA)\b"), r"double-stranded \1"),
    (re.compile(r"\bss(DNA|RNA)\b"), r"single-stranded \1"),
    (re.compile(r"\bGABA([AB])\b"), r"GABA \1"),
    (re.compile(r"\b([Kk]appa)B\b"), r"\1 B"),
    (re.compile(r"\b[Aa]po([A-E])(?![a-z])"), r"apo \1"),
    (re.compile(r"\bCrCl\b"), "creatinine clearance"),
    (re.compile(r"\bT[Oo]RCH+[Ee]S\b"), "TORCHES"),
    (re.compile(r"\b[Hh]x\b"), "history"),
    (re.compile(r"\b[Tt]x\b"), "treatment"),
    (re.compile(r"\b[Dd]x\b"), "diagnosis"),
    (re.compile(r"\b[Ss]x\b"), "symptoms"),
    (re.compile(r"\b[Ff]x\b"), "fracture"),
    (re.compile(r"\b[Aa]bx\b"), "antibiotics"),
    (re.compile(r"\bsubQ\b"), "subcutaneous"),
    (re.compile(r"(?<=\d)\s?\^?(st|nd|rd|th)\b"), r"\1"),
    (re.compile(r"\bHgb\b|\bHb\b(?![A-Z-])"), "hemoglobin"),
    (re.compile(r"\bt\((\d+);\s*(\d+)\)(?=\s+translocation)"), r"\1 \2"),
    (re.compile(r"\bt\((\d+);\s*(\d+)\)"), r"translocation \1 \2"),
    (re.compile(r"\bt ?1/2\b"), "half-life"),
    # charges and counts, which are not "positive": NAD+, HPO4 2-, 65+ years, CD4+ count
    (re.compile(r"\b(NADP?|FAD)\^?\+(?![A-Za-z0-9])"), r"\1 plus"),
    (re.compile(r"\[A\^?-\]"), "A minus"),
    (re.compile(r"(?<=\d)\^(\d)-(?![A-Za-z0-9])"), r" \1 minus"),
    (re.compile(r"(?<!CD\d)(?<!CD\d\d)(?<=[A-Z]\d)\^-(?![A-Za-z0-9])"), " minus"),
    (re.compile(r"\bCD([48])\^?\+(?=:| (?:T[- ]cell )?counts?\b| levels?\b| ratio\b)"), r"CD\1"),
    (re.compile(r"(?<![A-Za-z\d.^])(\d+)\+(?=\s|$|[,.;:)])"), r"\1 plus"),
    # positive and negative signs after a marker: CD4+, Rh-, (+)
    (re.compile(r"\(\+\)"), " positive "),
    (re.compile(r"(?<=[A-Za-z0-9])\s?\^\+"), " positive"),
    (re.compile(r"(?<=[A-Za-z0-9])\s?\^-(?=\s|$|[,.;:)])"), " negative"),
    (re.compile(r"\(-\)"), " negative "),
    (re.compile(r"(?<=[A-Za-z0-9])\+(?=\s|$|[,.;:)])"), " positive"),
    (re.compile(r"(?<=[A-Z0-9][A-Za-z0-9])-(?=\s(?!or\b|and\b|to\b)|$|[,.;:)])"), " negative"),
    # units
    (re.compile(rf"\b({_alt(_AMOUNT)})/({_alt(_PER)})(?![A-Za-z])"), lambda m: f"{_AMOUNT[m.group(1)]} per {_PER[m.group(2)]}"),
    (re.compile(rf"/\s?({_alt(_PER)})(?![A-Za-z0-9])"), lambda m: f" per {_PER[m.group(1)]}"),
    (re.compile(r"\bmm ?Hg\b"), "millimeters of mercury"),
    (re.compile(rf"(?<=\d)\s?({_alt(_AREA)})\^([23])(?![A-Za-z0-9])"),
     lambda m: f" {'square' if m.group(2) == '2' else 'cubic'} {_AREA[m.group(1)]}"),
    (re.compile(rf"(?<=\d)\s?({_alt(_AFTER_NUMBER)})(?![A-Za-z0-9])"), lambda m: f" {_AFTER_NUMBER[m.group(1)]}"),
    (re.compile(r"(?<=\d)-(cm|mm)\b(?!-)"), lambda m: "-" + _AREA[m.group(1)][:-1]),  # an 8-cm mass
    (re.compile(rf"(?<![A-Za-z0-9/-]){_M}?({_alt(_ALONE)})(?![A-Za-z0-9/^])"), lambda m: m.group(0).replace(m.group(1), _ALONE[m.group(1)])),
    # numbers
    (re.compile(r"\b14-3-3\b"), "14 3 3"),
    (re.compile(r"\b(\d),(\d)(?=-[A-Za-z])"), r"\1 \2"),  # 2,3-BPG, fructose-1,6-bisphosphate
    (re.compile(r"(?<=[a-z]-)(\d)-(\d)(?=-[a-z])"), r"\1 \2"),
    (re.compile(r"\b([CTLSV]\d{1,2})\s?[-–]\s?([CTLSV]\d{1,2})\b"), r"\1 to \2"),  # C5-T1, V1-V3
    (re.compile(r"(?<=\d) 1/2\b"), " and a half"),
    (re.compile(r"(?<![\w/.])(\d)/(\d)(?:th|rd|nd)s?\b"), _fraction),
    (re.compile(r"(?<![\w/.])([1-6])/6(?![\w/])(?=[^.?!]{0,60}\bmurmur)"), r"\1 out of 6"),  # a 2/6 murmur
    (re.compile(r"\b(CDK|CK|cytokeratin|HPV|HSV|HHV)(\s?)(\d+)/(\d+)\b"), r"\1\2\3 and \4"),
    (re.compile(r"(?<![\w/.])(?<![A-Za-z]-)(\d{1,2})/(\d{1,2})(?![\w/])"), _fraction),
    (re.compile(r"(?<=[A-Za-z]\d)/(?=\d\b)|(?<=[A-Za-z]-\d)/(?=\d\b)"), " or "),  # "BRCA1/2", "HIV-1/2"
    (re.compile(r"\b(than|to|of|is|equals|below|above|from|at|about|between|score)\s-(?=\d)"), r"\1 negative "),
    (re.compile(r"\(-(?=\d)"), "(negative "),
    (re.compile(r"(?<=\d) / (?=(?:< ?|less than )?\d+ (?:mmHg|millimeters of mercury)\b)"), " over "),  # a blood pressure
    (re.compile(r"(?<=\d)/(?=\d)"), " over "),
    (re.compile(r"(?<=\d)\s?%\s?-\s?(?=\d)"), " percent to "),
    (re.compile(r"(?<=\d)\s?-\s?(?=\d)"), " to "),
    (re.compile(r"\b([Bb]etween \d+(?:\.\d+)?(?: percent)?) to (?=\d)"), r"\1 and "),
    (re.compile(r"\b([A-Za-z])\^2(?![A-Za-z0-9])"), r"\1 squared"),
    (re.compile(r"(?<=\d)\s?%"), " percent"),
    (re.compile(r"(?<=\d)\^(?=\d)"), " to the "),
    (re.compile(r"(?:(?<=[\s(])|^)>\s?(?=[\d\w])"), "greater than "),
    (re.compile(r"(?:(?<=[\s(])|^)<\s?(?=[\d\w])"), "less than "),
    (re.compile(r"\s=\s"), " equals "),
    (re.compile(r"(?<=[A-Za-z0-9)\]*])\s\+\s(?=[A-Za-z0-9(\[↑↓])"), " plus "),
    (re.compile(r"(?<=[a-z])/(?=[a-z])"), " or "),
    (re.compile(r"\^"), " "),
]
# "von Willebrand factor (vWF)" would otherwise say the same words twice
_SAID_TWICE = re.compile(r"(?i)\b([\w-]+(?: [\w-]+){0,3})(s?) \(\1s?\)")
_GLUED_GREEK_AFTER = re.compile(r"(?<![a-z])(alpha|beta|gamma|delta|kappa|epsilon|lambda|sigma|omega)(?=[A-Z])")
_GLUED_GREEK_BEFORE = re.compile(r"(?<=[A-Za-z])(?<![a-z]{2})(alpha|beta|gamma|delta|kappa|epsilon)(?![a-z])")
_ONE_UNIT = re.compile(
    r"(?<![\d.,/])\b1 ((?:square |cubic )?)(centimeter|millimeter|micrometer|nanometer|meter|milligram|microgram"
    r"|kilogram|gram|nanogram|milliliter|deciliter|liter|millimole|week|year|hour|minute|second|day|month|pound"
    r"|ounce|millisecond|millivolt)s\b"
)
_ACCENTS = re.compile(r"[̀-ͯ]")


def _range(m: re.Match) -> str:
    a, b = m.group(1), m.group(2)
    if len(a) == 1 and len(b) == 1:  # "I-V" could be letters
        return m.group(0)
    return f"{_ONES[a]} to {_ONES[b]}"


def _romans(text: str) -> str:
    text = _SEVERAL_NERVES.sub("CNs", text)
    text = _ROMAN_GLUED.sub(lambda m: f"{m.group(1)} {_ONES[m.group(2)]}", text)
    text = _ROMAN_DRUG_CLASS.sub(r"one \1", text)
    text = _ROMAN_RANGE.sub(_range, text)
    text = _ROMAN_LETTER.sub(lambda m: f"{(m.group(1) or '').upper()} {_ONES[m.group(2)]} {m.group(3).upper()}".strip(), text)
    text = _ROMAN_CLASS.sub(lambda m: f"{m.group(1)}{_ONES[m.group(2)]} {m.group(3)}", text)
    text = _ROMAN_ALWAYS.sub(lambda m: _ONES[m.group(1)], text)
    text = _ROMAN_AFTER.sub(lambda m: m.group(1) + _ONES[m.group(2)], text)
    text = _ROMAN_OUT_OF.sub(lambda m: m.group(1) + _ONES[m.group(2)], text)
    text = _ROMAN_AFTER_V1.sub(lambda m: m.group(1) + "six", text)
    for _ in range(3):  # lists: "factors II, VII, IX and X", "V, VI, VII and VIII"
        text = _ROMAN_LIST.sub(lambda m: m.group(1) + _ONES[m.group(2)], text)
        text = _ROMAN_BEFORE.sub(lambda m: _ONES[m.group(1)], text)
    return text


_DECADES = {"2": "twenties", "3": "thirties", "4": "forties", "5": "fifties", "6": "sixties",
            "7": "seventies", "8": "eighties", "9": "nineties"}

# "2° AV block" is second-degree; "2° to", "1° hyperparathyroidism" are secondary, primary
_ORDINAL = {"1": "first", "2": "second", "3": "third"}
_RANK = {"1": "primary", "2": "secondary", "3": "tertiary"}
_DEGREE_OF = re.compile(rf"(?<![\d.])([123])[°º](?={_M}?\s*{_M}?(?:AV\b|heart block|block\b|burns?\b|degree\b))")
_DEGREE = re.compile(rf"(?<![\d.])([123])[°º](?={_M}?\s+{_M}?(?!of\b|angle|[CF]\b)[A-Za-z])")


_TOKEN = re.compile(r"\w+|[^\w\s]")


def _marks_onto(plain: str, marked: str) -> str:
    """Puts the hidden-answer marks of `marked` into `plain`, the same text worded without them.
    A sign or unit that touches a mark is then read as it would be anywhere else."""
    bare = marked.replace(OPEN, "").replace(CLOSE, "")
    old, new = list(_TOKEN.finditer(bare)), list(_TOKEN.finditer(plain))
    if not old or not new:
        return marked
    words, now = [t.group(0) for t in old], [t.group(0) for t in new]
    steps = [(0, len(words), 0, len(now))] if words == now else [
        step[1:] for step in difflib.SequenceMatcher(None, words, now, autojunk=False).get_opcodes()
    ]
    starts, ends = [t.start() for t in old], [t.end() for t in old]

    def same_letters(i1: int, i2: int, j1: int, j2: int) -> bool:
        return "".join(words[i1:i2]) == "".join(now[j1:j2])  # only the spacing changed: "beta1", "beta 1"

    def letter(count: int, j1: int, j2: int, closing: bool) -> int:
        """Where in `plain` the count-th letter of the words j1..j2 is."""
        for k in new[j1:j2]:
            size = k.end() - k.start()
            if count < size or (closing and count == size):
                return k.start() + count
            count -= size
        return new[j2 - 1].end()

    def opens(at: int) -> int:
        """Before the word that follows the mark (or inside it, for part of a word)."""
        t = next((k for k, end in enumerate(ends) if end > at), None)
        if t is None:
            return len(plain)
        inside = max(0, at - starts[t])
        for i1, i2, j1, j2 in steps:
            if i1 == i2 == t and not inside and j1 < j2:  # words added right at the mark belong to the answer
                return new[j1].start()
            if i1 <= t < i2:
                if words[i1:i2] == now[j1:j2]:
                    return new[j1 + t - i1].start() + inside
                if same_letters(i1, i2, j1, j2):
                    return letter(sum(map(len, words[i1:t])) + inside, j1, j2, False)
                return new[j1].start() if j1 < len(new) else len(plain)
        return len(plain)

    def closes(at: int) -> int:
        """After the word before the mark."""
        t = next((k for k in range(len(old) - 1, -1, -1) if starts[k] < at), None)
        if t is None:
            return 0
        whole = at >= ends[t]
        place = 0
        for i1, i2, j1, j2 in steps:
            if i1 <= t < i2:
                if words[i1:i2] == now[j1:j2]:
                    k = new[j1 + t - i1]
                    place = k.end() if whole else k.start() + at - starts[t]
                elif same_letters(i1, i2, j1, j2):
                    place = letter(sum(map(len, words[i1:t])) + at - starts[t], j1, j2, True)
                else:
                    place = new[j2 - 1].end() if j2 else 0
            elif i1 == i2 == t + 1 and whole and j1 < j2:
                place = new[j2 - 1].end()
        return place

    out, done, at = [], 0, 0
    for ch in marked:
        if ch in (OPEN, CLOSE):
            here = min(len(plain), max(done, opens(at) if ch == OPEN else closes(at)))
            out += [plain[done:here], ch]
            done = here
        else:
            at += 1
    result = "".join(out) + plain[done:]
    # "a(n) [answer]": the article shouldn't give the hidden word away
    was = [re.search(r"\b[Aa] ?\"? ?$", marked[: m.start()]) for m in re.finditer(re.escape(OPEN), marked)]
    places = [m.start() for m in re.finditer(re.escape(OPEN), result)]
    if len(was) == len(places):
        for plain_a, start in reversed(list(zip(was, places))):
            article = re.search(r"\b([Aa])n( ?\"? ?)$", result[:start])
            if plain_a and article:
                result = result[: article.start()] + article.group(1) + article.group(2) + result[start:]
    return result if marks_match(marked, result) else marked


def plain_speakable(text: str) -> str:
    """Says symbols, units and shorthand in words. Hidden-answer marks stay around the same words."""
    _now.answers = [a.strip().lower() for a in MARKED.findall(text) if len(a.strip()) > 3]
    try:
        marked = _speakable(text)
        if OPEN not in text:
            return marked
        return _marks_onto(_speakable(text.replace(OPEN, "").replace(CLOSE, "")), marked)
    finally:
        _now.answers = []


def _speakable(text: str) -> str:
    if "°" in text or "º" in text:
        text = _DEGREE_OF.sub(lambda m: _ORDINAL[m.group(1)] + "-degree", text)
        text = _DEGREE.sub(lambda m: _RANK[m.group(1)], text)
    text = re.sub(r"Α(?=[a-z])", "A", text)  # a Greek capital alpha typed for the A of "Alpha"
    for old, new in _CHARS.items():
        if old in text:
            text = text.replace(old, new)
    for pattern, name in _ION_RULES:
        text = pattern.sub(name, text)
    text = _ION_PAIR.sub(r"\1 \2", text)  # the sodium-potassium pump, not "sodium or potassium"
    text = _romans(text)
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    text = re.sub(r"↑\s*(?=in\b)", " an increase ", text)  # "characterized by ↑ in blood pressure"
    text = re.sub(r"↓\s*(?=in\b)", " a decrease ", text)
    text = _SYMBOL.sub(_symbol, text)
    text = _GLUED_GREEK_AFTER.sub(r"\1 ", text)  # NF-kappaB
    text = _GLUED_GREEK_BEFORE.sub(r" \1", text)  # IkappaB, FcepsilonR
    # the voice's dictionary has no accents: Sjögren, Behçet, café
    text = _ACCENTS.sub("", unicodedata.normalize("NFD", text))
    text = re.sub(r"[ \t]+", " ", text).strip()
    text = _ONE_UNIT.sub(r"1 \1\2", text)  # "1 centimeter", not "1 centimeters"
    return _SAID_TWICE.sub(r"\1\2", text)


def say_as(text: str, words: dict[str, str]) -> str:
    """Swaps each of the user's own words for how they asked it to be said."""
    if not words:
        return text
    lookup = {k.lower(): v for k, v in words.items()}
    pattern = "|".join(re.escape(k) for k in sorted(lookup, key=len, reverse=True))
    said = re.sub(rf"(?i)(?<![A-Za-z])(?:{pattern})(?![A-Za-z])", lambda m: lookup[m.group(0).lower()], text)
    return _SAID_TWICE.sub(r"\1\2", said)  # the user's "vWF" after the card's own "von Willebrand factor"
