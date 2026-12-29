"""Hooks the reader into Anki's review screen."""

from __future__ import annotations

import atexit
import functools
import os
import sys
import time
import traceback
import urllib.parse
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

from anki.cards import Card
from anki.consts import MODEL_CLOZE
from anki.sound import SoundOrVideoTag, TTSTag
from aqt import gui_hooks, mw
from aqt.qt import QAction, QDialog, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QVBoxLayout, qconnect
from aqt.sound import av_player
from aqt import utils as _utils
from aqt.progress import ProgressDialog
from aqt.utils import showText


def _window() -> Any:
    """The window a message belongs to. Never Anki's short-lived "Processing…" window: it is destroyed
    half a second after a background step ends, and a question still open on it then takes Anki down."""
    try:
        active = mw.app.activeWindow()
    except Exception:
        active = None
    return mw if active is None or isinstance(active, ProgressDialog) or not active.isVisible() else active


def askUser(text: str, **more: Any) -> bool:
    more.setdefault("parent", _window())
    return _utils.askUser(text, **more)


def showInfo(text: str, **more: Any) -> Any:
    more.setdefault("parent", _window())
    return _utils.showInfo(text, **more)


def tooltip(text: str, **more: Any) -> None:
    more.setdefault("parent", _window())
    _utils.tooltip(text, **more)

from . import local_tts, phone, text as T
from .local_tts import LocalError
from .pipeline import Lines, Pipeline, Settings

ADDON = __name__.split(".")[0]
FOLDER = os.path.join(os.path.dirname(__file__), "user_files")
HERE = "this Mac" if sys.platform == "darwin" else "this computer"  # for messages

pipeline = Pipeline(FOLDER)
workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ai_card_reader")

ERROR_LOG = os.path.join(FOLDER, "errors.log")


def note_problem(where: str) -> None:
    """Writes the error being handled to the log and tells the user once in a while. Anki would
    otherwise show its "encountered a problem" box, which says nothing about what happened."""
    global last_error
    details = traceback.format_exc()
    try:
        if os.path.exists(ERROR_LOG) and os.path.getsize(ERROR_LOG) > 300_000:
            os.remove(ERROR_LOG)
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')}  {where}\n{details}")
    except OSError:
        pass
    print("StepSpeak:", where, details)
    message = "StepSpeak ran into a problem and carried on. Details: Tools > StepSpeak > Show error log."
    if message != last_error[0] or time.time() - last_error[1] > 600:
        last_error = (message, time.time())
        try:
            tooltip(message, period=6000)
        except Exception:
            pass


def safely(fn: Callable, fallback: Any = None) -> Callable:
    """The same function, except that an error is logged instead of reaching Anki."""

    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except Exception:
            note_problem(getattr(fn, "__name__", "an action"))
            return fallback(*args, **kwargs) if callable(fallback) else fallback

    return run


def show_error_log() -> None:
    try:
        with open(ERROR_LOG, encoding="utf-8") as f:
            text = f.read()[-6000:]
    except OSError:
        text = ""
    showText(text or "No problems have been recorded.", title="StepSpeak: error log", copyBtn=True)


# Work already asked for, so a prefetched side isn't requested twice
jobs: dict[tuple, Future] = {}
# Goes up whenever the card or side changes; audio that arrives for an older one is dropped
current = 0
last_error: tuple[str, float] = ("", 0.0)
voice_missing_told = False

VOICE_VERSION = local_tts.voice_version()
def config() -> dict[str, Any]:
    return mw.addonManager.getConfig(ADDON) or {}


def can_speak(s: Settings | None = None) -> bool:
    """Whether the voice is installed on this Mac."""
    return pipeline.local.installed()


def settings(c: dict[str, Any]) -> Settings:
    return Settings(
        voice=str(c.get("local_voice", "")) or local_tts.DEFAULT_VOICE,
        voice_model=VOICE_VERSION,
        blank_word=str(c.get("blank_word", "blank")) or "blank",
        answer_whole_sentence=bool(c.get("answer_whole_sentence", False)),
        max_chars=int(c.get("max_chars", 1200)),
        max_cache_mb=int(c.get("max_cache_mb", 2000)),
    )


########################################################################
# From a card to the words on it
########################################################################


