"""Turns text into the phonemes the local voice (Kokoro) speaks. No Anki imports here; this
runs inside local_worker.py.

Out of the box the voice guesses every word's sound from its spelling, which goes wrong for
much of medicine ("achalasia", "pruritus", "difficile"). Here each word is instead looked up:

  1. lexicon/medical.json        medical words, names and drugs the dictionary below lacks,
                                 and which acronyms are said as words (HAART, ELISA)
  2. lexicon/us_gold.json        the dictionary the voice was trained with (from the Misaki
     lexicon/us_silver.json      project, Apache 2.0), about 180,000 words
  3. endings (-s, -ed, -ing) of words found in 1 and 2
  4. letter by letter, for acronyms and lab shorthand (IgA, SLE, mRNA)
  5. a guess from the spelling (espeak), only when nothing above knows the word

The lookup and word-ending rules follow Misaki's English G2P, without its grammar tagger: the
few words whose sound depends on grammar ("presents", "use", "tear") are decided by the
neighbouring words instead, tuned for how flashcards phrase things."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from typing import Callable

PRIMARY, SECONDARY = "ˈ", "ˌ"
STRESSES = SECONDARY + PRIMARY
VOWELS = frozenset("AIOQWYaiuæɑɒɔəɛɜɪʊʌᵻɐ")
CONSONANTS = frozenset("bdfhjklmnpstvwzðŋɡɹɾʃʒʤʧθ")
US_TAUS = frozenset("AIOWYiuæɑəɛɪɹʊʌ")
KEEP_PUNCTUATION = frozenset(",.;:!?—…()\"“”")
ENDS_PHRASE = frozenset(",.;:!?—…()")

_TOKEN = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)*|\d+(?:,\d{3})*(?:\.\d+)?(?:st|nd|rd|th)?(?![A-Za-z\d])|\d+|\s+|.", re.S)
_NAME = re.compile(r"^(Mc|Mac|De|Di|Du|La|Le|Van|Von|St|O')[A-Z][a-z]+$")

ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
        "sixteen seventeen eighteen nineteen").split()
TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
ORDINALS = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth",
            "nine": "ninth", "twelve": "twelfth"}

# Words before which a heteronym is a verb ("may present", "to use") or a noun ("the use")
VERB_BEFORE = frozenset("to can may might will would should must could not cannot can't don't doesn't didn't won't "
                        "does do did they we you who which typically usually often commonly classically generally "
                        "initially also rarely eventually ultimately then never always sometimes frequently "
                        "occasionally normally primarily mainly directly further".split())
NOUN_BEFORE = frozenset("a an the of in this its their his her no any with by for from on during after "
                        "before drug alcohol tobacco substance".split())
BE = frozenset("is are be was were been being not".split())
# For these the dictionary's default is the wrong one for flashcards
PREFER = {"use": "NOUN", "abuse": "NOUN", "discharge": "NOUN", "transplant": "NOUN", "contents": "NOUN",
          "content": "NOUN", "preload": "NOUN", "obligate": "ADJ"}
# In medical cards these are only ever one of their two words: "consists" is never CON-sists,
# "the nucleus projects to", "volume overload", "the virus replicates", "reticulate body".
FIXED = {"presents": "VERB", "increases": "DEFAULT", "decreases": "VERB", "affects": "VERB", "consists": "DEFAULT",
         "consist": "DEFAULT", "closer": "DEFAULT", "complement": "DEFAULT", "separates": "VERB",
         "overflow": "NOUN", "objects": "DEFAULT", "suspect": "VERB", "overload": "NOUN",
         "segments": "DEFAULT", "fragments": "DEFAULT", "replicate": "VERB", "replicates": "VERB",
         "subjects": "DEFAULT", "overuse": "NOUN", "misuse": "NOUN", "inserts": "DEFAULT", "initiate": "VERB",
         "initiates": "VERB", "transform": "DEFAULT", "implants": "NOUN", "defects": "DEFAULT",
         "defect": "DEFAULT", "reticulate": "ADJ", "produce": "DEFAULT", "progresses": "VERB",
         "contracts": "VERB", "associate": "VERB", "associates": "VERB", "degenerate": "VERB",
         "convert": "DEFAULT", "converts": "DEFAULT", "moderate": "DEFAULT", "absent": "DEFAULT",
         "contrast": "DEFAULT", "mouth": "DEFAULT", "opiate": "DEFAULT", "opiates": "DEFAULT", "deliberate": "ADJ",
         "foliate": "ADJ", "coordinate": "VERB", "coordinates": "VERB", "degenerates": "VERB",
         "approximates": "VERB", "suspects": "VERB", "excise": "VERB", "excises": "VERB", "permits": "VERB",
         "winds": "VERB", "augment": "VERB", "diagnoses": "NOUN", "relapse": "DEFAULT", "articulate": "VERB",
         "articulates": "VERB", "appropriate": "DEFAULT"}
# Words that come before the noun of a pair: "a marked increase", "flat affect", "a cold compress"
BEFORE_AMOUNT = frozenset("a an the this no any marked slight significant rapid sudden gradual progressive "
                          "compensatory resulting subsequent net greater smaller large small mild dramatic "
                          "transient initial relative absolute corresponding".split())
BEFORE_AFFECT = frozenset("flat flattened blunted restricted constricted labile inappropriate depressed euthymic "
                          "pseudobulbar negative positive mood bright broad full congruent incongruent shallow "
                          "euphoric irritable dysphoric sad his her patient's of".split())
MOVES = frozenset("to into onto from through via across out down back away freely passively readily easily "
                  "directly primarily mainly neurons fibers axons bilaterally ipsilaterally contralaterally "
                  "anteriorly posteriorly laterally medially".split())
ALIVE = frozenset("attenuated vaccine vaccines birth births virus viruses organism organisms bacteria born cells "
                  "donor donors animal animals poultry oral".split())
TEARS_OF_THE_EYE = frozenset("production formation secretion film duct ducts gland glands drop drops fluid sweat saliva".split())
# Words that, anywhere in the sentence, show "tears" are the ones that are cried
CRYING = frozenset("lacrimal nasolacrimal lacrimation saliva sweat mucus crying lysozyme lactoferrin secretions "
                   "produced drainage drain drains path puncta punctum canaliculi".split())
HELPERS = frozenset("do does did can may might will would should could".split())
PRESENTS_HOW = frozenset("with as in during after later early earlier at clinically similarly acutely initially "
                         "differently before within on and or if when".split())
# What cannot follow a word-beginning as a word of its own: "nephro" + "pathy" is not nephropathy
NOT_A_WORD = frozenset("pathy pathies lysis lyses plied psied".split())
# Word beginnings that keep their sound when put in front of a known word ("hyper" + "calcemia").
# Longest first, so "hyper" is tried before "hypo" has a chance at "hyperoxia".
PREFIXES = sorted({
    "non": "nˌɑn", "anti": "ˌænti", "hyper": "hˌIpəɹ", "hypo": "hˌIpO", "post": "pˌOst", "pre": "pɹˌi",
    "sub": "sˌʌb", "mid": "mˌɪd", "supra": "sˌupɹə", "infra": "ˌɪnfɹə", "intra": "ˌɪntɹə", "inter": "ˌɪntəɹ",
    "extra": "ˌɛkstɹə", "micro": "mˌIkɹO", "macro": "mˌækɹO", "peri": "pˌɛɹi", "para": "pˌɛɹə",
    "retro": "ɹˌɛtɹO", "trans": "tɹˌænz", "pseudo": "sˌudO", "neuro": "nˌʊɹO", "cardio": "kˌɑɹdiO",
    "nephro": "nˌɛfɹO", "hepato": "hˌɛpəɾO", "gastro": "ɡˌæstɹO", "osteo": "ˌɑstiO", "myo": "mˌIO",
    "hemo": "hˌimO", "immuno": "ˌɪmjənO", "lympho": "lˌɪmfO", "thrombo": "θɹˌɑmbO", "endo": "ˌɛndO",
    "exo": "ˌɛksO", "iso": "ˌIsO", "poly": "pˌɑli", "mono": "mˌɑnO", "multi": "mˌʌlti", "un": "ˌʌn",
    "dys": "dˌɪs", "over": "ˌOvəɹ", "under": "ˌʌndəɹ", "semi": "sˌɛmi", "auto": "ˌɔɾO", "electro": "ᵻlˌɛktɹO",
    "photo": "fˌOɾO", "chemo": "kˌimO", "radio": "ɹˌAdiO", "vaso": "vˌAzO", "broncho": "bɹˌɑŋkO",
    "pneumo": "nˌumO", "cyto": "sˌIɾO", "hydro": "hˌIdɹO", "keto": "kˌiɾO", "glyco": "ɡlˌIkO",
    "lipo": "lˌɪpO", "normo": "nˌɔɹmO", "hemi": "hˌɛmi", "ortho": "ˌɔɹθO", "ultra": "ˌʌltɹə",
    "juxta": "ʤˌʌkstə", "epi": "ˌɛpi", "angio": "ˌænʤiO", "arterio": "ɑɹtˌɪɹiO", "athero": "ˌæθəɹO",
    "cerebro": "səɹˌibɹO", "cranio": "kɹˌAniO", "entero": "ˌɛntəɹO", "fibro": "fˌIbɹO", "histo": "hˌɪstO",
    "leuko": "lˌukO", "melano": "mˌɛlənO", "naso": "nˌAzO", "oculo": "ˌɑkjəlO", "patho": "pˌæθO",
    "pharmaco": "fˌɑɹməkO", "phospho": "fˌɑsfO", "psycho": "sˌIkO", "sero": "sˌɪɹO", "spleno": "splˌinO",
    "thyro": "θˌIɹO", "uro": "jˌʊɹO", "veno": "vˌinO", "musculo": "mˌʌskjəlO", "bio": "bˌIO",
    "erythro": "əɹˌɪθɹO", "dermato": "dˌɜɹməɾO", "sclero": "sklˌɛɹO", "tracheo": "tɹˌAkiO",
    "costo": "kˌɑstO", "sterno": "stˌɜɹnO", "thoraco": "θˌɔɹəkO", "cervico": "sˌɜɹvəkO",
    "tubulo": "tˌubjəlO", "glomerulo": "ɡlOmˌɛɹjəlO", "vesico": "vˌɛsəkO", "uretero": "jʊɹˌiɾəɹO",
    "hystero": "hˌɪstəɹO", "salpingo": "sælpˌɪŋɡO", "laryngo": "ləɹˌɪŋɡO", "pharyngo": "fəɹˌɪŋɡO",
    "esophago": "ᵻsˌɑfəɡO", "duodeno": "dˌuədˌinO", "ileo": "ˌɪliO", "colo": "kˌOlO", "pancreatico": "pˌæŋkɹiˌæɾəkO",
    "chole": "kˌOlə", "choledocho": "kəlˌɛdəkO", "spino": "spˌInO", "cortico": "kˌɔɹɾəkO",
    "thalamo": "θˌæləmO", "ventriculo": "vɛntɹˌɪkjəlO", "atrio": "ˌAtɹiO", "sino": "sˌInO",
    "lacto": "lˌæktO", "galacto": "ɡəlˌæktO", "fructo": "fɹˌʌktO", "amino": "əmˌinO", "nitro": "nˌItɹO",
    "sulfo": "sˌʌlfO", "methyl": "mˌɛθᵊl", "acetyl": "əsˌiɾᵊl", "hydroxy": "hIdɹˌɑksi", "deoxy": "diˌɑksi",
    "oxy": "ˌɑksi", "carboxy": "kɑɹbˌɑksi", "proto": "pɹˌOɾO", "meta": "mˌɛɾə", "tetra": "tˌɛtɹə",
    "penta": "pˌɛntə", "hexa": "hˌɛksə", "oligo": "ˌɑləɡO", "pan": "pˌæn", "contra": "kˌɑntɹə",
    "counter": "kˌWntəɹ", "circum": "sˌɜɹkəm", "ante": "ˌænti", "mal": "mˌæl", "mis": "mˌɪs",
    "out": "ˌWt", "up": "ˌʌp", "down": "dˌWn", "self": "sˌɛlf", "well": "wˌɛl", "ill": "ˌɪl",
    "co": "kˌO", "re": "ɹˌi", "de": "dˌi", "bi": "bˌI", "tri": "tɹˌI", "di": "dˌI",
}.items(), key=lambda kv: -len(kv[0]))
LEAD_THE_METAL = frozenset("poisoning toxicity exposure level levels paint pipes ingestion encephalopathy "
                           "intoxication nephropathy lines line".split())


def apply_stress(ps: str | None, stress: float | None) -> str | None:
    """Misaki's stress adjustment: lowers, raises or adds the stress marks of one word."""
    def restress(ps: str) -> str:
        ips = list(enumerate(ps))
        stresses = {i: next(j for j, v in ips[i:] if v in VOWELS) for i, p in ips if p in STRESSES}
        for i, j in stresses.items():
            ips[i] = (j - 0.5, ips[i][1])
        return "".join(p for _, p in sorted(ips))

    if stress is None or ps is None:
        return ps
    if stress < -1:
        return ps.replace(PRIMARY, "").replace(SECONDARY, "")
    if stress == -1 or (stress in (0, -0.5) and PRIMARY in ps):
        return ps.replace(SECONDARY, "").replace(PRIMARY, SECONDARY)
    if stress in (0, 0.5, 1) and all(s not in ps for s in STRESSES):
        return restress(SECONDARY + ps) if any(v in ps for v in VOWELS) else ps
    if stress >= 1 and PRIMARY not in ps and SECONDARY in ps:
        return ps.replace(SECONDARY, PRIMARY)
    if stress > 1 and all(s not in ps for s in STRESSES):
        return restress(PRIMARY + ps) if any(v in ps for v in VOWELS) else ps
    return ps


