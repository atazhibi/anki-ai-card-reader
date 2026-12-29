"""Installs the voice with the add-on's own installer and reads a card with it, start to finish.
Needs the internet and about 600 MB. Run:  python tests/voice_check.py <folder for the voice>"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from ai_card_reader import encode, local_tts, phone, text as T  # noqa: E402
from ai_card_reader.pipeline import Lines, Pipeline, Settings  # noqa: E402

failed = []


def ok(name, good, extra=""):
    print(("PASS " if good else "FAIL ") + name, extra, flush=True)
    if not good:
        failed.append(name)


def main():
    voice = os.path.abspath(sys.argv[1])
    print("system:", sys.platform, "| python for the voice:", local_tts.find_python(), flush=True)
    began = time.time()
    local_tts.install(voice, lambda m: print("  ", m, flush=True))
    ok("the voice installs", local_tts.Engine(voice).installed(), f"in {time.time() - began:.0f} s")
    ffmpeg = encode.find_ffmpeg(voice)
    ok("an ffmpeg came with it or was already here", bool(ffmpeg), str(ffmpeg))

    def seconds(path):
        out = subprocess.run([ffmpeg, "-i", path], capture_output=True, text=True, errors="replace").stderr
        h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out).groups()
        return int(h) * 3600 + int(m) * 60 + float(s)

    work = tempfile.mkdtemp()
    try:
        # the add-on keeps the voice in user_files/local
        try:
            os.symlink(voice, os.path.join(work, "local"), target_is_directory=True)
        except OSError:  # Windows without the right to make links
            shutil.copytree(voice, os.path.join(work, "local"))
        p = Pipeline(work)
        s = Settings("af_heart", local_tts.voice_version(), "blank", False, 1200, 2000)
        note = "Does extramammary Paget disease of the vulva often present with underlying carcinoma? {{c1::No}}"
        lines = Lines(question=T.html_to_text(T.mark_cloze(note, 1)))
        began = time.time()
        q = p.read(s, lines, "question")
        ok("the question is read", bool(q) and q.endswith(".m4a") and 4 < seconds(q) < 9,
           f"{seconds(q):.1f} s of audio in {time.time() - began:.1f} s, voice start included")
        began = time.time()
        a = p.read(s, lines, "answer")
        ok("the answer is read", bool(a) and 0.4 < seconds(a) < 1.2, f"{seconds(a):.2f} s of audio in {time.time() - began:.1f} s")
        began = time.time()
        long = p.read(s, Lines(question="Borrelia burgdorferi is transmitted by the Ixodes tick and causes Lyme disease, "
                                        "which presents with erythema migrans (↑ IL-6, CD4+ T cells)."), "question")
        ok("accents, arrows and Greek survive the trip to the voice", bool(long) and seconds(long) > 6,
           f"{seconds(long):.1f} s of audio in {time.time() - began:.1f} s")
        media = os.path.join(work, "media")
        os.makedirs(media)
        name = phone.file_name(1, "question")
        made = phone.Phone(work).export(q, media, name, 1.35)
        ok("a phone file is made at 1.35x", made and abs(seconds(os.path.join(media, name)) - seconds(q) / 1.35) < 0.3)
        p.local.stop()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log = os.path.join(voice, "worker.log")
    if failed and os.path.exists(log):
        print("the voice's log:\n" + open(log, encoding="utf-8", errors="replace").read()[-1500:])
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