def lines_for(card: Card, c: dict[str, Any]) -> Lines | None:
    """What the card says, or None for a card with nothing to read (image occlusion)."""
    note = card.note()

    def field(names: list[str]) -> str:
        for name in names:
            if name in note and note[name].strip():
                return note[name]
        return ""

    question = field(c.get("question_fields", []))
    if not question:
        return None
    notetype = note.note_type()
    if notetype and notetype["type"] == MODEL_CLOZE and T.has_cloze(question):
        return Lines(
            question=T.html_to_text(T.mark_cloze(question, card.ord + 1)),
            extra=T.html_to_text(field(c.get("extra_fields", []))),
            one_by_one=bool(T.html_to_text(field(c.get("one_by_one_fields", ["One by one"])))),
        )
    return Lines(
        question=T.html_to_text(question).replace(T.OPEN, "").replace(T.CLOSE, ""),
        answer=T.html_to_text(field(c.get("answer_fields", []))),
        extra=T.html_to_text(field(c.get("extra_fields", []))),
    )


# Getting audio
########################################################################


def request(s: Settings, lines: Lines, side: str) -> Future:
    """Starts (or joins) the background work for one side of a card."""
    key = (s, lines, side)
    job = jobs.get(key)
    if job is None or (job.done() and job.exception() is not None):
        if len(jobs) > 300:
            for old in list(jobs)[:150]:
                del jobs[old]
        job = jobs[key] = workers.submit(work, s, lines, side)
    return job


def work(s: Settings, lines: Lines, side: str) -> str | None:
    if side == "reveals":
        pipeline.prepare_reveals(s, lines)
        return None
    return pipeline.read(s, lines, side)


def report(error: BaseException) -> None:
    global last_error
    message = str(error) if isinstance(error, LocalError) else f"StepSpeak: {error!r}"
    if message == last_error[0] and time.time() - last_error[1] < 600:
        return  # don't repeat the same message on every card
    last_error = (message, time.time())
    tooltip(message, period=6000)


# Called with (card id, side, audio path) whenever a reading is played in review
on_reading: list[Callable[[int, str, str], None]] = []


def say(card: Card, side: str, replace: bool = False, then: Callable[[], None] | None = None) -> None:
    """Reads one side of the card as soon as its audio is ready."""
    global current, voice_missing_told
    current += 1
    mine = current
    c = config()
    s = settings(c)
    if not can_speak(s):
        if not voice_missing_told:
            voice_missing_told = True
            tooltip("The voice isn't installed yet: Tools > StepSpeak > Install the voice.", period=7000)
        return
    lines = lines_for(card, c)
    if lines is None:
        return
    if side == "answer" and revealing is not None and revealing.card_id == card.id and revealing.count:
        return  # its answers are said one at a time, as each is revealed
    card_id = card.id

    def ready(job: Future) -> None:
        if mine != current or mw.state != "review":
            return
        if job.exception() is not None:
            report(job.exception())
            return
        path = job.result()
        if path:
            for listener in on_reading:
                listener(card_id, side, path)
            tag = SoundOrVideoTag(filename=path)
            if replace:
                av_player.play_tags([tag])
            else:
                # after the card's own audio, if it has any
                av_player.append_tags([tag])
        if then:
            then()

    request(s, lines, side).add_done_callback(lambda job: mw.taskman.run_on_main(safely(lambda: ready(job))))


def prepare(card: Card, sides: tuple[str, ...], c: dict[str, Any]) -> None:
    """Gets audio ready ahead of time, quietly."""
    s = settings(c)
    if not can_speak(s):
        return
    lines = lines_for(card, c)
    if lines is None:
        return
    for side in sides:
        # a one-by-one card never says its whole answer: its hidden answers are said one at a time
        request(s, lines, "reveals" if side == "answer" and lines.one_by_one else side)


def prepare_upcoming(showing: Card, c: dict[str, Any]) -> None:
    count = int(c.get("prefetch_cards", 2))
    sides = tuple(
        side for side, wanted in (("question", "read_question"), ("answer", "read_answer")) if c.get(wanted, True)
    )
    if c.get("read_answer", True):
        prepare(showing, ("answer",), c)
    if count <= 0 or not sides:
        return
    try:
        queued = mw.col.sched.get_queued_cards(fetch_limit=count + 1)
        for entry in queued.cards:
            card = Card(mw.col, backend_card=entry.card)
            if card.id != showing.id:
                prepare(card, sides, c)
    except Exception as e:  # the queue is only a hint; never let it disturb a review
        print("StepSpeak: couldn't look ahead:", repr(e))


