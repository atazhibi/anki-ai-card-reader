"""Readings for the iPhone and iPad. No Anki imports here.

AnkiMobile can't run add-ons, so the phone can't make readings itself. Instead this Mac puts
one small audio file per card side into the collection's media folder, named after the card:

    _acr_<card id>_q.m4a    the question
    _acr_<card id>_a.m4a    the answer

and the card templates get a line `[sound:_acr_{{CardID}}_q.m4a]`, which every Anki app plays
like any other card audio. The files travel with Anki's normal media sync. The leading
underscore keeps "Check Media" from calling them unused.

The reading speed is built into the files, because the phone has no speed setting for audio."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import contextlib
import sqlite3
from typing import Iterator
import subprocess
import threading

PREFIX = "_acr_"
# Bump when the way files are encoded changes, so they are all made again.
ENCODING = "1"
BITRATE = "40000"

FILE = re.compile(r"^_acr_\d+_[qa]\.m4a$")


def file_name(card_id: int, side: str) -> str:
    return f"{PREFIX}{card_id}_{'q' if side == 'question' else 'a'}.m4a"


def find_ffmpeg() -> str | None:
    """ffmpeg changes the speed without changing the pitch. Anki doesn't see Homebrew's PATH."""
    for path in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if path and os.path.exists(path):
            return path
    return None


class Phone:
    def __init__(self, folder: str) -> None:
        self.work_dir = os.path.join(folder, "phone_tmp")
        os.makedirs(self.work_dir, exist_ok=True)
        self._db_path = os.path.join(folder, "phone.db")
        self._lock = threading.Lock()
        self.ffmpeg = find_ffmpeg()
        with self._db() as db:
            # which reading (and speed) each file in the media folder was made from
            db.execute("create table if not exists files (name text primary key, made_from text not null)")
            # the stored reading on this Mac that the file was made from, so both can go together
            if "source" not in [row[1] for row in db.execute("pragma table_info(files)")]:
                db.execute("alter table files add column source text")

    @contextlib.contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """A connection that is saved and CLOSED afterwards. sqlite's own `with` only saves; left
        open, each call kept a file handle, and after about a thousand Anki itself broke down
        ("filedescriptor out of range in select()")."""
        db = sqlite3.connect(self._db_path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def speed_built_in(self, speed: float) -> float:
        """The speed the files will really have: without ffmpeg they stay at normal speed."""
        return speed if self.ffmpeg else 1.0

    def export(self, reading: str, media_dir: str, name: str, speed: float) -> bool:
        """Puts the reading into the media folder under the given name, at the given speed.
        Returns False if the file there was already made from this reading at this speed."""
        speed = self.speed_built_in(speed)
        made_from = hashlib.sha256(
            "\x1f".join((os.path.basename(reading), f"{speed:.2f}", ENCODING)).encode()
        ).hexdigest()
        target = os.path.join(media_dir, name)
        with self._lock, self._db() as db:
            row = db.execute("select made_from, source from files where name = ?", (name,)).fetchone()
        if row and row[0] == made_from and os.path.exists(target):
            return False
        tmp = os.path.join(self.work_dir, f"{threading.get_ident()}_{name}")
        try:
            self._convert(reading, tmp, speed)
            shutil.move(tmp, target)
        finally:
            for leftover in (tmp, tmp + ".wav"):
                if os.path.exists(leftover):
                    os.remove(leftover)
        with self._lock, self._db() as db:
            db.execute(
                "insert or replace into files (name, made_from, source) values (?, ?, ?)",
                (name, made_from, os.path.basename(reading)),
            )
        if row and row[1]:
            self._drop_replaced(row[1], reading)
        return True

    def _drop_replaced(self, old: str, reading: str) -> None:
        """The file was made before from another stored reading: an earlier wording or
        pronunciation of the same card. Nothing will ask for that one again, so it goes,
        unless another card's file was made from it too."""
        new = os.path.basename(reading)
        if old == new or not _STORED.match(old) or not _STORED.match(new):
            return
        with self._lock, self._db() as db:
            if db.execute("select 1 from files where source = ? limit 1", (old,)).fetchone():
                return
        delete(os.path.join(os.path.dirname(os.path.dirname(reading)), old[:2], old))

    def note_sources(self, audio_dir: str) -> int:
        """Files made by earlier versions only kept a fingerprint of the reading they were made
        from. Works out which stored reading that was, once, so that it can be removed when the
        file is replaced or its card is suspended. Returns how many were worked out."""
        with self._lock, self._db() as db:
            unknown = db.execute("select name, made_from from files where source is null").fetchall()
        if not unknown:
            return 0
        known = _fingerprints(audio_dir)
        with self._lock, self._db() as db:
            # '' marks a file whose reading is no longer stored, so this isn't tried again
            db.executemany(
                "update files set source = ? where name = ? and source is null",
                [(known.get(made_from, ""), name) for name, made_from in unknown],
            )
        return sum(made_from in known for _, made_from in unknown)

    def _convert(self, source: str, target: str, speed: float) -> None:
        """A small AAC file of the source, sped up. Falls back to a plain copy."""
        try:
            wav = source
            if abs(speed - 1.0) > 0.01 and self.ffmpeg:
                wav = target + ".wav"
                subprocess.run(
                    [self.ffmpeg, "-v", "error", "-y", "-i", source, "-filter:a", f"atempo={speed:.3f}", "-ac", "1", wav],
                    check=True, capture_output=True, timeout=60,
                )
            subprocess.run(
                ["/usr/bin/afconvert", "-f", "m4af", "-d", "aac", "-b", BITRATE, wav, target],
                check=True, capture_output=True, timeout=60,
            )
        except (OSError, subprocess.SubprocessError):
            if not source.endswith(".m4a"):
                raise
            shutil.copyfile(source, target)

    def cards(self) -> int:
        """How many cards have a question file, by our own records."""
        with self._lock, self._db() as db:
            return db.execute("select count(*) from files where name like '%!_q.m4a' escape '!'").fetchone()[0]

    def forget(self, names: list[str]) -> None:
        with self._lock, self._db() as db:
            db.executemany("delete from files where name = ?", [(n,) for n in names])


    def remove(self, names: list[str], media_dir: str, audio_dir: str) -> int:
        """Deletes these phone files for good, and the stored readings on this Mac that only they
        were made from. They are not put in Anki's media trash, which would keep taking the space;
        the add-on can make them again. Returns the bytes freed."""
        freed = 0
        with self._lock, self._db() as db:
            sources, unknown = set(), set()
            for start in range(0, len(names), 500):
                part = names[start:start + 500]
                marks = ",".join("?" * len(part))
                for source, made_from in db.execute(f"select source, made_from from files where name in ({marks})", part):
                    if source:
                        sources.add(source)
                    else:
                        unknown.add(made_from)
                db.execute(f"delete from files where name in ({marks})", part)
            # a reading that another card's file was also made from stays
            still_used = {row[0] for row in db.execute("select distinct source from files where source is not null")}
            still_made = {row[0] for row in db.execute("select made_from from files where source is null")}
        if unknown:
            sources.update(_sources_of(unknown - still_made, audio_dir))
        for name in names:
            freed += delete(os.path.join(media_dir, name))
        for source in sources - still_used:
            if _STORED.match(source):
                freed += delete(os.path.join(audio_dir, source[:2], source))
        return freed


