"""Turns a note's fields into the plain text that gets read aloud.

No Anki imports here, so this file can be tested on its own (tests/test_text.py).

A hidden cloze answer is wrapped in OPEN/CLOSE marks. The marks survive the rewriting step,
and are then swapped for the word "blank" (question side) or dropped (answer side), so the
answer can never leak into the question audio.
"""

from __future__ import annotations

import html
import re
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
_TAG = re.compile(r"(?s)<[^>]*>")
_ENDS_SENTENCE = re.compile(rf"[.!?:;,]{re.escape(CLOSE)}?$")


def html_to_text(field_html: str) -> str:
    """Plain text of a field: no tags, pictures or sound, one sentence per line of the card."""
    text = _DROP_BLOCKS.sub(" ", field_html)
    text = _SOUND.sub(" ", text)
    text = _SUP.sub(lambda m: "^" + m.group(1) if m.group(1).strip() else "", text)
    text = _BREAK.sub("\n", text)
    text = _CELL.sub(", ", text)
    text = _TAG.sub("", text)
    text = html.unescape(text).replace("\xa0", " ")
    lines = [re.sub(r"\s+", " ", line).strip(" ,") for line in text.split("\n")]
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
    return _tidy(text)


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
        return _tidy(marked.replace(OPEN, " ").replace(CLOSE, " "))
    seen: list[str] = []
    for a in hidden_answers(marked):
        if a not in seen:
            seen.append(a)
    return ". ".join(seen)


# Wording
########################################################################
# Rules that say symbols, units and shorthand in words, for the voice. They are
# written for how the AnKing Step deck phrases things, and never touch the ⟦ ⟧ marks.

_M = rf"[{OPEN}{CLOSE}]"  # a hidden-answer mark, which may sit between two words of a rule