# Review screen
########################################################################


def on_question(card: Card) -> None:
    global revealing
    if revealing is not None:
        mw.reviewer.web.eval(STOP_WATCHING)
    revealing = None
    c = config()
    if not c.get("enabled", True):
        return
    if c.get("read_question", True):
        say(card, "question")
    prepare_upcoming(card, c)


def on_answer(card: Card) -> None:
    global revealing
    c = config()
    revealing = None
    if not c.get("enabled", True):
        return
    if c.get("read_answer", True):
        lines = lines_for(card, c)
        if lines is not None and lines.one_by_one:
            # the card may hide its answers until each is clicked: ask it before saying any
            revealing = Revealing(card.id)
            mw.reviewer.web.eval(WATCH_REVEALS)
            return
    say_answer(card, c)


def say_answer(card: Card, c: dict[str, Any]) -> None:
    extra = (lambda: say_extra(replace=False)) if c.get("read_extra_after_answer", False) else None
    if c.get("read_answer", True):
        say(card, "answer", then=extra)
    elif extra:
        extra()


# Cards whose answers are revealed one at a time
########################################################################

# Runs on the answer side. AnKing's template wraps each hidden answer in .cloze.one-by-one and
# keeps its words in a .cloze-hidden child until it is clicked (or N is pressed). This tells us
# whether the card does that and then each time an answer comes into view.
WATCH_REVEALS = """
(function () {
  // Watches the whole card rather than particular elements: Anki swaps the answer side in a
  // moment after this starts, and the question side marks its blanks "one-by-one" as well.
  if (window.__acrWatch) { try { window.__acrWatch.disconnect(); } catch (e) {} }
  clearTimeout(window.__acrTimer);
  var began = Date.now(), known = null, pending = false;
  function scan() {
    var els = Array.prototype.slice.call(document.querySelectorAll(".cloze.one-by-one"));
    var now = els.map(function (el) { return !!el.querySelector(".cloze-hidden"); });
    if (known === null || known.length !== now.length) {
      // the answer side is there once something is hidden
      if (now.indexOf(true) < 0) { return; }
      known = now;
      pycmd("acr:reveal:start:" + els.length + ":" + (Date.now() - began));
      return;
    }
    var said = false;
    for (var i = 0; i < now.length; i++) {
      if (known[i] && !now[i]) {
        said = true;
        pycmd("acr:reveal:say:" + i + ":" + encodeURIComponent(els[i].innerText || ""));
      }
    }
    known = now;
    if (said && now.indexOf(true) < 0) { pycmd("acr:reveal:done"); }
  }
  window.__acrWatch = new MutationObserver(function () {
    if (pending) { return; }
    pending = true;
    setTimeout(function () { pending = false; scan(); }, 0);
  });
  window.__acrWatch.observe(document.body, { childList: true, subtree: true });
  scan();
  // nothing hidden after all this time: the card shows its whole answer, so read it
  window.__acrTimer = setTimeout(function () { if (known === null) { pycmd("acr:reveal:none"); } }, 4000);
})();
"""

STOP_WATCHING = """
(function () {
  if (window.__acrWatch) { try { window.__acrWatch.disconnect(); } catch (e) {} window.__acrWatch = null; }
  clearTimeout(window.__acrTimer);
})();
"""


class Revealing:
    """The one-by-one card on screen: how many hidden answers it has and which were revealed."""

    def __init__(self, card_id: int) -> None:
        self.card_id = card_id
        self.count = 0
        self.revealed: list[tuple[int, str]] = []
        self.last = 0.0  # when the latest answer was revealed


revealing: Revealing | None = None


REVEAL_LOG = os.path.join(FOLDER, "reveals.log")


