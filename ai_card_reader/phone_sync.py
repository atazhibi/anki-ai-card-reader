"""The "iPhone and iPad" part of the menu: puts readings where Anki's sync carries them to the
phone, and adds the line to the card templates that plays them there. See phone.py for how.

Readings get to the phone in three ways:
  - every reading heard in review on this Mac is copied over as it plays;
  - the cards due in the next few days are prepared automatically
    in the background after Anki opens and after each sync;
  - "Prepare more cards…" does a whole deck on request."""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

from anki.collection import Collection
from aqt import gui_hooks, mw
from aqt.operations import QueryOp
from aqt.qt import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTimer,
    QVBoxLayout,
    qconnect,
)
from .main import HERE, askUser, showInfo, tooltip

from . import local_tts, main, phone
from .local_tts import LocalError
from .pipeline import Lines, Settings

phones = phone.Phone(main.FOLDER)

# Seconds of work per card that isn't in the cache yet, for the time estimate
SECONDS_PER_CARD = 1.6


def is_on() -> bool:
    return bool(main.config().get("phone_sync", False))


def sides_wanted(c: dict[str, Any]) -> tuple[str, ...]:
    return tuple(
        side for side, wanted in (("question", "read_question"), ("answer", "read_answer")) if c.get(wanted, True)
    )


########################################################################
# The card templates
########################################################################


def readable_notetypes() -> list[dict]:
    """Note types that are in use and have a field the reader reads."""
    fields = set(main.config().get("question_fields", []))
    used = set(mw.col.db.list("select distinct mid from notes"))
    return [
        nt for nt in mw.col.models.all()
        if nt["id"] in used and fields & {f["name"] for f in nt["flds"]}
    ]


def back_up_templates(notetypes: list[dict]) -> str:
    path = os.path.join(main.FOLDER, f"templates-before-phone-audio-{int(time.time())}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            [{"id": nt["id"], "name": nt["name"],
              "templates": [{"name": t["name"], "qfmt": t["qfmt"], "afmt": t["afmt"]} for t in nt["tmpls"]]}
             for nt in notetypes],
            f, ensure_ascii=False, indent=1,
        )
    return path


def add_lines(notetypes: list[dict]) -> tuple[list[int], list[int]]:
    """Adds the audio line to each template. Returns the ids of the note types that were
    changed, and of those whose own text-to-speech was switched off by this."""
    changed, tts_off = [], []
    for nt in notetypes:
        dirty = False
        for t in nt["tmpls"]:
            if phone.has_tts(t["qfmt"]) or phone.has_tts(t["afmt"]):
                if nt["id"] not in tts_off:
                    tts_off.append(nt["id"])
            for key, side in (("qfmt", "q"), ("afmt", "a")):
                new = phone.add_audio_line(t[key], side)
                if new != t[key]:
                    t[key] = new
                    dirty = True
        if dirty:
            mw.col.models.update_dict(nt)
            changed.append(nt["id"])
    return changed, tts_off


def remove_lines(ids: list[int], tts_back_on: list[int]) -> None:
    for ntid in ids:
        nt = mw.col.models.get(ntid)
        if not nt:
            continue
        dirty = False
        for t in nt["tmpls"]:
            for key in ("qfmt", "afmt"):
                new = phone.remove_audio_line(t[key], ntid in tts_back_on)
                if new != t[key]:
                    t[key] = new
                    dirty = True
        if dirty:
            mw.col.models.update_dict(nt)


def check_lines() -> None:
    """Puts the audio line back if a template update removed it."""
    c = main.config()
    if not is_on() or not mw.col:
        return
    notetypes = [nt for nt in (mw.col.models.get(i) for i in c.get("phone_notetypes", [])) if nt]
    changed, tts_off = add_lines(notetypes)
    if changed:
        main.change(phone_tts_was_on=sorted(set(c.get("phone_tts_was_on", [])) | set(tts_off)))
        tooltip("StepSpeak put the phone audio line back into your card templates.")


def reset_screens() -> None:
    """Has Anki redraw the card on screen with the changed template. Other add-ons listen to
    this too, and a problem in one of them must not stop us halfway."""
    try:
        mw.reset()
    except Exception:
        main.note_problem("refreshing Anki's screens after changing the card templates")


