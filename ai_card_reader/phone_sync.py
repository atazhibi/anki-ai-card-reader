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
from aqt.utils import askUser, showInfo, tooltip

from . import main, phone
from .local_tts import LocalError
from .pipeline import Lines, Settings

phones = phone.Phone(main.FOLDER)

# Seconds of work per card that isn't in the cache yet, for the time estimate
SECONDS_PER_CARD = 2.5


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
        tooltip("AI Card Reader put the phone audio line back into your card templates.")


def turn_on() -> None:
    c = main.config()
    notetypes = readable_notetypes()
    if not notetypes:
        showInfo("None of your note types has one of the fields the reader reads (see question_fields in the add-on's config).")
        return
    s = main.settings(c)
    if not main.can_speak(s):
        showInfo("Install the voice first: Tools > AI Card Reader > Install the voice.")
        return
    speed = phones.speed_built_in(main.reading_speed())
    names = "\n".join(f"   • {nt['name']}" for nt in notetypes)
    if not askUser(
        "Read cards aloud on your iPhone and iPad too?\n\n"
        "This Mac makes a small audio file for each card and Anki's normal sync carries the files to your "
        "other devices. To play them, one hidden line is added at the end of the card templates of:\n\n"
        f"{names}\n\n"
        "The templates' own robotic text-to-speech is switched off so cards aren't read twice. "
        "A copy of the templates is saved first, and turning this off puts everything back.\n\n"
        f"The files are made at your current speed ({speed:g}x). "
        + ("" if phones.ffmpeg else "(ffmpeg isn't installed, so they can't be sped up: run 'brew install ffmpeg' for that.) ")
        + "A card that has no file yet is simply silent on the phone.",
        title="AI Card Reader",
    ):
        return
    back_up_templates(notetypes)
    changed, tts_off = add_lines(notetypes)
    main.change(
        phone_sync=True,
        phone_notetypes=sorted(set(c.get("phone_notetypes", [])) | {nt["id"] for nt in notetypes}),
        phone_tts_was_on=sorted(set(c.get("phone_tts_was_on", [])) | set(tts_off)),
    )
    mw.reset()
    refresh()
    showInfo(
        "Phone audio is on.\n\nThe cards due in the next few days are being prepared in the background now, "
        "and again each time Anki opens. Cards you hear on this Mac are added as you go. "
        "For a whole deck use Tools > AI Card Reader > iPhone and iPad > Prepare more cards.\n\n"
        "Tools > AI Card Reader > iPhone and iPad > Show progress tells you when to sync."
    )
    auto_prepare(force=True)
    show_progress()


def turn_off() -> None:
    c = main.config()
    if not askUser(
        "Turn phone audio off?\n\nThe audio line is removed from your card templates and their own "
        "text-to-speech is switched back on where it was on before.",
        title="AI Card Reader",
    ):
        return
    stop_job()
    remove_lines(c.get("phone_notetypes", []), c.get("phone_tts_was_on", []))
    main.change(phone_sync=False, phone_notetypes=[], phone_tts_was_on=[])
    mw.reset()
    names = phone.files_in(mw.col.media.dir())
    if names and askUser(
        f"Also delete the {len(names):,} audio files made for the phone?\n\n"
        "They go to Anki's media trash and are removed from your other devices at the next sync.",
        title="AI Card Reader",
        defaultno=True,
    ):
        mw.col.media.trash_files(names)
        phones.forget(names)
    refresh()
    tooltip("Phone audio is off.")


########################################################################
# Preparing cards in the background
########################################################################


class Job:
    """Makes the phone files for a list of cards, one after another, on its own thread."""

    def __init__(self, items: list[tuple[int, Lines]], s: Settings, sides: tuple[str, ...], media_dir: str,
                 speed: float, quiet: bool) -> None:
        self.items, self.s, self.sides, self.media_dir, self.speed, self.quiet = items, s, sides, media_dir, speed, quiet
        self.done = 0      # cards gone through
        self.made = 0      # files written or replaced
        self.skipped = 0   # cards that couldn't be read
        self.error = ""    # why it stopped early
        self.cancelled = False
        self.finished = False
        self.started = time.time()
        self.stale: list[str] = []  # files that should no longer exist (see one-by-one below)

    def start(self) -> None:
        threading.Thread(target=self._run, name="ai_card_reader_phone", daemon=True).start()

    def _run(self) -> None:
        failures_in_a_row = 0
        try:
            for card_id, lines in self.items:
                if self.cancelled or self.error:
                    break
                try:
                    for side in self.sides:
                        name = phone.file_name(card_id, side)
                        if side == "answer" and lines.one_by_one:
                            # its answers are revealed by tapping; a file would say them all at once
                            if os.path.exists(os.path.join(self.media_dir, name)):
                                self.stale.append(name)
                            continue
                        reading = main.pipeline.read(self.s, lines, side)
                        if reading and phones.export(reading, self.media_dir, name, self.speed):
                            self.made += 1
                            file_made()
                            if self.made == 1 and self.quiet:
                                mw.taskman.run_on_main(lambda: tooltip(
                                    "Preparing audio for your iPhone and iPad in the background. "
                                    "Progress: Tools > AI Card Reader > iPhone and iPad.", period=6000))
                    failures_in_a_row = 0
                except LocalError as e:
                    self.error = str(e)
                except Exception as e:  # one unreadable card shouldn't stop the rest
                    self.skipped += 1
                    failures_in_a_row += 1
                    if failures_in_a_row >= 10:
                        self.error = f"Ten cards in a row failed. The last error: {e!r}"
                self.done += 1
        finally:
            self.finished = True
            mw.taskman.run_on_main(lambda: job_finished(self))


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
            print("AI Card Reader: couldn't remove old phone files:", repr(e))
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
            f"Phone audio is ready: {done.made:,} new files. Sync this Mac, then sync on your phone.",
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