_CHARS = {
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁺": "+", "⁻": "-", "−": "-", "º": "°",
    "′": " prime", "½": " one half", "“": '"', "”": '"', "‘": "'", "’": "'", "​": "", "‌": "", "‍": "",
    "⊕": " positive ", "⊝": " negative ", "♥": "",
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

_IONS = [
    (r"HCO3", r"-", "bicarbonate"), (r"PO4", r"3-", "phosphate"), (r"NH4", r"\+", "ammonium"),
    (r"Na", r"\+", "sodium"), (r"K", r"\+", "potassium"), (r"Cl", r"-", "chloride"), (r"Ca", r"2\+", "calcium"),
    (r"Mg", r"2\+", "magnesium"), (r"Fe", r"2\+", "ferrous iron"), (r"Fe", r"3\+", "ferric iron"),
    (r"Zn", r"2\+", "zinc"), (r"Cu", r"2\+", "copper"), (r"Li", r"\+", "lithium"), (r"H", r"\+", "hydrogen"),
]
_ION_RULES = [
    (re.compile(rf"(?<![A-Za-z0-9]){symbol}\^?{charge}(?![A-Za-z0-9+])"), name) for symbol, charge, name in _IONS
]

_ION_NAMES = "|".join(sorted({name for _, _, name in _IONS}))
_ION_PAIR = re.compile(rf"\b({_ION_NAMES})/({_ION_NAMES})\b")

_ONES = {"I": "one", "II": "two", "III": "three", "IV": "four", "V": "five", "VI": "six", "VII": "seven",
         "VIII": "eight", "IX": "nine", "X": "ten", "XI": "eleven", "XII": "twelve", "XIII": "thirteen"}
# A Roman numeral after one of these is a number; elsewhere "I", "V", "X" and "IV" are letters
# (troponin I, penicillin V, fragile X, IV fluids)
_NUMBERED = (
    "CN|nerves?|types?|class(?:es)?|MHC|angiotensin|neurofibromatosis|(?:anti-)?factors?|synthetase|leads?|"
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
_ROMAN_ALWAYS = re.compile(r"\b(II|III|VII|VIII|IX|XI|XII|XIII)\b(?![-'])")
_ROMAN_AFTER = re.compile(rf"\b((?:{_NUMBERED})\s*{_M}?\s*)(IV|VI|I|V|X)\b(?!-ray)", re.I)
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
                 "mmHg": "millimeters of mercury", "g": "grams", "ng": "nanograms", "μL": "microliters"}
_alt = lambda d: "|".join(re.escape(k) for k in sorted(d, key=len, reverse=True))  # noqa: E731
_THIRDS = {"2": "half", "3": "third", "4": "quarter", "5": "fifth", "6": "sixth", "8": "eighth", "10": "tenth"}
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
        r"\b([Aa])\(n\)(?=\s+(?:[aeiAEI]|[oO](?!ne\b|nce\b)|[uU](?:n(?!i)|[lpmdg]|r[gtnc]|tt)|hour|honest|heir"
        r"|8|11\b|18\b|(?!(?:REM|MEK|STEMI|RAS|SARS|SIRS|MALT|MEN|HELLP|HIDA|FAST|FISH|LASIK|SERM|LEEP|NICU|RAST|SCID|SIDS|MERS|ROS|HIV-?\d)\b)"
        r"[AEFHILMNORSX](?=[A-Z0-9]|-[A-Za-z0-9])))"
    ), r"\1n"),
    (re.compile(r"\b([Aa])\(n\)"), r"\1"),
    (re.compile(r"(?<![A-Za-z0-9])([35])'\s*(?:→|->|-|to)\s*([35])'"), r"\1 prime to \2 prime"),
    (re.compile(r"~\s*(?=\d)"), "about "),
    (re.compile(r"\by\.o\.(?=\s*[)A-Z]|\s*$)"), "year old"),
    (re.compile(r"\by\.o\.?"), "year old"),
    (re.compile(r"\bq(\d+)h\b"), r"every \1 hours"),
    (re.compile(r"\bq(annually|daily|weekly|monthly)\b"), r"\1"),
    # the bundle of His is named after Wilhelm His: "hiss"
    (re.compile(r"\b(bundle of |bundle of the )His\b"), r"\1Hiss"),
    (re.compile(r"\bHis(?=[- ]Purkinje| bundle)"), "Hiss"),
    (re.compile(r"\b(?:aka|a\.k\.a\.?)(?=\s)"), "also known as"),
    (re.compile(r"(?<=[a-z])\((e?s)\)"), r"\1"),
    (re.compile(r"(?<![A-Za-z0-9])([35])'(?=[\s\-),.;:]|$)"), r"\1 prime"),
    (re.compile(r"(?<![cm]m )(?<![cm]m)\bH2O\b"), "water"),
    (re.compile(rf"(?<=[A-Za-z)]){_M}?\s/\s{_M}?(?=[A-Za-z(])"), lambda m: m.group(0).replace("/", "or")),
    # names of people and bacteria
    (re.compile(r"\b([A-Z])\. (?=[a-z]{4,})"), r"\1 "),
    (re.compile(r"\bspp?\.(?=\s|$|[,;)])|\bspp\b"), "species"),
    # anatomy and writing shorthand
    (re.compile(r"(?<=[a-z]{4}) nn\.(?=\s|$|[,;)])"), " nerves"),
    (re.compile(r"(?<=[a-z]{4}) n\.(?=\s|$|[,;)])"), " nerve"),
    (re.compile(r"(?<=[a-z]{4}) aa\.(?=\s|$|[,;)])"), " arteries"),
    (re.compile(r"(?<=[a-z]{4}) a\.(?=\s|$|[,;)])"), " artery"),
    (re.compile(r"(?<=[a-z]{4}) vv\.(?=\s|$|[,;)])"), " veins"),
    (re.compile(r"(?<=[a-z]{4}) v\.(?=\s|$|[,;)])"), " vein"),
    (re.compile(r"(?<=[a-z]{4}) mm\.(?=\s|$|[,;)])"), " muscles"),
    (re.compile(r"\be\.g\.,?|\beg[.,:]"), "for example,"),
    (re.compile(r"\bi\.e\.,?|\bie[.,:]"), "that is,"),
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
    (re.compile(r"\bN/V\b"), "nausea and vomiting"),
    (re.compile(r"\bBx\b"), "biopsy"),
    (re.compile(r"\bAbs\b"), "antibodies"),
    (re.compile(r"\bLN(s?)\b"), r"lymph node\1"),
    (re.compile(r"\bw/o\b"), "without"),
    (re.compile(r"\bw/(?=\s|\w)"), "with "),
    (re.compile(r"\bU/S\b"), "ultrasound"),
    (re.compile(r"\band/or\b"), "and or"),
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
    (re.compile(r"\bt\((\d+);\s*(\d+)\)"), r"translocation \1 \2"),
    (re.compile(r"\bt ?1/2\b"), "half-life"),
    # positive and negative signs after a marker: CD4+, Rh-, (+)
    (re.compile(r"\(\+\)"), " positive "),
    (re.compile(r"(?<=[A-Za-z0-9])\s?\^\+"), " positive"),
    (re.compile(r"(?<=[A-Za-z0-9])\s?\^-(?=\s|$|[,.;:)])"), " negative"),
    (re.compile(r"\(-\)"), " negative "),
    (re.compile(r"(?<=[A-Za-z0-9])\+(?=\s|$|[,.;:)])"), " positive"),
    (re.compile(r"(?<=[A-Z0-9][A-Za-z0-9])-(?=\s(?!or\b|and\b|to\b)|$|[,.;:)])"), " negative"),
    # units
    (re.compile(rf"\b({_alt(_AMOUNT)})/({_alt(_PER)})(?![A-Za-z])"), lambda m: f"{_AMOUNT[m.group(1)]} per {_PER[m.group(2)]}"),
    (re.compile(rf"/\s?({_alt(_PER)})(?![A-Za-z])"), lambda m: f" per {_PER[m.group(1)]}"),
    (re.compile(r"\bmm ?Hg\b"), "millimeters of mercury"),
    (re.compile(rf"(?<=\d)\s?({_alt(_AFTER_NUMBER)})(?![A-Za-z0-9])"), lambda m: f" {_AFTER_NUMBER[m.group(1)]}"),
    # numbers
    (re.compile(r"(?<![\w/.])(\d{1,2})/(\d{1,2})(?![\w/])"), _fraction),
    (re.compile(r"(?<=[A-Za-z]\d)/(?=\d\b)"), " or "),  # "BRCA1/2", "HSV1/2"
    (re.compile(r"(?<=\d)/(?=\d)"), " over "),
    (re.compile(r"(?<=\d)\s?%\s?-\s?(?=\d)"), " percent to "),
    (re.compile(r"(?<=\d)\s?-\s?(?=\d)"), " to "),
    (re.compile(r"(?<=\d)\s?%"), " percent"),
    (re.compile(r"(?<=\d)\^(?=\d)"), " to the "),
    (re.compile(r"(?:(?<=[\s(])|^)>\s?(?=[\d\w])"), "greater than "),
    (re.compile(r"(?:(?<=[\s(])|^)<\s?(?=[\d\w])"), "less than "),
    (re.compile(r"\s=\s"), " equals "),
    (re.compile(r"(?<=[a-z])\s\+\s(?=[A-Za-z])"), " plus "),
    (re.compile(r"(?<=[a-z])/(?=[a-z])"), " or "),
    (re.compile(r"\^"), " "),
]
_SAID_TWICE = re.compile(r"\b([a-z]+) \(\1\)")
_ACCENTS = re.compile(r"[̀-ͯ]")