def turn_on() -> None:
    c = main.config()
    notetypes = readable_notetypes()
    if not notetypes:
        showInfo("None of your note types has one of the fields the reader reads (see question_fields in the add-on's config).")
        return
    s = main.settings(c)
    if not main.can_speak(s):
        showInfo("Install the voice first: Tools > StepSpeak > Install the voice.")
        return
    speed = phones.speed_built_in(main.reading_speed())
    names = "\n".join(f"   • {nt['name']}" for nt in notetypes)
    if not askUser(
        "Read cards aloud on your iPhone and iPad too?\n\n"
        f"{HERE[0].upper() + HERE[1:]} makes a small audio file for each card and Anki's normal sync carries the files to your "
        "other devices. To play them, one hidden line is added at the end of the card templates of:\n\n"
        f"{names}\n\n"
        "The templates' own robotic text-to-speech is switched off so cards aren't read twice. "
        "A copy of the templates is saved first, and turning this off puts everything back.\n\n"
        f"The files are made at your current speed ({speed:g}x). "
        + ("" if phones.ffmpeg else "(Until a small audio tool has finished downloading they are made at normal speed.) ")
        + "A card that has no file yet is simply silent on the phone.",
        title="StepSpeak",
    ):
        return
    back_up_templates(notetypes)
    changed, tts_off = add_lines(notetypes)
    main.change(
        phone_sync=True,
        phone_notetypes=sorted(set(c.get("phone_notetypes", [])) | {nt["id"] for nt in notetypes}),
        phone_tts_was_on=sorted(set(c.get("phone_tts_was_on", [])) | set(tts_off)),
    )
    reset_screens()
    redraw_toolbar()
    refresh()
    showInfo(
        "Phone audio is on.\n\nThe cards due in the next few days are being prepared in the background now, "
        f"and again each time Anki opens. Cards you hear on {HERE} are added as you go. "
        "For a whole deck use Tools > StepSpeak > iPhone and iPad > Prepare more cards.\n\n"
        "\"Phone audio\" in the bar at the top of Anki shows the progress and tells you when to sync."
    )
    auto_prepare(force=True)
    show_progress()


def turn_off() -> None:
    c = main.config()
    if not askUser(
        "Turn phone audio off?\n\nThe audio line is removed from your card templates and their own "
        "text-to-speech is switched back on where it was on before.",
        title="StepSpeak",
    ):
        return
    stop_job()
    remove_lines(c.get("phone_notetypes", []), c.get("phone_tts_was_on", []))
    main.change(phone_sync=False, phone_notetypes=[], phone_tts_was_on=[])
    reset_screens()
    names = phone.files_in(mw.col.media.dir())
    if names and askUser(
        f"Also delete the {len(names):,} audio files made for the phone?\n\n"
        "They go to Anki's media trash and are removed from your other devices at the next sync.",
        title="StepSpeak",
        defaultno=True,
    ):
        mw.col.media.trash_files(names)
        phones.forget(names)
    redraw_toolbar()
    refresh()
    tooltip("Phone audio is off.")


########################################################################
# Preparing cards in the background
########################################################################