_STORED = re.compile(r"^[0-9a-f]{64}\.(?:m4a|wav)$")


def _fingerprints(audio_dir: str) -> dict[str, str]:
    """For every stored reading, the fingerprints its phone files would have at each speed."""
    speeds = [f"{step / 20:.2f}" for step in range(10, 61)]  # 0.5x to 3x
    known: dict[str, str] = {}
    for _, _, names in os.walk(audio_dir):
        for name in names:
            if _STORED.match(name):
                for speed in speeds:
                    known[hashlib.sha256("\x1f".join((name, speed, ENCODING)).encode()).hexdigest()] = name
    return known


def _sources_of(made_from: set[str], audio_dir: str) -> set[str]:
    """Files made before the source was recorded only kept a fingerprint of it (reading, speed):
    finds the stored readings that give those fingerprints."""
    if not made_from:
        return set()
    known = _fingerprints(audio_dir)
    return {known[m] for m in made_from if m in known}


def delete(path: str) -> int:
    try:
        size = os.path.getsize(path)
        os.remove(path)
        return size
    except OSError:
        return 0


def card_of(name: str) -> int:
    """The card a phone file belongs to."""
    return int(name[len(PREFIX):].split("_", 1)[0])


def not_needed(names: list[str], cards_in_use: set[int]) -> list[str]:
    """The phone files of cards that are suspended or no longer exist."""
    return [n for n in names if card_of(n) not in cards_in_use]


def files_in(media_dir: str) -> list[str]:
    """The names of all phone readings in the media folder."""
    try:
        return [e.name for e in os.scandir(media_dir) if e.name.startswith(PREFIX) and FILE.match(e.name)]
    except OSError:
        return []


########################################################################
# The lines in the card templates
########################################################################

_START = "<!-- AI Card Reader: audio for iPhone and iPad. Managed by the add-on; remove it from its menu. -->"
_END = "<!-- /AI Card Reader -->"
_BLOCK = re.compile(r"\n*<!-- AI Card Reader: audio for iPhone.*?<!-- /AI Card Reader -->", re.S)
# AnKing's templates switch their own text-to-speech on and off by turning {{tts ...}} into a comment
_TTS_ON = re.compile(r"\{\{(tts\s[^{}]*)\}\}")
_TTS_OFF = re.compile(r"<!--(tts\s[^<>]*?)-->")


def _block(side: str) -> str:
    return (
        f"\n\n{_START}\n"
        f'<div class="acr-phone-audio" style="display:none">[sound:{PREFIX}{{{{CardID}}}}_{side}.m4a]</div>\n'
        f"{_END}"
    )


def has_audio_line(template: str) -> bool:
    return bool(_BLOCK.search(template))


def has_tts(template: str) -> bool:
    return bool(_TTS_ON.search(template))


def add_audio_line(template: str, side: str) -> str:
    """The template with our audio line at its very end (below AnkiHub's protected-area comment,
    so template updates from AnkiHub and AnKing leave it alone) and its own text-to-speech off."""
    template = _BLOCK.sub("", template).rstrip()
    return _TTS_ON.sub(r"<!--\1-->", template) + _block(side)


def remove_audio_line(template: str, tts_back_on: bool) -> str:
    template = _BLOCK.sub("", template)
    return _TTS_OFF.sub(r"{{\1}}", template) if tts_back_on else template