def start_job(items: list[tuple[int, Lines]], quiet: bool) -> None:
    global job
    c = main.config()
    job = Job(items, main.settings(c), sides_wanted(c), mw.col.media.dir(), main.reading_speed(), quiet)
    job.start()
    refresh()


def find(deck: str | None, days: int | None, new_cards: int) -> list[int]:
    """Card ids to prepare: everything in the deck (days None), or what is due in the next
    `days` days plus the next `new_cards` new cards. Suspended cards are left out."""
    where = "-is:suspended"
    if deck:
        where += ' "deck:' + deck.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if days is None:
        return list(mw.col.find_cards(where))
    due = f"prop:due<={days}" if days > 0 else "is:due"
    ids = list(mw.col.find_cards(f"{where} (is:due OR {due}) -is:new"))
    if new_cards > 0:
        ids += list(mw.col.find_cards(f"{where} is:new", order="c.due asc"))[:new_cards]
    return ids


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
        ids = find(None, days, int(c.get("phone_auto_new", 100)))
    except Exception as e:
        print("AI Card Reader: couldn't look up the cards due soon:", repr(e))
        return
    if not ids:
        return
    QueryOp(parent=mw, op=lambda col: collect(col, ids, c), success=lambda items: None if running() else start_job(items, quiet=True)).run_in_background()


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
            print("AI Card Reader: couldn't make the phone file:", repr(e))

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
        showInfo("Install the voice first: Tools > AI Card Reader > Install the voice.")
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
        ids = find(decks.currentData(), None if everything.isChecked() else days.value(), new_cards.value())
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
            f"Prepare phone audio for {len(items):,} cards?\n\nThe voice makes them on this Mac while you keep studying.\n\n"
            f"At most about {how_long} and {megabytes:,.0f} MB (less if some were done before).",
            title="AI Card Reader",
        ):
            return
        stop_job()
        wait_then_start(items)

    QueryOp(parent=mw, op=lambda col: collect(col, ids, c), success=collected).with_progress("Reading the cards…").run_in_background()


def wait_then_start(items: list[tuple[int, Lines]]) -> None:
    """Starts once a background job that was asked to stop has let go."""
    if running():
        QTimer.singleShot(300, lambda: wait_then_start(items))
        return
    start_job(items, quiet=False)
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
                f"Making audio: {job.done:,} of {total:,} cards checked")
    if media_syncing:
        return "syncing", "Syncing the audio from this Mac…"
    if waiting:
        files = "1 new audio file is" if waiting == 1 else f"{waiting:,} new audio files are"
        return "ready to sync", f"Ready to sync: {files} waiting on this Mac."
    return "up to date", "Up to date: nothing is waiting to sync from this Mac."


def time_left() -> str:
    spent = time.time() - job.started
    if not running() or job.done < 10 or spent < 20:
        return ""
    seconds = spent / job.done * (len(job.items) - job.done)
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
        self.sync_button = QPushButton("Sync this Mac now")
        self.stop_button = QPushButton("Stop")
        more = QPushButton("Prepare more cards…")
        close = QPushButton("Close")
        for button, run in ((self.sync_button, sync_now), (self.stop_button, stop_job), (more, prepare_dialog), (close, self.close)):
            button.setAutoDefault(False)
            qconnect(button.clicked, lambda _checked=False, run=run: run())
            row.addWidget(button)
        layout.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        qconnect(self.timer.timeout, self.update_view)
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
            self.detail.setText(", ".join(x for x in (f"{job.made:,} new files so far", time_left()) if x)
                                + ". You can keep studying; cards that already have audio are skipped.")
        else:
            self.detail.setText("" if on else "Turn it on in Tools > AI Card Reader > iPhone and iPad.")
        done, now, later = "✓", "➤", "○"
        made = now if busy else done
        synced = later if busy and not waiting else now if (waiting or media_syncing) else done
        phone_step = later if synced != done else now
        self.steps[0].setText(f"{made}  1. Make the audio on this Mac" + ("  (in progress)" if busy else ""))
        self.steps[1].setText(
            f"{synced}  2. Sync this Mac"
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

        QueryOp(parent=self, op=count, success=show).run_in_background()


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


def refresh() -> None:
    on = is_on()
    word, sentence = state()
    phone_menu.setTitle(f"iPhone and iPad ({word})")
    if on and not running() and mw.col:
        cards = len(phone.files_in(mw.col.media.dir())) // max(1, len(sides_wanted(main.config())))
        sentence += f" About {cards:,} cards have audio."
    status_action.setText(sentence)
    switch_action.setText("Turn off…" if on else "Read cards on iPhone and iPad too…")
    prepare_action.setEnabled(on)
    progress_action.setEnabled(on)
    stop_action.setVisible(running())
    if progress_window is not None and progress_window.isVisible():
        progress_window.update_view()


def on_profile_open() -> None:
    try:
        check_lines()
    except Exception as e:
        print("AI Card Reader: couldn't check the card templates:", repr(e))
    refresh()
    QTimer.singleShot(20000, auto_prepare)


qconnect(phone_menu.aboutToShow, refresh)
qconnect(main.menu.aboutToShow, refresh)
main.on_reading.append(export_as_heard)
gui_hooks.profile_did_open.append(on_profile_open)
gui_hooks.sync_did_finish.append(lambda: QTimer.singleShot(5000, auto_prepare))
gui_hooks.profile_will_close.append(stop_job)
gui_hooks.profile_will_close.append(lambda: set_waiting(waiting))
gui_hooks.media_sync_did_start_or_stop.append(on_media_sync)