class Job:
    """Makes the phone files for a list of cards in the background. The cards are taken in the
    order given (the most urgent first) by several voices working side by side."""

    def __init__(self, items: list[tuple[int, Lines]], s: Settings, sides: tuple[str, ...], media_dir: str,
                 speed: float, quiet: bool, urgent: int = 0) -> None:
        self.items, self.s, self.sides, self.media_dir, self.speed, self.quiet = items, s, sides, media_dir, speed, quiet
        self.urgent = min(urgent, len(items))  # how many at the front are due today
        self.done = 0      # cards gone through
        self.made = 0      # files written or replaced
        self.skipped = 0   # cards that couldn't be read
        self.error = ""    # why it stopped early
        self.cancelled = False
        self.finished = False
        self.started = time.time()
        self.stale: list[str] = []  # files that should no longer exist (see one-by-one below)
        self.work_done = 0   # cards that needed new audio, and when the first of them started,
        self.work_began = 0.0  # for an honest estimate of the time left
        self.told_urgent = False
        self._next = 0
        self._failures = 0
        self._lock = threading.Lock()

    def start(self) -> None:
        threading.Thread(target=self._run, name="ai_card_reader_phone", daemon=True).start()

    def _run(self) -> None:
        try:
            engines = main.pipeline.extra_voices()
            threads = [
                threading.Thread(target=self._work, args=(engine,), name="ai_card_reader_phone_voice", daemon=True)
                for engine in engines
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        except Exception:
            self.error = self.error or "Preparing stopped unexpectedly (see Tools > StepSpeak > Show error log)."
            main.note_problem("preparing phone audio")
        finally:
            main.pipeline.stop_extra_voices()  # frees about 2 GB of memory
            self.finished = True
            try:
                mw.taskman.run_on_main(main.safely(lambda: job_finished(self)))
            except Exception:
                pass  # Anki is closing

    def _take(self) -> tuple[int, Lines] | None:
        with self._lock:
            if self.cancelled or self.error or self._next >= len(self.items):
                return None
            item = self.items[self._next]
            self._next += 1
            return item

    def _work(self, engine: Any) -> None:
        try:
            while True:
                item = self._take()
                if item is None:
                    return
                self._card(engine, *item)
        except Exception:
            self.error = self.error or "Preparing stopped unexpectedly (see Tools > StepSpeak > Show error log)."
            main.note_problem("preparing phone audio")

    def _card(self, engine: Any, card_id: int, lines: Lines) -> None:
        made = 0
        began = time.time()
        try:
            for side in self.sides:
                name = phone.file_name(card_id, side)
                if side == "answer" and lines.one_by_one:
                    # its answers are revealed by tapping; a file would say them all at once
                    if os.path.exists(os.path.join(self.media_dir, name)):
                        self.stale.append(name)
                    continue
                reading = main.pipeline.read(self.s, lines, side, engine)
                if reading and phones.export(reading, self.media_dir, name, self.speed):
                    made += 1
                    file_made()
            failed = False
        except LocalError as e:
            self.error = self.error or str(e)
            failed = False
        except Exception as e:  # one unreadable card shouldn't stop the rest
            failed = True
            last = repr(e)
        with self._lock:
            self.done += 1
            self.made += made
            if made:
                if not self.work_done:
                    self.work_began = began
                self.work_done += 1
            if failed:
                self.skipped += 1
                self._failures += 1
                if self._failures >= 10:
                    self.error = self.error or f"Ten cards in a row failed. The last error: {last}"
            else:
                self._failures = 0
            first_file = made and self.made == made
            urgent_ready = self.urgent and not self.told_urgent and self.done >= self.urgent and self.done < len(self.items)
            if urgent_ready:
                self.told_urgent = True
        if first_file and self.quiet:
            mw.taskman.run_on_main(main.safely(lambda: tooltip(
                "Preparing audio for your iPhone and iPad in the background. "
                "Progress is in the top bar and in Tools > StepSpeak > iPhone and iPad.", period=6000)))
        if urgent_ready and self.made:
            mw.taskman.run_on_main(main.safely(lambda: tooltip(
                "Audio for today's cards is ready. You can sync now; the rest keeps going in the background.",
                period=8000)))
        if self.done % 5 == 0:
            mw.taskman.run_on_main(main.safely(update_toolbar))


job: Job | None = None
last_auto = 0.0


def running() -> bool:
    return job is not None and not job.finished


def stop_job() -> None:
    if running():
        job.cancelled = True


def job_finished(done: Job) -> None:
    if done.stale and mw.col:
        try:
            mw.col.media.trash_files(done.stale)
            phones.forget(done.stale)
        except Exception as e:
            print("StepSpeak: couldn't remove old phone files:", repr(e))
    refresh()
    if done.error:
        if not done.quiet:
            showInfo(f"Preparing phone audio stopped after {done.done:,} of {len(done.items):,} cards.\n\n{done.error}")
        else:
            tooltip("Phone audio: " + done.error, period=6000)
    elif done.cancelled:
        tooltip(f"Stopped. Phone audio was prepared for {done.done:,} cards.")
    elif not done.made:
        if not done.quiet:
            tooltip(f"Phone audio was already up to date for all {done.done:,} cards.")
    else:
        tooltip(
            f"Phone audio is ready: {done.made:,} new files. Sync {HERE}, then sync on your phone.",
            period=7000,
        )


def collect(col: Collection, card_ids: list[int], c: dict[str, Any]) -> list[tuple[int, Lines]]:
    """What each card says. Cards with nothing to read (image occlusion) are left out."""
    items = []
    for card_id in card_ids:
        try:
            lines = main.lines_for(col.get_card(card_id), c)
        except Exception:
            continue
        if lines is not None:
            items.append((card_id, lines))
    return items


def start_job(items: list[tuple[int, Lines]], quiet: bool, urgent: int = 0) -> None:
    global job
    c = main.config()
    job = Job(items, main.settings(c), sides_wanted(c), mw.col.media.dir(), main.reading_speed(), quiet, urgent)
    job.start()
    refresh()


def find(deck: str | None, days: int | None, new_cards: int) -> list[int]:
    """Card ids to prepare: everything in the deck (days None), or what is due in the next
    `days` days plus the next `new_cards` new cards. Suspended cards are left out."""
    where = "-is:suspended"
    if deck:
        where += ' "deck:' + deck.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return find_in_order(deck, days, new_cards)[0]


def find_in_order(deck: str | None, days: int | None, new_cards: int) -> tuple[list[int], int]:
    """The same cards, soonest first: what is due today, then the following days in order, then
    new cards. Also returns how many of them are due today."""
    where = "-is:suspended"
    if deck:
        where += ' "deck:' + deck.replace("\\", "\\\\").replace('"', '\\"') + '"'
    today = list(mw.col.find_cards(f"{where} is:due"))
    seen = set(today)
    rest: list[int] = []
    if days != 0:
        later = "-is:new" if days is None else f"prop:due<={days} -is:new"
        rest = [i for i in mw.col.find_cards(f"{where} {later}", order="c.due asc") if i not in seen]
    new = list(mw.col.find_cards(f"{where} is:new", order="c.due asc"))
    if days is not None:
        new = new[:max(0, new_cards)]
    return today + rest + new, len(today)


def auto_prepare(force: bool = False) -> None:
    """Quietly prepares what the next few days of reviews need."""
    global last_auto
    c = main.config()
    if not is_on() or running() or not mw.col or mw.state == "profileManager":
        return
    if not main.can_speak():
        return
    days = int(c.get("phone_auto_days", 2))
    if days < 0 or (not force and time.time() - last_auto < 300):
        return
    last_auto = time.time()
    try:
        ids, urgent = find_in_order(None, days, int(c.get("phone_auto_new", 100)))
    except Exception as e:
        print("StepSpeak: couldn't look up the cards due soon:", repr(e))
        return
    if not ids:
        return
    first = set(ids[:urgent])

    def begin(items: list[tuple[int, Lines]]) -> None:
        if not running() and is_on():
            start_job(items, quiet=True, urgent=sum(1 for card_id, _ in items if card_id in first))

    QueryOp(parent=mw, op=lambda col: collect(col, ids, c), success=main.safely(begin)).failure(
        lambda e: print("StepSpeak: couldn't read the cards due soon:", repr(e))
    ).run_in_background()


def remove_unneeded_audio() -> None:
    """On a click, deletes the audio nothing needs any more:
    - the phone files of cards that are suspended or gone (suspended cards aren't studied);
    - stored readings on this Mac that no card uses now: those of suspended cards, and earlier
      versions of a reading whose wording or pronunciation has changed since.
    The next sync removes the phone files from AnkiWeb and the phone too. If a card comes
    back, its audio is simply made again."""
    if not mw.col or mw.state == "profileManager":
        return
    if running():
        tooltip("Audio is being prepared right now. Try again when that has finished.", period=5000)
        return
    c = main.config()
    s = main.settings(c)
    media_dir, audio_dir = mw.col.media.dir(), main.pipeline.audio_dir

    def look(col: Collection) -> tuple[list[str], int, list[tuple[str, int]]]:
        in_use = col.db.list("select id from cards where queue != -1")
        if not in_use:  # an empty or unreadable collection is no reason to delete everything
            return [], 0, []
        gone = phone.not_needed(phone.files_in(media_dir), set(in_use))
        size = 0
        for name in gone:
            try:
                size += os.path.getsize(os.path.join(media_dir, name))
            except OSError:
                pass
        current: set[str] = set()
        for card_id in in_use:
            try:
                lines = main.lines_for(col.get_card(card_id), c)
            except Exception:
                return gone, size, []  # can't be sure what is in use: leave the stored readings alone
            if lines is not None:
                current |= main.pipeline.readings_of(s, lines)
        return gone, size, main.pipeline.leftovers(current) if current else []

    def ask(found: tuple[list[str], int, list[tuple[str, int]]]) -> None:
        gone, size, old = found
        if not gone and not old:
            tooltip("All the audio is in use. Nothing to remove.", period=5000)
            return
        cards = len({phone.card_of(n) for n in gone})
        old_size = sum(n for _, n in old)
        what = []
        if gone:
            what.append(f"• {len(gone):,} files made for the phone, of {cards:,} suspended "
                        f"card{'s' if cards != 1 else ''} ({size / 1e6:.1f} MB)")
        if old:
            what.append(f"• {len(old):,} readings stored on {HERE} that no card uses any more: earlier versions "
                        f"of a reading, and readings of suspended cards ({old_size / 1e6:.1f} MB)")
        if not askUser(
            "This audio is no longer needed:\n\n" + "\n".join(what) + "\n\nDelete it? It is deleted for good"
            + (", and the next sync removes the phone files from your phone too" if gone else "")
            + ".\n\nIf you unsuspend a card later, its audio is made again.",
            title="StepSpeak",
            defaultno=True,
        ):
            return

        def delete(col: Collection) -> int:
            freed = phones.remove(gone, media_dir, audio_dir) if gone else 0
            for path, _ in old:
                freed += phone.delete(path)
            return freed

        def told(freed: int) -> None:
            tooltip(f"Removed audio that was no longer needed: {freed / 1e6:.1f} MB freed."
                    + (" Sync to remove it from your phone too." if gone else ""), period=7000)
            refresh()

        QueryOp(parent=mw, op=delete, success=main.safely(told)).failure(
            lambda e: showInfo(f"Couldn't remove the audio: {e!r}")
        ).with_progress("Removing audio…").run_in_background()

    QueryOp(parent=mw, op=look, success=main.safely(ask)).failure(
        lambda e: showInfo(f"Couldn't look for audio that is no longer needed: {e!r}")
    ).with_progress("Looking for audio that is no longer needed…").run_in_background()


def export_as_heard(card_id: int, side: str, reading: str) -> None:
    """A reading just played in review also goes to the phone."""
    if not is_on() or not mw.col:
        return
    media_dir, speed = mw.col.media.dir(), main.reading_speed()

    def run() -> None:
        try:
            if phones.export(reading, media_dir, phone.file_name(card_id, side), speed):
                file_made()
        except Exception as e:
            print("StepSpeak: couldn't make the phone file:", repr(e))

    main.workers.submit(run)


########################################################################
# "Prepare more cards…"
########################################################################


def prepare_dialog() -> None:
    c = main.config()
    s = main.settings(c)
    if not is_on():
        showInfo("Turn phone audio on first (the item above this one).")
        return
    if not main.can_speak(s):
        showInfo("Install the voice first: Tools > StepSpeak > Install the voice.")
        return
    if running() and not job.quiet:
        showInfo("Cards are already being prepared. Stop that first, or wait for it to finish.")
        return

    dialog = QDialog(mw)
    dialog.setWindowTitle("Prepare audio for iPhone and iPad")
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Deck (its subdecks are included):"))
    decks = QComboBox()
    decks.addItem("All decks", None)
    current = mw.col.decks.current()["name"]
    for entry in sorted(mw.col.decks.all_names_and_ids(), key=lambda d: d.name):
        decks.addItem(entry.name, entry.name)
        if entry.name == current:
            decks.setCurrentIndex(decks.count() - 1)
    layout.addWidget(decks)

    soon = QRadioButton("Cards due in the next")
    soon.setChecked(True)
    days = QSpinBox()
    days.setRange(0, 365)
    days.setValue(7)
    new_cards = QSpinBox()
    new_cards.setRange(0, 100000)
    new_cards.setSingleStep(50)
    new_cards.setValue(200)
    row = QHBoxLayout()
    for widget in (soon, days, QLabel("days, plus the next"), new_cards, QLabel("new cards")):
        row.addWidget(widget)
    row.addStretch()
    layout.addLayout(row)
    everything = QRadioButton("Every card that isn't suspended")
    layout.addWidget(everything)
    note = QLabel(
        "Cards that already have up-to-date audio are skipped, so this is safe to repeat. "
        "You can keep studying while it runs."
    )
    note.setWordWrap(True)
    layout.addWidget(note)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    qconnect(buttons.accepted, dialog.accept)
    qconnect(buttons.rejected, dialog.reject)
    layout.addWidget(buttons)
    if not dialog.exec():
        return

    try:
        ids, urgent = find_in_order(decks.currentData(), None if everything.isChecked() else days.value(), new_cards.value())
        first = set(ids[:urgent])
    except Exception as e:
        showInfo(f"Couldn't look up the cards: {e!r}")
        return
    if not ids:
        showInfo("No cards match.")
        return

    def collected(items: list[tuple[int, Lines]]) -> None:
        if not items:
            showInfo("None of those cards has text to read.")
            return
        minutes = len(items) * SECONDS_PER_CARD / 60
        how_long = f"{minutes / 60:.1f} hours" if minutes >= 90 else f"{max(1, round(minutes))} minutes"
        megabytes = len(items) * 0.05
        if not askUser(
            f"Prepare phone audio for {len(items):,} cards?\n\nThe voice makes them on {HERE} while you keep studying.\n\n"
            f"At most about {how_long} and {megabytes:,.0f} MB (less if some were done before).",
            title="StepSpeak",
        ):
            return
        stop_job()
        wait_then_start(items, sum(1 for card_id, _ in items if card_id in first))

    QueryOp(parent=mw, op=lambda col: collect(col, ids, c), success=main.safely(collected)).with_progress("Reading the cards…").run_in_background()


def wait_then_start(items: list[tuple[int, Lines]], urgent: int = 0) -> None:
    """Starts once a background job that was asked to stop has let go."""
    if running():
        QTimer.singleShot(300, main.safely(lambda: wait_then_start(items, urgent)))
        return
    start_job(items, quiet=False, urgent=urgent)
    show_progress()


########################################################################
# Progress: what is made, what is waiting to sync
########################################################################

WAITING_FILE = os.path.join(main.FOLDER, "phone_waiting.txt")
waiting_lock = threading.Lock()
media_syncing = False
waiting_at_sync_start = 0


def _read_waiting() -> int:
    try:
        with open(WAITING_FILE, encoding="utf-8") as f:
            return max(0, int(f.read().strip() or 0))
    except (OSError, ValueError):
        return 0


waiting = _read_waiting()  # files made since this Mac last finished a media sync


def set_waiting(n: int) -> None:
    global waiting
    with waiting_lock:
        waiting = max(0, n)
        try:
            with open(WAITING_FILE, "w", encoding="utf-8") as f:
                f.write(str(waiting))
        except OSError:
            pass


def file_made() -> None:
    """Called from any thread each time a phone file is written."""
    global waiting
    with waiting_lock:
        waiting += 1
        n = waiting
    if n % 20 == 1:
        set_waiting(n)


def on_media_sync(is_running: bool) -> None:
    global media_syncing, waiting_at_sync_start
    if is_running:
        waiting_at_sync_start = waiting
    elif media_syncing:
        set_waiting(waiting - waiting_at_sync_start)  # what was made while it ran still waits
    media_syncing = is_running
    refresh()


def state() -> tuple[str, str]:
    """A short word for the menu and a sentence for the progress window."""
    if not is_on():
        return "off", "Phone audio is off."
    if running():
        total = len(job.items)
        return (f"preparing {100 * job.done // max(1, total)}%",
                f"Making audio: {job.done:,} of {total:,} cards done")
    if media_syncing:
        return "syncing", f"Syncing the audio from {HERE}…"
    if waiting:
        files = "1 new audio file is" if waiting == 1 else f"{waiting:,} new audio files are"
        return "ready to sync", f"Ready to sync: {files} waiting on {HERE}."
    return "up to date", f"Up to date: nothing is waiting to sync from {HERE}."


def time_left() -> str:
    if not running() or job.work_done < 8:
        return ""
    # only cards that needed new audio count, and the rest are assumed to need it too: an upper bound
    seconds = (time.time() - job.work_began) / job.work_done * (len(job.items) - job.done)
    if seconds < 90:
        return "about a minute left"
    return f"about {seconds / 60:.0f} minutes left" if seconds < 5400 else f"about {seconds / 3600:.1f} hours left"


class Progress(QDialog):
    """A small window that stays open while you study and says where things stand."""

    def __init__(self) -> None:
        super().__init__(mw)
        self.setWindowTitle("Audio for iPhone and iPad")
        layout = QVBoxLayout(self)
        self.headline = QLabel()
        font = self.headline.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 2)
        self.headline.setFont(font)
        self.headline.setWordWrap(True)
        layout.addWidget(self.headline)
        self.bar = QProgressBar()
        layout.addWidget(self.bar)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.steps = [QLabel() for _ in range(3)]
        for label in self.steps:
            label.setWordWrap(True)
            layout.addWidget(label)
        self.coverage = QLabel()
        self.coverage.setWordWrap(True)
        layout.addWidget(self.coverage)
        row = QHBoxLayout()
        self.sync_button = QPushButton(f"Sync {HERE} now")
        self.stop_button = QPushButton("Stop")
        more = QPushButton("Prepare more cards…")
        close = QPushButton("Close")
        for button, run in ((self.sync_button, sync_now), (self.stop_button, stop_job), (more, prepare_dialog), (close, self.close)):
            button.setAutoDefault(False)
            qconnect(button.clicked, main.safely(lambda _checked=False, run=run: run()))
            row.addWidget(button)
        layout.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        qconnect(self.timer.timeout, main.safely(self.update_view))
        self.was_running = False
        self.resize(520, self.sizeHint().height())

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self.timer.start()
        self.update_view()
        self.count_coverage()

    def hideEvent(self, event: Any) -> None:
        self.timer.stop()
        super().hideEvent(event)

    def update_view(self) -> None:
        on, busy = is_on(), running()
        _, sentence = state()
        self.headline.setText(sentence)
        self.bar.setVisible(busy)
        if busy:
            self.bar.setMaximum(max(1, len(job.items)))
            self.bar.setValue(job.done)
            today = ""
            if job.urgent:
                today = ("today's cards are ready, so you can already sync" if job.done >= job.urgent
                         else f"today's cards first ({min(job.done, job.urgent):,} of {job.urgent:,})")
            left = time_left()
            words = ", ".join(x for x in (today, f"{job.made:,} new files so far", f"at most {left}" if left else "") if x)
            self.detail.setText(words[:1].upper() + words[1:] + ". You can keep studying while this runs.")
        else:
            self.detail.setText("" if on else "Turn it on in Tools > StepSpeak > iPhone and iPad.")
        done, now, later = "✓", "➤", "○"
        made = now if busy else done
        synced = later if busy and not waiting else now if (waiting or media_syncing) else done
        phone_step = later if synced != done else now
        self.steps[0].setText(f"{made}  1. Make the audio on {HERE}" + ("  (in progress)" if busy else ""))
        self.steps[1].setText(
            f"{synced}  2. Sync {HERE}"
            + ("  (syncing now…)" if media_syncing else f"  ({waiting:,} new file{'' if waiting == 1 else 's'} waiting)" if waiting else "  (nothing waiting)")
        )
        self.steps[2].setText(
            f"{phone_step}  3. Sync Anki on your iPhone or iPad"
            + ("  (once step 2 is done)" if phone_step == later else "  (it downloads the new audio; do this on Wi-Fi the first time)")
        )
        for label in self.steps:
            label.setVisible(on)
        self.sync_button.setEnabled(on and not media_syncing and bool(waiting))
        self.stop_button.setVisible(busy)
        if self.was_running and not busy:
            self.count_coverage()
        self.was_running = busy

    def count_coverage(self) -> None:
        """How many of the cards coming up in the next days already have audio."""
        c = main.config()
        days = int(c.get("phone_auto_days", 2))
        if not is_on() or not mw.col or days < 0:
            self.coverage.setText("")
            return
        new_cards = int(c.get("phone_auto_new", 100))
        media_dir = mw.col.media.dir()

        def count(col: Collection) -> tuple[int, int]:
            have = set(phone.files_in(media_dir))
            ids = find(None, days, new_cards)
            return sum(phone.file_name(i, "question") in have for i in ids), len(ids)

        def show(result: tuple[int, int]) -> None:
            have, total = result
            when = "today" if days == 0 else f"in the next {days} days"
            self.coverage.setText(
                f"Coming up: {have:,} of the {total:,} cards due {when} (with the next {new_cards:,} new cards) "
                "have audio. Cards without readable text, such as image occlusions, never get any."
            )

        QueryOp(parent=mw, op=count, success=main.safely(show)).failure(lambda e: None).run_in_background()