def number_words(token: str) -> list[str]:
    """How a number is said: "7.5" seven point five, "1,200" one thousand two hundred, "3rd" third."""
    ordinal = token[-2:] in ("st", "nd", "rd", "th")
    digits = (token[:-2] if ordinal else token).replace(",", "")
    whole, _, decimals = digits.partition(".")
    if len(whole) > 9 or (len(whole) > 1 and whole.startswith("0")):
        words = [ONES[int(d)] for d in whole]
    else:
        words = _integer(int(whole))
    if decimals:
        words += ["point"] + [ONES[int(d)] for d in decimals]
    if ordinal and words:
        last = words[-1]
        words[-1] = ORDINALS.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")
    return words


def name_number_words(token: str) -> list[str]:
    """A number that is part of a name, written straight after letters: CD117 is "one seventeen",
    P450 "four fifty", FK506 "five oh six", V600E "six hundred", G20210A digit by digit."""
    if len(token) == 3 and token[0] != "0":
        rest = int(token[1:])
        tail = ["hundred"] if rest == 0 else (["oh", ONES[rest]] if rest < 10 else _integer(rest))
        return [ONES[int(token[0])]] + tail
    if len(token) >= 4:
        return [ONES[int(d)] for d in token]
    return number_words(token)


def _integer(n: int) -> list[str]:
    if n < 20:
        return [ONES[n]]
    if n < 100:
        return [TENS[n // 10]] + ([ONES[n % 10]] if n % 10 else [])
    if n < 1000:
        return [ONES[n // 100], "hundred"] + (_integer(n % 100) if n % 100 else [])
    for size, name in ((1_000_000, "million"), (1000, "thousand")):
        if n >= size:
            return _integer(n // size) + [name] + (_integer(n % size) if n % size else [])
    return []


def _grow(d: dict) -> dict:
    """Adds the capitalised form of each lowercase entry and the reverse (as Misaki does)."""
    e = {}
    for k, v in d.items():
        if len(k) < 2:
            continue
        if k == k.lower():
            if k != k.capitalize():
                e[k.capitalize()] = v
        elif k == k.lower().capitalize():
            e[k.lower()] = v
    return {**e, **d}


A_WAVE_AFTER = frozenset("the tall prominent absent giant cannon large no and".split())


def _clear_ending(ps: str) -> str:
    """A last "eye" sound gets its stress mark (fungi, coli, villi): the voice learned such words
    with the mark, and without it the ending is often swallowed."""
    if " " in ps or len(ps) <= 3 or sum(c in VOWELS for c in ps) < 2:
        return ps
    if ps.endswith("I") and ps[-2] not in "ˌˈ":
        ps = ps[:-1] + "ˌI"
    # The same for a last "oy" (toxoid, sarcoid, cuboid): thyroid and steroid carry the mark in
    # the dictionary, and the few that don't come out nearer "toxid".
    ps = _LAST_OY.sub("ˌY", ps)
    # A word that opens with an unstressed "ay", "eye" or "oh" running straight into a stressed
    # vowel (aorta, aortic, Aedes, iatrogenic): the opening shrinks to a glide, "yorta". Measured,
    # the "ay" of aorta lasts 20 ms at reading speed without the mark and 125 ms with it.
    if ps[0] in "AIO" and ps[1] in "ˈˌ" and ps[2] in VOWELS:
        ps = "ˌ" + ps
    return ps


def _latin_ae(word: str, ps: str) -> str:
    """Latin names and plurals in -ae end in "ay": pneumoniae "new-MOH-nee-ay", viridae, larvae.
    English medicine says "ee" as often; "ay" is the one asked for, and it is used throughout."""
    low = word.lower()
    if len(low) < 5 or not low.endswith("ae") or low in ("algae",) or " " in ps:
        return ps
    m = _AE_END.search(ps)
    return ps[:m.start()] + "ˌA" if m else ps


_AE_END = re.compile(r"[ˈˌ]?[iI]$")
_LAST_OY = re.compile(r"(?<![ˈˌ])Y(?=[dz]{0,2}$)")


class G2P:
    def __init__(self, lexicon_dir: str, fallback: Callable[[str], str] | None = None, british: bool = False) -> None:
        self.british = british
        self.fallback = fallback
        region = "gb" if british else "us"
        self.golds = _grow(self._load(lexicon_dir, f"{region}_gold.json"))
        self.silvers = _grow(self._load(lexicon_dir, f"{region}_silver.json"))
        medical = self._load(lexicon_dir, "medical.json")
        self.medical: dict[str, str] = medical.get("words", {})
        self.spoken_acronyms = frozenset(medical.get("spoken_acronyms", []))
        self.letter_acronyms = frozenset(medical.get("letter_acronyms", []))
        self.letters = {c: self.golds[c] for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}
        # Words that fell through to the spelling guess, and tokens said letter by letter:
        # kept for finding gaps in the lexicon
        # the other words of the sentence being said, before and after the current word
        self._around: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())
        self.guessed: dict[str, str] = {}
        self.spelled: set[str] = set()

    @staticmethod
    def _load(folder: str, name: str) -> dict:
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                return json.load(f)
        except OSError:
            return {}

    # Looking a word up
    ####################################################################

    def spell(self, word: str) -> str | None:
        """Letter by letter, with the main stress on the last letter: "SLE" as S-L-E."""
        ps = [self.letters.get(c.upper()) for c in word if c.isalpha()]
        if not ps or None in ps:
            return None
        joined = apply_stress("".join(ps), 0)
        head, sep, tail = joined.rpartition(SECONDARY)
        return head + PRIMARY + tail if sep else joined

    def _choose(self, word: str, entry: dict, prev: str, nxt: str, at_end: bool) -> str | None:
        """Picks among the pronunciations of a word whose sound depends on its role."""
        lw = word.lower()
        if "None" in entry:
            return entry["None"] if at_end else entry["DEFAULT"]
        verbish = prev in VERB_BEFORE or (len(prev) > 3 and prev.endswith("s") and prev not in NOUN_BEFORE and not prev.endswith(("ss", "us", "is")))
        nounish = prev in NOUN_BEFORE or nxt == "of"
        if lw in FIXED:
            return entry.get(FIXED[lw], entry["DEFAULT"])
        earlier, later = self._around
        if lw in ("tear", "tears"):
            eye = (nxt in TEARS_OF_THE_EYE or prev in ("artificial", "crocodile", "lacrimal", "emotional", "reflex", "basal")
                   or any(w in CRYING for w in earlier) or any(w in CRYING for w in later))
            return entry["DEFAULT"] if eye else entry.get("VERB", entry["DEFAULT"])
        if lw == "present":
            verb = prev not in BE and (nxt in ("with", "as") or verbish)
            if not verb and prev not in BE and prev not in NOUN_BEFORE and (at_end or nxt in PRESENTS_HOW):
                # "How does a patient with gout present?": the helper verb sits earlier in the sentence
                helper = max((n for n, w in enumerate(earlier) if w in HELPERS), default=-1)
                verb = helper >= 0 and not any(w in BE for w in earlier[helper + 1:])
            return entry.get("VERB" if verb else "DEFAULT")
        role = self._role(lw, prev, nxt, at_end)
        if role:
            return entry.get(role, entry["DEFAULT"])
        want = PREFER.get(lw)
        if want == "VERB":
            return entry.get("DEFAULT" if nounish else "VERB", entry["DEFAULT"])
        if want in ("NOUN", "ADJ"):
            return entry.get("DEFAULT" if verbish and prev not in ("also",) else want, entry["DEFAULT"])
        if verbish and not nounish and "VERB" in entry:
            return entry["VERB"]
        if nounish and not verbish and "NOUN" in entry:
            return entry["NOUN"]
        return entry["DEFAULT"]

    @staticmethod
    def _role(lw: str, prev: str, nxt: str, at_end: bool) -> str | None:
        """The role of some common words of medical cards, told from the word on either side."""
        told = prev in VERB_BEFORE
        if lw == "affect":  # the verb, except as the psychiatric sign: "flat affect"
            return "DEFAULT" if prev in BEFORE_AFFECT or (at_end and not told) else "VERB"
        if lw == "increase":
            return "NOUN" if prev in BEFORE_AMOUNT else "DEFAULT"
        if lw == "decrease":
            return "DEFAULT" if prev in BEFORE_AMOUNT else "VERB"
        if lw == "diffuse":  # "diffuse rash", "leads to diffuse edema", but "ions diffuse across"
            return "DEFAULT" if nxt in MOVES or (told and (at_end or nxt in ("and", "or"))) else "ADJ"
        if lw == "precipitates":  # "immune precipitates", but "cold precipitates an attack"
            noun = prev in ("a", "the", "of", "these", "those", "as", "form", "forms", "forming", "white", "yellow",
                            "insoluble", "protein", "immune", "crystalline", "with", "and")
            return "DEFAULT" if noun else "VERB"
        if lw in ("correlate", "correlates"):
            return "NOUN" if prev in ("clinical", "anatomic", "anatomical", "pathologic", "structural", "a", "the") else "DEFAULT"
        if lw == "object":
            return "VERB" if prev in ("not", "to", "may", "can", "would", "does", "might", "will", "could", "should") else "DEFAULT"
        if lw == "separate":  # "two separate lesions", but "which separate the lobes"
            return "VERB" if told or prev in ("that", "which") or nxt in ("from", "into", "the", "during", "out") else "DEFAULT"
        if lw == "alternate":
            return "VERB" if nxt in ("between", "with") or (told and at_end) else "DEFAULT"
        if lw == "approximate":
            return "VERB" if told or prev in ("closely", "roughly") else "DEFAULT"
        if lw == "ejaculate":
            return "DEFAULT" if prev in ("to", "can", "cannot", "may", "not", "will") else "NOUN"
        if lw == "content":  # "is content with", otherwise what something contains
            happy = nxt == "with" and (prev in BE or prev in ("seem", "seems", "appear", "appears", "feel", "feels", "quite", "perfectly"))
            return "DEFAULT" if happy else "NOUN"
        if lw in ("aggregates", "duplicates"):
            return "VERB" if told or prev in ("that", "which", "it") else "DEFAULT"
        if lw == "precipitate":
            return "DEFAULT" if prev in ("a", "the", "this", "white", "yellow", "insoluble") else "VERB"
        if lw == "progress":
            return "VERB" if told or nxt in MOVES or nxt in ("toward", "towards", "rapidly", "slowly", "over", "quickly", "despite") else "DEFAULT"
        if lw == "live":  # "live vaccine", but "can live without oxygen"
            return "DEFAULT" if nxt in ALIVE or not told else "VERB"
        if lw == "uses":
            noun = prev in NOUN_BEFORE or prev in ("clinical", "therapeutic", "medical", "other", "main", "common", "many", "several") or nxt in ("of", "include", "are", "for")
            return "NOUN" if noun else "DEFAULT"
        if lw in ("project", "projects"):
            return "VERB" if told or nxt in MOVES else "DEFAULT"
        if lw == "conduct":
            return "DEFAULT" if nxt in ("disorder", "problems") else "VERB"
        if lw == "contract":
            return "DEFAULT" if prev in ("a", "the", "capitated", "written", "verbal", "legal") else "VERB"
        if lw == "aspirate":
            return "DEFAULT" if told or nxt in ("the", "a", "fluid", "contents", "food", "foreign", "into", "during", "while") else "NOUN"
        if lw == "extract":
            return "DEFAULT" if told else "NOUN"
        if lw in ("compress", "compresses"):
            return "NOUN" if prev in ("warm", "cold", "cool", "hot", "ice", "wet", "or") else "DEFAULT"
        if lw == "close":  # "close contact", but "the duct fails to close"
            near = prev in BE or prev in ("in", "very", "too", "so", "extremely") or nxt in ("quarters", "relationship", "relationships", "association", "attention", "to", "together", "contact", "contacts", "personal", "friend", "friends", "relative", "relatives", "proximity", "monitoring", "observation", "range", "follow-up")
            return "DEFAULT" if near and not told else "VERB"
        if lw == "upset":
            return "NOUN" if prev in ("gi", "stomach", "gastrointestinal", "digestive", "an") else "DEFAULT"
        return None

    def is_known(self, word: str) -> bool:
        if word in self.medical or word.lower() in self.medical or word in self.golds or word in self.silvers:
            return True
        if not word.replace("'", "").isalpha() or not word.isascii():
            return False
        return word == word.upper() and word.lower() in self.golds

    def lookup(self, word: str, ctx: tuple[str, str, bool] = ("", "", False)) -> str | None:
        ps = self.medical.get(word) or self.medical.get(word.lower())
        if ps:
            return ps
        if word == word.upper() and word not in self.golds:
            word = word.lower()
        ps = self.golds.get(word)
        if ps is None:
            ps = self.silvers.get(word)
        if isinstance(ps, dict):
            ps = self._choose(word, ps, *ctx)
        return ps

    def _s(self, stem: str | None) -> str | None:
        if not stem:
            return None
        if stem[-1] in "ptkfθ":
            return stem + "s"
        if stem[-1] in "szʃʒʧʤ":
            return stem + ("ɪ" if self.british else "ᵻ") + "z"
        return stem + "z"

    def _ed(self, stem: str | None) -> str | None:
        if not stem:
            return None
        if stem[-1] in "pkfθʃsʧ":
            return stem + "t"
        if stem[-1] == "d":
            return stem + ("ɪ" if self.british else "ᵻ") + "d"
        if stem[-1] != "t":
            return stem + "d"
        if self.british or len(stem) < 2:
            return stem + "ɪd"
        if stem[-2] in US_TAUS:
            return stem[:-1] + "ɾᵻd"
        return stem + "ᵻd"

    def _ing(self, stem: str | None) -> str | None:
        if not stem:
            return None
        if not self.british and len(stem) > 1 and stem[-1] == "t" and stem[-2] in US_TAUS:
            return stem[:-1] + "ɾɪŋ"
        return stem + "ɪŋ"

    def word(self, word: str, ctx: tuple[str, str, bool] = ("", "", False)) -> str | None:
        """A plain word from the lexicons, or built from a known word and an ending."""
        if self.is_known(word):
            ps = self.lookup(word, ctx)
            if ps:
                return ps
        if word.endswith("s'") and self.is_known(word[:-2] + "'s"):
            return self.lookup(word[:-2] + "'s", ctx)
        # -s
        stem = None
        if len(word) > 2 and word.endswith("s") and not word.endswith("ss") and self.is_known(word[:-1]):
            stem = word[:-1]
        elif (word.endswith("'s") or (len(word) > 4 and word.endswith("es"))) and self.is_known(word[:-2]):
            stem = word[:-2]
        elif len(word) > 4 and word.endswith("ies") and self.is_known(word[:-3] + "y"):
            stem = word[:-3] + "y"
        if stem:
            return self._s(self.lookup(stem, ctx))
        # -ed
        if word.endswith("d") and not word.endswith("dd") and self.is_known(word[:-1]):
            return self._ed(self.lookup(word[:-1], ctx))
        if word.endswith("ed") and not word.endswith("eed") and self.is_known(word[:-2]):
            return self._ed(self.lookup(word[:-2], ctx))
        # -ing
        if word.endswith("ing"):
            for stem in (word[:-3], word[:-3] + "e"):
                if len(stem) > 1 and self.is_known(stem):
                    return self._ing(self.lookup(stem, ctx))
            if re.search(r"([bcdgklmnprstvxz])\1ing$|cking$", word) and self.is_known(word[:-4]):
                return self._ing(self.lookup(word[:-4], ctx))
        return None

    def compound(self, word: str) -> str | None:
        """A known word with a common beginning in front: "hypercalcemia", "postgastrectomy"."""
        lower = word.lower()
        for prefix, sound in PREFIXES:
            rest = lower[len(prefix):]
            if lower.startswith(prefix) and len(rest) >= 5 and rest not in NOT_A_WORD:
                ps = self.word(rest) or (self.compound(rest) if len(rest) >= 8 else None)
                if ps and PRIMARY in ps:
                    return sound + ps
        return None

    def _guess(self, word: str) -> str:
        if word not in self.guessed:
            self.guessed[word] = self.fallback(word) if self.fallback else ""
        return self.guessed[word]

    def _letters(self, word: str) -> str:
        self.spelled.add(word)
        return self.spell(word) or ""

    def _shorthand(self, word: str, ctx: tuple[str, str, bool]) -> str | None:
        """Acronyms and lab shorthand: said as a word if listed, otherwise letter by letter."""
        if word in self.medical:
            return self.medical[word]
        if word in self.spoken_acronyms:
            return self.word(word.lower(), ctx) or self._guess(word.lower())
        plural = re.fullmatch(r"([a-z]{0,2}[A-Z]{2,})s", word)
        if plural:
            return self._s(self._shorthand(plural.group(1), ctx))
        if word in self.letter_acronyms:
            return self._letters(word)
        # mnemonics and emphasis are written in capitals too: "MUDPILES", "WITHOUT", "ExudaTes"
        if len(word) >= 4 and (word.isupper() or not _NAME.match(word)) and not re.search(r"[a-z]{3}[A-Z]{2}|[A-Z]{2}[a-z]{3}", word):
            if self.is_known(word.lower()):
                ps = self.lookup(word.lower(), ctx)
                if ps:
                    return ps
        if word.isupper():
            return self._letters(word)
        # an acronym with an ending, as in ATPase or GABAergic
        tailed = re.fullmatch(r"([A-Z]{2,})([a-z]{3,})", word)
        if tailed:
            tail = self.word(tailed.group(2), ctx)
            if tail:
                return self._shorthand(tailed.group(1), ctx) + " " + tail
        if any(c.isupper() for c in word[1:]) and not _NAME.match(word):
            return self._mixed(word, ctx) or self._letters(word)
        return None

    def _mixed(self, word: str, ctx: tuple[str, str, bool]) -> str | None:
        """Capitals inside a longer word. Cards write memory aids that way ("HYPERcalcemia",
        "ENDomethacin", "cyTWOsol") and glue shorthand to words ("IkappaB", "ERpositive"):
        those are said as words, not letter by letter. None for real shorthand (IgG, hCG, PaCO)."""
        lower = word.lower()
        if len(word) >= 5:
            ps = self.word(lower, ctx) or self.compound(lower)
            if ps:
                return ps
        # runs of capitals and of small letters, a capitalised word counting as one run
        runs = re.findall(r"[A-Z][a-z]{2,}|[A-Z]+|[a-z]+", word)
        words = [r for r in runs if not r.isupper()]
        if words and all(len(r) > 2 and self.word(r.lower()) for r in words):
            said = [self.spell(r) if r.isupper() else self.word(r.lower(), ctx) for r in runs]
            return " ".join(s for s in said if s)
        small = sum(c.islower() for c in word)
        if len(word) >= 6 and small >= 4 and small >= len(word) - small and re.search(r"[aeiouy]", lower):
            return self._guess(lower)
        return None

    def _letter_a(self, word: str, prev: str | None, nxt: str | None) -> bool:
        """Whether a lone "a" names something: "the a wave" of the venous pulse, "A band", "A site"."""
        later = self._around[1]
        if word == "a":
            if nxt in ("and", "or") and len(later) > 2 and later[1] in ("v", "c", "x") and later[2] in ("wave", "waves"):
                return True  # "a and v waves"
            return nxt in ("wave", "waves") and (prev or "").lower() in A_WAVE_AFTER
        return nxt in ("band", "bands", "fiber", "fibers") or (nxt == "site" and len(later) == 1)

    def sound(self, text: str, glued: bool, ctx: tuple[str, str, bool], future_vowel: bool | None) -> str:
        """Phonemes of one run of letters. `glued` means it touches a digit, as "CD" in CD4."""
        word = unicodedata.normalize("NFKC", text).replace("’", "'")
        lower = word.lower()
        prev, nxt, at_end = ctx
        exact = self.medical.get(word)
        if exact:
            return exact
        # a name with 's is the name plus the ending: "DiGeorge's", "Crohn's", "McArdle's"
        if lower.endswith("'s") and len(word) > 4 and not self.is_known(word) and not self.is_known(lower):
            return self._s(self.sound(word[:-2], glued, ctx, future_vowel)) or ""
        # the little words whose sound depends on what follows
        # (but the "a" of C3a or factor Xa is the letter, not the little word)
        if not glued and (word == "a" or (word == "A" and not prev and nxt and nxt.islower() and nxt not in ("minus", "plus"))):
            if self._letter_a(word, prev, nxt):
                return self.spell("A")
            return "ɐ"
        if lower == "an" and word != "AN":
            return "ɐn"
        if word in ("to", "To"):
            return {None: self.golds["to"], False: "tə", True: "tʊ"}[future_vowel]
        if word in ("the", "The"):
            return "ði" if future_vowel else "ðə"
        if lower == "lead" and nxt in LEAD_THE_METAL:
            return "lˈɛd"
        if len(word) == 1:
            return (self.golds.get(word) if word.islower() and not glued else None) or self.spell(word) or ""
        short = self._shorthand(word, ctx)
        if short is not None:
            return short
        if glued and len(word) <= 3 and not self.is_known(lower):
            return self._letters(word)
        # ordinary words
        stress = None if word == lower else 0.5
        ps = self.word(word, ctx)
        if ps is None and word != lower:
            ps = self.word(lower, ctx)
        if ps is not None:
            return apply_stress(ps, stress) or ""
        if len(word) <= 4 and not re.search(r"[aeiouyAEIOUY]", word):
            return self._letters(word)  # shorthand with no vowel can only be letters: "bp", "kg"
        return self.compound(word) or self._guess(word)

    # A whole text
    ####################################################################

    def phonemes(self, text: str) -> str:
        tokens = _TOKEN.findall(text.replace("‘", "'"))
        kinds = ["word" if t[0].isalpha() else "number" if t[0].isdigit() else "space" if t.isspace() else "other" for t in tokens]
        words = [(i, t.lower()) for i, (t, k) in enumerate(zip(tokens, kinds)) if k == "word"]
        before = {i: words[n - 1][1] if n else "" for n, (i, _) in enumerate(words)}
        after = {i: words[n + 1][1] if n + 1 < len(words) else "" for n, (i, _) in enumerate(words)}
        # the words of each sentence, for the few words whose sound depends on more than a neighbour
        sentence, sentences, place = 0, [[]], {}
        for i, (t, k) in enumerate(zip(tokens, kinds)):
            if k == "other" and t in ".?!()":
                sentence += 1
                sentences.append([])
            elif k == "word":
                place[i] = (sentence, len(sentences[sentence]))
                sentences[sentence].append(t.lower())

        out = [""] * len(tokens)
        future_vowel: bool | None = None  # whether the next sound is a vowel; None at a pause
        for i in range(len(tokens) - 1, -1, -1):
            token, kind = tokens[i], kinds[i]
            if kind == "space":
                out[i] = " "
                continue
            if kind == "other":
                if token in KEEP_PUNCTUATION:
                    out[i] = token
                    if token in ENDS_PHRASE:
                        future_vowel = None
                elif token in "-–/_+*=":
                    out[i] = " "
                continue
            if kind == "number":
                named = i > 0 and kinds[i - 1] == "word" and token.isdigit()
                ps = " ".join(self.word(w) or "" for w in (name_number_words(token) if named else number_words(token)))
            else:
                nxt_i = next((j for j in range(i + 1, len(tokens)) if kinds[j] != "space"), None)
                prev_i = next((j for j in range(i - 1, -1, -1) if kinds[j] != "space"), None)
                # a pause follows at the end of the text and before punctuation
                at_end = nxt_i is None or (kinds[nxt_i] == "other" and tokens[nxt_i] in ENDS_PHRASE)
                starts = prev_i is None or (kinds[prev_i] == "other" and tokens[prev_i] in ENDS_PHRASE)
                prev = "" if starts else before[i]
                glued = (i > 0 and kinds[i - 1] == "number") or (i + 1 < len(tokens) and kinds[i + 1] == "number")
                if len(token) == 1 and not glued:
                    # a lone letter joined to a name is that letter: the "a" of "A-a gradient", "Lp(a)"
                    before_, after_ = tokens[i - 1] if i else " ", tokens[i + 1] if i + 1 < len(tokens) else " "
                    glued = (
                        (before_ == "-" and i >= 2 and kinds[i - 2] in ("word", "number"))
                        or (after_ == "-" and i + 2 < len(tokens) and kinds[i + 2] == "word" and len(tokens[i + 2]) == 1)
                        or (before_ == "(" and after_ == ")" and i >= 2 and kinds[i - 2] in ("word", "number"))
                    )
                sentence, n = place[i]
                self._around = (tuple(sentences[sentence][:n]), tuple(sentences[sentence][n + 1:]))
                ps = _latin_ae(token, _clear_ending(self.sound(token, glued, (prev, after[i], at_end), future_vowel)))
            # words and numbers written together ("CD4", "B12") are still separate sounds
            if i + 1 < len(tokens) and kinds[i + 1] in ("word", "number"):
                ps += " "
            out[i] = ps
            first = next((c for c in ps if c in VOWELS or c in CONSONANTS), None)
            if first is not None:
                future_vowel = first in VOWELS
        joined = "".join(out)
        joined = re.sub(r"\s+", " ", joined)
        return re.sub(r"\s+([,.;:!?…)])", r"\1", joined).strip()


def espeak_fallback(british: bool = False) -> Callable[[str], str]:
    """The spelling-based guess, converted to the voice's own phoneme set (as Misaki does)."""
    import phonemizer

    backend = phonemizer.backend.EspeakBackend(
        language="en-gb" if british else "en-us", preserve_punctuation=True, with_stress=True, tie="^"
    )
    swaps = sorted({
        "ʔˌn̩": "tn", "ʔn̩": "tn", "ʔn": "tn", "ʔ": "t", "a^ɪ": "I", "a^ʊ": "W", "d^ʒ": "ʤ", "e^ɪ": "A",
        "e": "A", "t^ʃ": "ʧ", "ɔ^ɪ": "Y", "ə^l": "ᵊl", "ʲo": "jo", "ʲə": "jə", "ʲ": "", "ɚ": "əɹ", "r": "ɹ",
        "x": "k", "ç": "k", "ɐ": "ə", "ɬ": "l", "̃": "",
    }.items(), key=lambda kv: -len(kv[0]))

    def guess(word: str) -> str:
        found = backend.phonemize([word])
        ps = found[0].strip() if found else ""
        for old, new in swaps:
            ps = ps.replace(old, new)
        ps = re.sub(r"(\S)̩", r"ᵊ\1", ps).replace("̩", "")
        if british:
            ps = ps.replace("e^ə", "ɛː").replace("iə", "ɪə").replace("ə^ʊ", "Q")
        else:
            ps = ps.replace("o^ʊ", "O").replace("ɜːɹ", "ɜɹ").replace("ɜː", "ɜɹ").replace("ɪə", "iə").replace("ː", "")
        return ps.replace("o", "ɔ").replace("^", "")

    return guess