def _romans(text: str) -> str:
    text = _ROMAN_LETTER.sub(lambda m: f"{(m.group(1) or '').upper()} {_ONES[m.group(2)]} {m.group(3).upper()}".strip(), text)
    text = _ROMAN_CLASS.sub(lambda m: f"{m.group(1)}{_ONES[m.group(2)]} {m.group(3)}", text)
    text = _ROMAN_ALWAYS.sub(lambda m: _ONES[m.group(1)], text)
    text = _ROMAN_AFTER.sub(lambda m: m.group(1) + _ONES[m.group(2)], text)
    for _ in range(3):  # lists: "factors II, VII, IX and X"
        text = _ROMAN_LIST.sub(lambda m: m.group(1) + _ONES[m.group(2)], text)
    return text


_DECADES = {"2": "twenties", "3": "thirties", "4": "forties", "5": "fifties", "6": "sixties",
            "7": "seventies", "8": "eighties", "9": "nineties"}

# "2° AV block" is second-degree; "2° to", "1° hyperparathyroidism" are secondary, primary
_ORDINAL = {"1": "first", "2": "second", "3": "third"}
_RANK = {"1": "primary", "2": "secondary", "3": "tertiary"}
_DEGREE_OF = re.compile(rf"(?<![\d.])([123])[°º](?={_M}?\s*{_M}?(?:AV\b|heart block|block\b|burns?\b|degree\b))")
_DEGREE = re.compile(rf"(?<![\d.])([123])[°º](?={_M}?\s+{_M}?(?!of\b|angle|[CF]\b)[A-Za-z])")


def plain_speakable(text: str) -> str:
    """Says symbols, units and shorthand in words.
    Hidden-answer marks are left exactly where they are."""
    if "°" in text or "º" in text:
        text = _DEGREE_OF.sub(lambda m: _ORDINAL[m.group(1)] + "-degree", text)
        text = _DEGREE.sub(lambda m: _RANK[m.group(1)], text)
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
    text = _SYMBOL.sub(lambda m: _WORDS[m.group(0)], text)
    text = re.sub(r"\b(alpha|beta|gamma|delta|kappa|epsilon|lambda|sigma|omega)(?=[A-Z])", r"\1 ", text)  # NF-κB
    # the voice's dictionary has no accents: Sjögren, Behçet, café
    text = _ACCENTS.sub("", unicodedata.normalize("NFD", text))
    text = re.sub(r"[ \t]+", " ", text).strip()
    return _SAID_TWICE.sub(r"\1", text)


def say_as(text: str, words: dict[str, str]) -> str:
    """Swaps each of the user's own words for how they asked it to be said."""
    if not words:
        return text
    lookup = {k.lower(): v for k, v in words.items()}
    pattern = "|".join(re.escape(k) for k in sorted(lookup, key=len, reverse=True))
    return re.sub(rf"(?i)(?<![A-Za-z])(?:{pattern})(?![A-Za-z])", lambda m: lookup[m.group(0).lower()], text)