progress_window: Progress | None = None


def show_progress() -> None:
    global progress_window
    if progress_window is None:
        progress_window = Progress()
    progress_window.show()
    progress_window.raise_()
    progress_window.update_view()


def sync_now() -> None:
    sync = getattr(mw, "on_sync_button_clicked", None) or getattr(mw, "onSync", None)
    if sync:
        sync()


########################################################################
# Menu
########################################################################

phone_menu = main.menu.addMenu("iPhone and iPad")
status_action = main.add(phone_menu, "", lambda: None)
status_action.setEnabled(False)
switch_action = main.add(phone_menu, "", lambda: turn_off() if is_on() else turn_on())
progress_action = main.add(phone_menu, "Show progress…", show_progress)
prepare_action = main.add(phone_menu, "Prepare more cards…", prepare_dialog)
stop_action = main.add(phone_menu, "Stop preparing", stop_job)
main.add(main.menu, "Remove unneeded audio…", remove_unneeded_audio)


def refresh() -> None:
    on = is_on()
    word, sentence = state()
    phone_menu.setTitle(f"iPhone and iPad ({word})")
    if on and not running():
        sentence += f" {phones.cards():,} cards have audio."
    status_action.setText(sentence)
    switch_action.setText("Turn off…" if on else "Read cards on iPhone and iPad too…")
    prepare_action.setEnabled(on)
    progress_action.setEnabled(on)
    stop_action.setVisible(running())
    if progress_window is not None and progress_window.isVisible():
        progress_window.update_view()
    update_toolbar()