def note_reveal(card_id: int, kind: str, rest: str) -> None:
    """A short record of what one-by-one cards reported, to look at if the reading misbehaves."""
    try:
        if os.path.exists(REVEAL_LOG) and os.path.getsize(REVEAL_LOG) > 100_000:
            os.remove(REVEAL_LOG)
        with open(REVEAL_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%m-%d %H:%M:%S')} card {card_id} {kind} {rest[:40]}\n")
    except OSError:
        pass


def on_js_message(handled: tuple[bool, Any], message: str, context: Any) -> tuple[bool, Any]:
    if not message.startswith("acr:reveal:"):
        return handled
    card = mw.reviewer.card
    if revealing is None or mw.state != "review" or card is None or card.id != revealing.card_id:
        return (True, None)
    c = config()
    kind, _, rest = message[len("acr:reveal:"):].partition(":")
    note_reveal(card.id, kind, rest)
    if kind == "none":  # an ordinary card after all
        say_answer(card, c)
    elif kind == "start":
        revealing.count = int(rest.partition(":")[0] or 0)
    elif kind == "say":
        number, _, shown = rest.partition(":")
        shown = urllib.parse.unquote(shown)
        # several at once (the "reveal all" key): read them in turn instead of cutting each other off
        together = time.time() - revealing.last < 0.3
        revealing.last = time.time()
        revealing.revealed.append((int(number), shown))
        say_revealed(card, int(number), shown, replace=not together)
    elif kind == "done" and c.get("read_extra_after_answer", False):
        say_extra(replace=False)
    return (True, None)


def say_revealed(card: Card, index: int, shown: str, replace: bool = True) -> None:
    """Reads the hidden answer that was just clicked into view."""
    global current
    if replace:
        current += 1
    mine = current
    c = config()
    s = settings(c)
    lines = lines_for(card, c)
    if lines is None or revealing is None or not can_speak(s):
        return
    count = revealing.count

    def ready(job: Future) -> None:
        if mine != current or mw.state != "review":
            return
        if job.exception() is not None:
            report(job.exception())
        elif job.result():
            tag = SoundOrVideoTag(filename=job.result())
            (av_player.play_tags if replace else av_player.append_tags)([tag])

    job = workers.submit(pipeline.read_revealed, s, lines, index, count, shown)
    job.add_done_callback(lambda job: mw.taskman.run_on_main(safely(lambda: ready(job))))


def say_extra(replace: bool = True) -> None:
    card = mw.reviewer.card
    if mw.state == "review" and card:
        say(card, "extra", replace=replace)


def on_replay(web: Any, card: Card, question_side: bool) -> None:
    """Anki's own replay key (R) also replays the reading."""
    if not config().get("enabled", True) or mw.state != "review":
        return
    if not question_side and revealing is not None and revealing.card_id == card.id and revealing.count:
        if revealing.revealed:  # only what has been revealed so far, never the rest
            say_revealed(card, *revealing.revealed[-1], replace=False)
        return
    say(card, "question" if question_side else "answer")


def on_leave_review() -> None:
    global current, revealing
    current += 1
    revealing = None
    av_player.stop_and_clear_queue()


def is_phone_file(tag: Any) -> bool:
    """The card's audio file for the phone: our own reading, saved in the card."""
    return isinstance(tag, SoundOrVideoTag) and os.path.basename(tag.filename).startswith(phone.PREFIX)


def is_card_reading(tag: Any) -> bool:
    """A card's own text-to-speech, or its audio file for the phone: both say what we say."""
    return isinstance(tag, TTSTag) or is_phone_file(tag)


anki_play_tags = av_player.play_tags


def play_tags(tags: list) -> None:
    """While we read the cards, the card's other readings stay quiet so nothing is said twice.
    With reading switched off, the phone's audio files stay quiet too: they are our own voice,
    and Anki would otherwise play them like any sound on the card."""
    try:
        if not config().get("enabled", True):
            tags = [tag for tag in tags if not is_phone_file(tag)]
        elif mw.state == "review" and can_speak(settings(config())):
            tags = [tag for tag in tags if not is_card_reading(tag)]
    except Exception as e:
        print("StepSpeak: couldn't filter the card's audio:", repr(e))
    anki_play_tags(tags)


av_player.play_tags = play_tags


def set_enabled(on: bool) -> None:
    global current
    c = config()
    c["enabled"] = on
    mw.addonManager.writeConfig(ADDON, c)
    toggle_action.setChecked(on)
    if not on:
        current += 1
        av_player.stop_and_clear_queue()
    elif mw.state == "review" and mw.reviewer.card:
        if mw.reviewer.state == "question":
            say(mw.reviewer.card, "question", replace=True)
        else:
            on_answer(mw.reviewer.card)  # a one-by-one card waits for its reveals here too
    tooltip("Reading cards aloud: " + ("on" if on else "off"))


def add_shortcuts(state: str, shortcuts: list[tuple[str, Callable]]) -> None:
    if state != "review":
        return
    c = config()
    if c.get("extra_shortcut"):
        shortcuts.append((c["extra_shortcut"], say_extra))
    if c.get("toggle_shortcut"):
        shortcuts.append((c["toggle_shortcut"], lambda: set_enabled(not config().get("enabled", True))))


# Playback speed
########################################################################

speed_changed = False
playing_ours = False


def reading_speed() -> float:
    return min(3.0, max(0.5, float(config().get("speed", 1.0))))


def apply_speed(speed: float) -> None:
    global speed_changed
    try:
        for player in av_player.players:
            if hasattr(player, "set_property"):  # Anki's mpv player
                player.set_property("speed", speed)
                speed_changed = speed != 1.0
    except Exception as e:
        print("StepSpeak: couldn't set the speed:", repr(e))


# A reading starts and ends right at its first and last sound. Anki's player opens the sound
# output when a file starts and closes it the moment the file ends, and wireless headphones
# are still waking up at the start and still holding the last fraction of a second at the
# end, so the first syllable or the end of the last word went missing. A little silence on
# both sides (seconds, as heard) keeps every word clear of the edges.
QUIET_BEFORE = 0.15
QUIET_AFTER = 0.6
quiet_added = False


def apply_quiet(on: bool, speed: float) -> None:
    global quiet_added
    if not on and not quiet_added:
        return
    # the player speeds the silence up along with the speech, so it is made that much longer
    wanted = (
        f"lavfi=[adelay={int(QUIET_BEFORE * speed * 1000)}:all=1,apad=pad_dur={QUIET_AFTER * speed:.2f}]" if on else ""
    )
    try:
        for player in av_player.players:
            if hasattr(player, "set_property"):  # Anki's mpv player
                player.set_property("af", wanted)
                quiet_added = on
    except Exception as e:
        print("StepSpeak: couldn't pad the reading:", repr(e))


def set_speed(tag: Any) -> None:
    """Plays the readings at the chosen speed, with a little silence around them, and
    everything else as Anki always plays it."""
    global playing_ours
    playing_ours = isinstance(tag, SoundOrVideoTag) and tag.filename.startswith(pipeline.audio_dir)
    if playing_ours or speed_changed:
        apply_speed(reading_speed() if playing_ours else 1.0)
    apply_quiet(playing_ours, reading_speed())


########################################################################
# Menu
########################################################################

SAMPLE = Lines(
    question="t(9;22) → ↑ BCR-ABL tyrosine kinase activity in CML; treat with "
    f"{T.OPEN}imatinib{T.CLOSE}. Labs: Ca^2+ ↓, PaO2 < 60 mmHg, HbA1c 7.5%. CN VII palsy."
)


SPEEDS = [1.0, 1.2, 1.35, 1.5, 1.75, 2.0, 2.5]
def change(**values: Any) -> None:
    c = config()
    c.update(values)
    mw.addonManager.writeConfig(ADDON, c)
    on_config_changed(c)


def choose_speed(speed: float) -> None:
    change(speed=speed)
    if playing_ours:
        apply_speed(speed)
    tooltip(f"Reading speed: {speed:g}x")


def choose_voice(voice: str) -> None:
    c = config()
    if not pipeline.local.installed():
        refresh_menu()
        install_local_voice(then=lambda: choose_voice(voice))
        return
    change(local_voice=voice)
    if mw.state == "review" and mw.reviewer.card and c.get("enabled", True):
        say(mw.reviewer.card, "question" if mw.reviewer.state == "question" else "answer", replace=True)
    tooltip(f"Voice: {local_tts.voice_label(voice)}")


def install_local_voice(then: Callable[[], None] | None = None) -> None:
    """Downloads the voice (about 500 MB) in the background."""
    if pipeline.local.installed():
        tooltip("The voice is already installed.")
        return
    if not local_tts.supported():
        showInfo("StepSpeak's voice runs on Mac, Windows and Linux only for now, so it can't read cards on this computer yet.")
        return
    if not askUser(
        f"Install the voice for StepSpeak?\n\nIt runs on {HERE}, costs nothing and works offline. "
        "The download is about 500 MB and takes a few minutes; you can keep studying meanwhile."
    ):
        return

    def done(job: Future) -> None:
        if job.exception() is not None:
            error = job.exception()
            showInfo(str(error) if isinstance(error, LocalError) else f"Installing failed: {error!r}")
            return
        on_config_changed(config())
        tooltip("The voice is installed. Cards are now read aloud during review.")
        if then:
            then()

    tooltip("Installing the voice in the background…", period=5000)
    mw.taskman.run_in_background(
        lambda: local_tts.install(pipeline.local.folder, lambda step: mw.taskman.run_on_main(lambda: tooltip(step))), done
    )


def offer_local_voice(c: dict[str, Any]) -> None:
    """Once, on a Mac where the voice isn't installed yet: offers to install it."""
    if c.get("local_offered") or not local_tts.supported() or pipeline.local.installed():
        return
    if mw.col is None:  # no profile open yet; asked again when one opens
        return
    change(local_offered=True)
    mw.progress.single_shot(1500, install_local_voice)


def test_voice() -> None:
    s = settings(config())
    if not can_speak(s):
        showInfo("Install the voice first: Tools > StepSpeak > Install the voice.")
        return

    def run() -> tuple[str, str | None]:
        spoken = T.answer_text(pipeline.speakable(s, SAMPLE.question), whole_sentence=True)
        return spoken, pipeline.audio(s, spoken)

    def done(job: Future) -> None:
        if job.exception() is not None:
            error = job.exception()
            showInfo(str(error) if isinstance(error, LocalError) else f"Test failed: {error!r}")
            return
        spoken, path = job.result()
        av_player.play_tags([SoundOrVideoTag(filename=path)])
        showInfo(
            "The card text:\n\n" + T.answer_text(SAMPLE.question, True) + "\n\nis being read as:\n\n" + spoken
        )

    tooltip("Generating the sample…")
    mw.taskman.run_in_background(run, done)


def fix_pronunciation() -> None:
    """Lets the user teach the voice a word it says wrong."""
    s = settings(config())
    if not can_speak(s):
        showInfo("Install the voice first: Tools > StepSpeak > Install the voice.")
        return
    dialog = QDialog(mw)
    dialog.setWindowTitle("Fix a pronunciation")
    layout = QVBoxLayout(dialog)
    hint = QLabel(
        "Type the word the voice gets wrong, then spell how it should sound using plain lowercase "
        "syllables, for example  difficile  →  diff iss ill ee.  Listen, adjust, and save. "
        "The fix applies to every card, here and on your phone, the next time the card is read or prepared."
    )
    hint.setWordWrap(True)
    layout.addWidget(hint)
    word, say = QLineEdit(), QLineEdit()
    word.setPlaceholderText("the word as written on the card")
    say.setPlaceholderText("how it should sound")
    try:
        if mw.state == "review":
            word.setText(mw.reviewer.web.selectedText().strip()[:60])
    except Exception:
        pass
    for label, box in (("Word:", word), ("Say it like:", say)):
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        row.addWidget(box)
        layout.addLayout(row)
    status = QLabel("")
    status.setWordWrap(True)
    layout.addWidget(status)

    def show_saved() -> None:
        saved = {k.lower(): v for k, v in pipeline.user_words().items()}
        current = saved.get(word.text().strip().lower())
        if current and not say.text().strip():
            say.setText(current)
        status.setText(f"Saved fixes: {len(saved)}" + (f". This word is currently said like: {current}" if current else ""))

    def listen(text: str) -> None:
        text = T.plain_speakable(text.strip())
        if not text:
            return

        def done(job: Future) -> None:
            if job.exception() is not None:
                status.setText(str(job.exception()))
            else:
                av_player.play_tags([SoundOrVideoTag(filename=job.result())])

        mw.taskman.run_in_background(lambda: pipeline.audio(s, text), done)

    def save(forget: bool = False) -> None:
        if not word.text().strip() or (not forget and not say.text().strip()):
            status.setText("Fill in both boxes first.")
            return
        pipeline.set_user_word(word.text().strip(), None if forget else say.text().strip())
        jobs.clear()
        if forget:
            say.setText("")
        show_saved()
        tooltip("Removed." if forget else "Saved.")

    buttons = QHBoxLayout()
    for label, run in (
        ("Hear it now", lambda: listen(word.text())),
        ("Hear my version", lambda: listen(say.text())),
        ("Save", save),
        ("Remove this fix", lambda: save(forget=True)),
        ("Close", dialog.accept),
    ):
        button = QPushButton(label)
        button.setAutoDefault(False)
        qconnect(button.clicked, safely(lambda _checked=False, run=run: run()))
        buttons.addWidget(button)
    layout.addLayout(buttons)
    qconnect(word.editingFinished, safely(show_saved))
    show_saved()
    dialog.resize(560, dialog.sizeHint().height())
    dialog.show()
    fix_dialogs.append(dialog)  # keep it alive while it is open
    qconnect(dialog.finished, lambda _result: fix_dialogs.remove(dialog))


fix_dialogs: list[QDialog] = []


def on_config_changed(c: dict[str, Any]) -> None:
    global voice_missing_told
    voice_missing_told = False
    refresh_menu()
    if c.get("enabled", True):
        workers.submit(pipeline.local.warm_up)  # load the model before the first card
        offer_local_voice(c)
    mw.taskman.run_in_background(lambda: pipeline.trim(int(c.get("max_cache_mb", 2000))), lambda job: None)


def refresh_menu() -> None:
    c = config()
    toggle_action.setChecked(bool(c.get("enabled", True)))
    for speed, action in speed_actions.items():
        action.setChecked(abs(float(c.get("speed", 1.0)) - speed) < 0.01)
    chosen = str(c.get("local_voice", "")) or local_tts.DEFAULT_VOICE
    for voice, action in voice_actions.items():
        action.setChecked(voice == chosen)
    install_action.setVisible(not pipeline.local.installed())


def add(menu_: QMenu, label: str, run: Callable[[], None], checkable: bool = False) -> QAction:
    action = QAction(label, menu_)
    action.setCheckable(checkable)
    qconnect(action.triggered, safely(lambda _checked=False: run()))
    menu_.addAction(action)
    return action


menu = QMenu("StepSpeak", mw)
toggle_action = QAction("Read cards aloud", menu)
toggle_action.setCheckable(True)
qconnect(toggle_action.triggered, safely(set_enabled))
menu.addAction(toggle_action)

speed_menu = menu.addMenu("Speed")
speed_actions = {s_: add(speed_menu, f"{s_:g}x", lambda s_=s_: choose_speed(s_), True) for s_ in SPEEDS}

voice_menu = menu.addMenu("Voice")
voice_actions: dict[str, QAction] = {}
for group_, voices_ in local_tts.VOICES.items():
    section = voice_menu.addMenu(group_)
    for v_ in voices_:
        voice_actions[v_] = add(section, local_tts.voice_label(v_), lambda v=v_: choose_voice(v), True)

add(menu, "Fix a pronunciation…", fix_pronunciation)
add(menu, "Test the voice", test_voice)
install_action = add(menu, "Install the voice…", install_local_voice)
add(menu, "Show error log", show_error_log)
refresh_menu()
mw.form.menuTools.addMenu(menu)

gui_hooks.reviewer_did_show_question.append(safely(on_question))
gui_hooks.reviewer_did_show_answer.append(safely(on_answer))
gui_hooks.webview_did_receive_js_message.append(safely(on_js_message, fallback=lambda handled, *rest: handled))
gui_hooks.audio_will_replay.append(safely(on_replay))
gui_hooks.reviewer_will_end.append(safely(on_leave_review))
gui_hooks.state_shortcuts_will_change.append(safely(add_shortcuts))
gui_hooks.av_player_will_play.append(safely(set_speed))
gui_hooks.profile_did_open.append(safely(lambda: on_config_changed(config())))
mw.addonManager.setConfigUpdatedAction(ADDON, safely(on_config_changed))
gui_hooks.profile_will_close.append(safely(pipeline.local.stop))
gui_hooks.profile_will_close.append(safely(pipeline.stop_extra_voices))
atexit.register(pipeline.local.stop)
atexit.register(pipeline.stop_extra_voices)

from . import phone_sync  # noqa: E402,F401  (adds the iPhone and iPad part of the menu)
