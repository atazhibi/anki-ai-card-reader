"""From card text to an audio file on disk, with the audio cached. No Anki imports here.

The words are first put into spoken form by the rules in text.py and the user's own
pronunciation fixes, then spoken by the voice on this Mac (local_tts.py). Each spoken
sentence is kept as one small audio file in the add-on's user_files/audio folder.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass

from . import encode, local_tts, text as T


@dataclass(frozen=True)
class Settings:
    voice: str        # one of local_tts.VOICES
    voice_model: str  # names the model and the pronunciation rules; part of the cache key
    blank_word: str
    answer_whole_sentence: bool
    max_chars: int
    max_cache_mb: int


@dataclass(frozen=True)
class Lines:
    """What a card says. `question` may carry hidden-answer marks; `answer` is used only
    when the question has none (front/back cards)."""

    question: str
    answer: str = ""
    extra: str = ""
    # The card's hidden answers are revealed one at a time by clicking (AnKing's "One by one")
    one_by_one: bool = False


_SHORT = re.compile(r"[^,.;:!?()]{1,60}[.!?]?")  # one short phrase, no pauses inside


# Text whose sound was corrected after audio for it may already have been made (the letter in
# C3a, numbers inside names, chemical symbols, ...): it gets a new name, so it is made again,
# while everything else is reused. Add a pattern (and raise "r2" above) with each such fix.
_RESOUNDED = re.compile(
    r"\d[a]\b|\b[Aa]-[A-Za-z]\b|\([Aa]\)|\bA\d|[A-Za-z]\d{3,}|\b[a-z]{1,2}[A-Z]{2,}s\b|kappa B|"
    r"\b(?:Ca|Na|Fe|Mg|Cl|Cu|Zn|Hg|Pb|Vd|Kd|Ki|Ka|Td|Gi|Pa|Cas|Ras|RAS|Fas|Wnt|WNT|Abl|ABL|snRNPs?)\b"
)


# Names, organisms and drugs whose pronunciation was corrected later ("r3").
_RESOUNDED3 = re.compile(
    r"\b(?:"
    r"acetylcholine|aerogenes|alanine|amitriptyline|angiosarcoma|angiosarcomas|anisakis|ankihub|anking|apob|apoe|asteroides|auris|bacteroides|barr[eé]|benedikt|benzoate|brasiliensis|bronchophony|bruch|brugia|calbindin|calv[eé]|chagas|chlorpromazine|churg|chvostek|circulares|colles|cordis|crcl|dehydrocholesterol|dehydroepiandrosterone|digeorge|dnase|dupuytren|enac|enacs|enterica|equi|etoh|fasciola|fasl|flexner|flexneri|fumigatus|fungoides|galeazzi|gattii|genitalium|gingko|gln|gonadotropin|gonadotropins|guillain|hct|hepb|hering|homan|hominis|horsfall|hymenolepis|hyoscyamine|isoleucine|israelii|kansasii|katg|kernig|ketamine|killian|kreb|l[oö]fgren|leucine|lisfranc|loa|loeffler|lown|m[oö]bius|m[uü]nchausen|malayi|maltophilia|mantoux|metoprolol|microti|monoamine|monocytogenes|monteggia|mutl|muts|nacl|pancoast|papanicolaou|pappenheimer|pentobarbital|perthes|pestis|pneumocystis|poiseuille|pseudoephedrine|reiter|rendu|rnase|sanger|scapularis|schick|sketchymicro|somatomedin|somatostatin|sonnei|stenotrophomonas|streptomyces|streptomycin|strongyloides|tamm|thyroxine|torchhes|trousseau|typhimurium|uhthoff|waldeyer|widal|willis|wintersteiner|wolffian|zidovudine"
    r"|"
    r"adenylyl|allylamine|bartonella|burnetii|cutibacterium|eaton|glitazone|immitis|labetalol|latum|levetiracetam|paratyphi|pioglitazone|rosiglitazone|tetani|thiazolidinedione|typhi"
    r")(?:'s|s)?\b",
    re.IGNORECASE,
)


# Words whose stress or ending depends on their role ("affect", "consists", "project"), chosen
# better since ("r4").
_RESOUNDED4 = re.compile(
    r"\b(?:"
    r"affect|aspirate|associate|associates|close|closer|complement|compress|compresses|conduct|consist|consists|contract|contracts|decrease|decreases|defects|degenerate|degenerates|diffuse|diffuses|extract|fragments|implants|increase|increases|initiate|initiates|inserts|live|misuse|object|objects|overflow|overload|overuse|permit|precipitate|presents|produce|progress|progresses|project|projects|recalls|regresses|replicate|replicates|reticulate|segments|separates|subjects|suspect|tear|tears|transform|upset|use|uses"
    r")\b",
    re.IGNORECASE,
)


# Abbreviations now said as words or in full ("r5"): LEMS, SIBO, VEGF, Arg, Uosm, ...
_RESOUNDED5 = re.compile(
    r"\b(?:LEMS|NAAT|SIBO|MESNA|CREB|GALT|IPEX|ADEM|ICAM|VCAM|NCAMs?|HDAC|PABA|AIRE|WAGR|DAPT|SIRS|GABAA|GABAB|"
    r"ATRA|AICA|MUDPILES|PACMAN|SHREK|VITAMINS|FOXP|COEIN|VEGF|apoB|apoE|erbB|microRNAs?|ExudaTes|deWinter|"
    r"Arg|Phe|Lys|Asp|Asn|Cys|Ile|Leu|Thr|Trp|Tyr|Glu|Gly|Ser|Ala|Val|Ku|[UPS]osm|Wellens?|Lugol|d'orange)\b"
)


# Words corrected after every word on the cards' fronts and backs was reviewed ("r6"): stress and
# vowels of medical words (nephropathy, axillary, lipase, trisomy), abbreviations now said as
# words (HOCM, FENa, SCFE), and words whose sound depends on their role (moderate, diffuse, tears).
_RESOUNDED6 = (
    re.compile(
    r"\b(?:abcess|alphalpha|amyotrophic|anastomoses|aneoplastic|angiopathy|ankylosis|antibacterial|antiporter|appendiceal|aqueous|avascular|axillary|"
    r"axoplasmic|azelaic|bases|biliverdin|biopsied|borborygmi|bowing|bronchiolar|bruit|caseating|cation|chancre|chancres|chancroid|chat|choroidal|cinulin|"
    r"cisterna|cisternae|cobalamin|conjunctivae|counterpressure|cuboidal|deamidated|diencephalic|diffused|diffuses|diffusing|dipyridamole|disodium|disomy|"
    r"dives|dorsi|dysuria|elek's|endograft|endplate|enterococci|eteplirsen|ethmoidal|exotoxic|fauces|fibrinolytic|filamentous|fractionated|fumarate|"
    r"gastropathy|glomerulonephropathy|hapten|hemianopsia|hemiblock|hemiblocks|hemifield|hemifields|hemin|hemosiderin|heterodimer|hordeolum|hyperpnea|"
    r"hypothermia|hypothermic|inter|isoform|isoforms|isograft|isoproterenol|isotretinoin|keratoses|lacunae|lacunar|laparoscopic|laryngospasm|laryngospasms|"
    r"ligase|lipase|lipoblast|lipodermatosclerosis|lived|livedo|lyase|mahi|metacarpal|metacarpus|metaplastic|metatarsal|metatarsus|microglia|microtubule|"
    r"microvilli|midaxillary|midshaft|missense|molluscum|monoblast|monoblasts|monosomy|multiforme|multiplied|musculoaponeurotic|musculocutaneous|myogenin|"
    r"nasolabial|necrobiosis|nematode|nephropathy|neuropore|neuropores|noncaseating|otologic|outpouching|palisading|papain|patent|peri|periappendiceal|"
    r"pericholecystic|phentermine|phonophobia|phospholipase|pierre|pii|pili|pipestem|plasmalogen|plasmalogens|pleiotropic|pointes|pretest|prion|propria|"
    r"pseudohermaphroditism|pseudopalisading|rapprochement|ribosomal|riskexposed|riskunexposed|robin|romana|sclerosing|sigmaover|slough|speculum|sternohyoid|"
    r"stonesdue|subungual|sucralfate|suprasternal|syringomyelia|thrombolysis|titratable|torsades|tours|transcobalamin|tretinoin|trisomy|ultrafilterable|"
    r"unfractionated|ungual|uricosuric|uricosurics|uropathy|vasodilatory|vertebrae|villi|virologic|vitiligo|who've|xray|moderate|diffuse|relapse|"
    r"precipitates|tears?|coordinates?|correlates?|ejaculate|degenerates|duplicates|aggregates|excises?|opiates?|approximates?|absent|permits|winds|object|"
    r"compresses|suspects|diagnoses|contrast|deliberate|mouth|augment|alternate|separate|foliate|articulates?)(?:'s|s|es)?\b",
        re.IGNORECASE,
    ),
    re.compile(
    r"\b(?:ACAT|ACOM|AComm|ADAMTS|APUD|ARFID|ARNI|ASCA|Acomm|BABL|BAK|BAX|BEAP|CAAT|CAM|CARBS|CASH'D|CAUTI|CCEL|CMAP|COMT|COP|CoV|CysLT|DICS|DOPAC|EHEC|EPEC|"
    r"ETEC|EVAR|FEN|FENa|FIB|FcepsilonR|FeNa|GAD|GAG|GEF|GNAS|HBIG|HFpEF|HFrEF|HIDA|HIF|HIPAA|HOCM|HOX|HSIL|HTIG|IGRA|KAL|Ke|LCAT|LOD|LSIL|MALTomas|MCAD|MEK|"
    r"MUTYH|MYCC|MYCL|MYCN|MyCZ|NAFLD|NAG|NAM|NAPQI|NEC|PALS|PAMP|PAPP|PAX|PCOM|PComm|PECAM|PEG|PEP|PEPCK|PEX|PIGA|PIP|PNET|Pcomm|PiG|SAM|SCFE|SERPINA|SHOX|"
    r"SIG|SMAS|SNP|SOD|SPEC'D|SPEP|SPPARTAS|SpeB|TAP|TATA|TREC|TRPV|TURP|Ts|UPEC|UPEP|URAT|VASc|VBAC|VEGFR|VIT|VZIG|YOP|YOPS|centiMorgans|eFAST|fMet|"
    r"gccgccRccAUGG|qSOFA|IS|BAD|CAN|LOT|SAD|NET|HAG|NOD|RAG|MAD|DAB|DIG|JET|CAP|ICE|RIB|DIP|FIT|GAP|CAR)s?\b"
    ),
    re.compile(
    r"\b(?:do|does|did)\b[^.?!()]*\bpresent\b|\b(?:in|very|too|so) close\b|\bclose (?:quarters|relationships?|association|attention)\b|\bA minus\b|"
    r"\b[A-Za-z]*[a-z]{3}[A-Z]{2}[A-Za-z]*\b|\b(?:CagA|VanA)\b|\b(?:HYPER|HYPO|EN|AB|AD|RE|IN|EX)[a-z]{5,}\b"
    ),
)


# Words ending in an "eye" sound whose ending was often swallowed (coli, villi, tetani), and
# the letter A read as the word "a" ("the a wave", "A band"): "r7".
_RESOUNDED7 = re.compile(
    r"(?i:\b(?:aegypti|bancrofti|borborygmi|burgdorferi|cerebelli|coccobacilli|coli|cryptococci|deerfly|dorsi|enterococci|equi|loci|malayi|mansoni|microti|"
    r"microvilli|nucleoli|palatini|peritonei|pili|tetani|tophi|tori|veli|villi|westermani)\b)|\ba (?:waves?|and v)\b|\bA (?:bands?|fibers?|site)\b"
)


# Readings that end in an "oh" sound with no full stop after it ("No", "vertigo", "ratio"): the
# voice clipped the last sound. They are now closed like a sentence when made: "r8".
# Words whose opening vowel or last "oy" was swallowed ("yorta", "toxid")
_RESOUNDED9 = re.compile(
    r"(?i)\b(?:aort\w*|aedes|iatrogenic\w*|iodoquinol|iodophors?|toxoids?|\w*corticosteroids?|choroid|\w+hyoid"
    r"|cricothyroid|rectosigmoid|stylomastoid|dermoids?|myxoid|sarcoid|cricoarytenoid|coronoid|cuboid|glenoid)\b"
)
_RESOUNDED10 = re.compile(r"(?i)\b(?!algae|vertebrae)[a-z]{3,}ae\b")  # pneumoniae now ends in "ay"
_RESOUNDED8 = re.compile(r"(?i)(?:\b\w*(?:[^aeiouw\W]o|[aeiu]o|ow|oe|eau)|\bO)[\s*\"')\]]*$")


_STORED = re.compile(r"^[0-9a-f]{64}\.(?:m4a|wav)$")


def _hash(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


class Pipeline:
    def __init__(self, folder: str) -> None:
        self.folder = folder
        self.audio_dir = os.path.join(folder, "audio")
        os.makedirs(self.audio_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._busy: dict[str, threading.Lock] = {}
        self.local = local_tts.Engine(os.path.join(folder, "local"))
        # Bulk work (phone audio) runs on extra voices so reviewing never waits behind it
        self._extra: list[local_tts.Engine] = []
        self._reviewing = 0
        # The user's own fixes for the local voice: word -> how to say it (Tools > StepSpeak)
        self._words_path = os.path.join(folder, "pronunciations.json")
        self._words: dict[str, str] = {}
        self._words_read = -1.0

    def _one_at_a_time(self, key: str) -> threading.Lock:
        """A lock per piece of work, so the same sentence is never made twice at once."""
        with self._lock:
            if len(self._busy) > 500:
                self._busy = {k: v for k, v in self._busy.items() if v.locked()}
            return self._busy.setdefault(key, threading.Lock())

    def user_words(self) -> dict[str, str]:
        try:
            changed = os.path.getmtime(self._words_path)
        except OSError:
            return {}
        if changed != self._words_read:
            try:
                with open(self._words_path, encoding="utf-8") as f:
                    loaded = json.load(f)
                self._words = {str(k): str(v) for k, v in loaded.items() if k and v}
            except (OSError, ValueError, AttributeError):
                self._words = {}
            self._words_read = changed
        return self._words

    def set_user_word(self, word: str, say: str | None) -> None:
        """Remembers how a word should be said by the local voice; None forgets it."""
        words = {k: v for k, v in self.user_words().items() if k.lower() != word.lower()}
        if say:
            words[word] = say
        with open(self._words_path, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(words.items(), key=lambda kv: kv[0].lower())), f, ensure_ascii=False, indent=1)
        self._words_read = -1.0

    # Wording
    ####################################################################

    def speakable(self, s: Settings, text: str) -> str:
        """The text as it is said: symbols, units and shorthand in words, with the user's
        own pronunciation fixes applied. Hidden-answer marks are kept."""
        return T.say_as(T.plain_speakable(T.shorten(text, s.max_chars)), self.user_words())

    # Speaking
    ####################################################################

    def audio_path(self, s: Settings, spoken: str) -> str:
        """Where the audio for this exact sentence and voice is (or would be) kept."""
        # Short phrases are now checked for garbled audio when made (see local_worker.say), so
        # theirs is made afresh; everything else keeps the key it always had and is reused.
        made = "checked" if _SHORT.fullmatch(spoken.strip()) else ""
        if _RESOUNDED.search(spoken):
            made += "+r2"
        if _RESOUNDED3.search(spoken):
            made += "+r3"
        if _RESOUNDED4.search(spoken):
            made += "+r4"
        if _RESOUNDED5.search(spoken):
            made += "+r5"
        if any(p.search(spoken) for p in _RESOUNDED6):
            made += "+r6"
        if _RESOUNDED7.search(spoken):
            made += "+r7"
        if _RESOUNDED8.search(spoken):
            made += "+r8"
        if _RESOUNDED9.search(spoken):
            made += "+r9"
        if _RESOUNDED10.search(spoken):
            made += "+r10"
        h = _hash("local", s.voice_model, s.voice, made, spoken)
        return os.path.join(self.audio_dir, h[:2], h + ".m4a")

    def extra_voices(self) -> list[local_tts.Engine]:
        """The voices for bulk work, started on first use. stop_extra_voices() frees their memory."""
        with self._lock:
            if not self._extra:
                count, threads = local_tts.background_plan()
                self._extra = [
                    local_tts.Engine(self.local.folder, threads, f"worker-bulk{i}") for i in range(count)
                ]
            return list(self._extra)

    def stop_extra_voices(self) -> None:
        with self._lock:
            engines, self._extra = self._extra, []
        for engine in engines:
            engine.stop()

    def wait_for_review(self, longest: float = 20.0) -> None:
        """Bulk work pauses here while a card being reviewed is waiting for its audio."""
        end = time.time() + longest
        while self._reviewing > 0 and time.time() < end:
            time.sleep(0.05)

    def audio(self, s: Settings, spoken: str, engine: local_tts.Engine | None = None) -> str:
        """Path to an audio file of the sentence, from the cache or freshly made.
        `engine` is one of extra_voices() for bulk work; without it this is a review reading."""
        path = self.audio_path(s, spoken)
        with self._one_at_a_time(path):
            for existing in (path, path[:-4] + ".wav"):
                if os.path.exists(existing):
                    os.utime(existing)  # recently used files are kept longest
                    return existing
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp_wav = f"{path}.{threading.get_ident()}.wav"
            if engine is not None:
                self.wait_for_review()
                engine.speak_to(s.voice, spoken, tmp_wav)
            else:
                with self._lock:
                    self._reviewing += 1
                try:
                    self.local.speak_to(s.voice, spoken, tmp_wav)
                finally:
                    with self._lock:
                        self._reviewing -= 1
            return _compress(tmp_wav, path, encode.find_ffmpeg(self.local.folder))

    # A card side
    ####################################################################

    def spoken_text(self, s: Settings, lines: Lines, side: str) -> str:
        """The exact words for one side of a card: "question", "answer" or "extra"."""
        if side == "extra":
            return self.speakable(s, lines.extra)
        if side == "question":
            return T.question_text(self.speakable(s, lines.question), s.blank_word)
        if T.OPEN in lines.question:
            return T.answer_text(self.speakable(s, T.whole_words(lines.question)), s.answer_whole_sentence)
        return self.speakable(s, lines.answer)

    def read_revealed(self, s: Settings, lines: Lines, index: int, count: int, shown: str) -> str | None:
        """Audio for one hidden answer of a one-by-one card: the index-th of `count`.
        `shown` is the text the card displays for it, used if the count doesn't fit ours."""
        answers = T.MARKED.findall(self.speakable(s, T.whole_words(lines.question)))
        if len(answers) == count and 0 <= index < count:
            spoken = T.answer_text(answers[index], True)
        else:
            spoken = T.answer_text(self.speakable(s, shown), True)
        if not any(ch.isalnum() for ch in spoken):
            return None
        return self.audio(s, spoken)

    def prepare_reveals(self, s: Settings, lines: Lines) -> int:
        """Makes the audio for every hidden answer of a one-by-one card ahead of time, in the
        order they are revealed, so each is heard the moment it is clicked. Returns how many."""
        made = 0
        for answer in T.MARKED.findall(self.speakable(s, T.whole_words(lines.question))):
            spoken = T.answer_text(answer, True)
            if any(ch.isalnum() for ch in spoken):
                self.audio(s, spoken)
                made += 1
        return made

    def read(self, s: Settings, lines: Lines, side: str, engine: local_tts.Engine | None = None) -> str | None:
        """Path to the audio for one side of a card, or None if it has nothing to say."""
        spoken = self.spoken_text(s, lines, side)
        if not any(ch.isalnum() for ch in spoken):
            return None
        return self.audio(s, spoken, engine)

    # Housekeeping
    ####################################################################

    def readings_of(self, s: Settings, lines: Lines) -> set[str]:
        """The names (without ending) of every stored reading this card can use with these
        settings: its question, answer and Extra, and each hidden answer said on its own."""
        spoken = [self.spoken_text(s, lines, side) for side in ("question", "answer", "extra")]
        if T.OPEN in lines.question:
            spoken += [T.answer_text(a, True) for a in T.MARKED.findall(self.speakable(s, T.whole_words(lines.question)))]
        return {
            os.path.basename(self.audio_path(s, text))[:-4] for text in spoken if any(ch.isalnum() for ch in text)
        }

    def leftovers(self, current: set[str], younger_than: float = 3600.0) -> list[tuple[str, int]]:
        """Stored readings that no card uses any more, with their sizes: earlier versions of a
        reading (the wording or a pronunciation has changed since) and readings of cards that
        are suspended or gone. Files made in the last hour are left alone."""
        found = []
        newest = time.time() - younger_than
        for root, _, names in os.walk(self.audio_dir):
            for name in names:
                if not _STORED.match(name) or name[:-4] in current:
                    continue
                p = os.path.join(root, name)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if st.st_mtime < newest:
                    found.append((p, st.st_size))
        return found

    def trim(self, max_mb: int) -> None:
        """Deletes the least recently played audio once the cache is over its size limit."""
        files = []
        for root, _, names in os.walk(self.audio_dir):
            for name in names:
                p = os.path.join(root, name)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                files.append((st.st_mtime, st.st_size, p))
        total = sum(size for _, size, _ in files)
        limit = max_mb * 1024 * 1024
        for _, size, p in sorted(files):
            if total <= limit * 0.9:
                break
            try:
                os.remove(p)
                total -= size
            except OSError:
                pass

    def size_mb(self) -> float:
        return sum(
            os.path.getsize(os.path.join(root, n)) for root, _, names in os.walk(self.audio_dir) for n in names
        ) / (1024 * 1024)


def _compress(wav_path: str, m4a_path: str, ffmpeg: str | None = None) -> str:
    """Converts the WAV to a small AAC file (about 8x smaller).
    If that isn't possible the WAV is kept instead. Returns the path of the file kept."""
    tmp = m4a_path + f".{threading.get_ident()}.tmp.m4a"
    try:
        encode.to_aac(wav_path, tmp, 64000, ffmpeg, timeout=30)
        os.replace(tmp, m4a_path)
        os.remove(wav_path)
        return m4a_path
    except (OSError, subprocess.SubprocessError):
        if os.path.exists(tmp):
            os.remove(tmp)
        kept = m4a_path[:-4] + ".wav"
        os.replace(wav_path, kept)
        return kept