def on_profile_open() -> None:
    try:
        check_lines()
    except Exception as e:
        print("StepSpeak: couldn't check the card templates:", repr(e))
    refresh()
    if is_on() and not phones.ffmpeg and main.pipeline.local.installed():
        # a voice installed by an earlier version came without the tool that sets the speed
        main.workers.submit(main.safely(lambda: local_tts.add_ffmpeg(main.pipeline.local.folder)))
    audio_dir = main.pipeline.audio_dir
    QTimer.singleShot(12000, main.safely(lambda: main.workers.submit(phones.note_sources, audio_dir)))
    QTimer.singleShot(20000, main.safely(auto_prepare))


def after_sync() -> None:
    """A sync can bring card templates from another device or from AnkiHub without our line."""
    try:
        check_lines()
    except Exception as e:
        print("StepSpeak: couldn't check the card templates:", repr(e))
    auto_prepare()


# In Anki's top bar, next to Sync: where things stand, without opening a menu
########################################################################

TOOLBAR_ID = "acr_phone"


def toolbar_label() -> str:
    word, _ = state()
    return {"up to date": "Phone audio ✓", "ready to sync": "Phone audio: sync now", "syncing": "Phone audio: syncing"}.get(
        word, "Phone audio: " + word.replace("preparing ", ""))


def add_toolbar_link(links: list[str], toolbar: Any) -> None:
    if is_on():
        links.append(toolbar.create_link(
            TOOLBAR_ID, toolbar_label(), main.safely(show_progress),
            tip="Audio for your iPhone and iPad (StepSpeak). Click for details.", id=TOOLBAR_ID))


def update_toolbar() -> None:
    """Changes the words of our link in place, so the bar doesn't flicker."""
    try:
        if is_on():
            mw.toolbar.web.eval(
                f"(function(){{var a=document.getElementById({json.dumps(TOOLBAR_ID)}); if(a) a.textContent={json.dumps(toolbar_label())};}})()")
    except Exception:
        pass


def redraw_toolbar() -> None:
    try:
        mw.toolbar.redraw()
    except Exception:
        pass


qconnect(phone_menu.aboutToShow, main.safely(refresh))
qconnect(main.menu.aboutToShow, main.safely(refresh))
main.on_reading.append(export_as_heard)
gui_hooks.profile_did_open.append(main.safely(on_profile_open))
gui_hooks.sync_did_finish.append(lambda: QTimer.singleShot(5000, main.safely(after_sync)))
gui_hooks.profile_will_close.append(main.safely(stop_job))
gui_hooks.profile_will_close.append(main.safely(lambda: set_waiting(waiting)))
gui_hooks.media_sync_did_start_or_stop.append(main.safely(on_media_sync))
gui_hooks.top_toolbar_did_init_links.append(main.safely(add_toolbar_link))
