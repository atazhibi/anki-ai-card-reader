"""The voice that runs on this Mac (the Kokoro model).
No Anki imports here.

Everything it needs lives in user_files/local:
  venv/    a Python environment with the kokoro-onnx package
  model/   the two model files (about 350 MB)
  worker.log
install() creates them. Engine keeps one local_worker.py process running and hands it one
sentence at a time."""

from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
import threading
from typing import Callable

try:
    from . import encode
except ImportError:  # loaded on its own, outside the add-on package
    import encode

MODEL_NAME = "kokoro-v1.0"
LEXICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lexicon")


# Part of every stored reading's name. Change it only when the voice would say most things
# differently: everything already made, on the Mac and for the phone, is then made again.
PRONUNCIATION = "4e149a4814"


def voice_version() -> str:
    return f"{MODEL_NAME}+{PRONUNCIATION}"


def background_plan() -> tuple[int, int]:
    """How many voices to run side by side for bulk work, and the processor threads for each.
    Measured on an M2 Pro: three voices with three threads each make audio about 1.6 times as
    fast as one voice, and more than that adds nothing."""
    cores = os.cpu_count() or 4
    try:
        gigabytes = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**30
    except (ValueError, OSError, AttributeError):
        gigabytes = 8
    voices = max(1, min(3, cores // 4, int(gigabytes // 5)))  # each takes about 0.7 GB while it runs
    return voices, max(2, (cores * 3 // 4) // voices)


_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = {"kokoro-v1.0.onnx": 300_000_000, "voices-v1.0.bin": 20_000_000}  # name: smallest plausible size
PACKAGES = ["kokoro-onnx>=0.5,<1", "soundfile", encode.PACKAGE]

# The English voices of Kokoro v1.0, best-rated first within each group.
VOICES = {
    "American, female": ["af_heart", "af_bella", "af_nicole", "af_aoede", "af_kore", "af_sarah", "af_nova",
                         "af_sky", "af_alloy", "af_jessica", "af_river"],
    "American, male": ["am_michael", "am_fenrir", "am_puck", "am_echo", "am_eric", "am_liam", "am_onyx",
                       "am_adam", "am_santa"],
    "British, female": ["bf_emma", "bf_isabella", "bf_alice", "bf_lily"],
    "British, male": ["bm_george", "bm_fable", "bm_lewis", "bm_daniel"],
}
DEFAULT_VOICE = "af_heart"


def voice_label(voice: str) -> str:
    return voice.split("_", 1)[-1].capitalize()


class LocalError(Exception):
    """The local voice couldn't speak; the message is written for the user."""


def _clean_env() -> dict[str, str]:
    """Anki's own Python settings must not leak into the other Python."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and k != "VIRTUAL_ENV"}
    env["PYTHONUNBUFFERED"] = "1"
    return env


SUPPORTED = ("darwin", "linux", "win32")  # the systems the voice has been run and tested on


def supported() -> bool:
    return sys.platform.startswith(SUPPORTED)


def venv_python(venv: str) -> str:
    if sys.platform == "win32":
        return os.path.join(venv, "Scripts", "python.exe")
    return os.path.join(venv, "bin", "python")


def _quiet() -> dict:
    """On Windows a console window would otherwise open for every helper program."""
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}


class Engine:
    def __init__(self, folder: str, threads: int = 0, name: str = "worker") -> None:
        self.folder = folder
        self.threads = threads  # processor threads the voice may use; 0 leaves it to the voice
        self.name = name
        self.python = venv_python(os.path.join(folder, "venv"))
        self.model_dir = os.path.join(folder, "model")
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None

    def installed(self) -> bool:
        return os.path.exists(self.python) and all(
            os.path.exists(os.path.join(self.model_dir, name))
            and os.path.getsize(os.path.join(self.model_dir, name)) >= size
            for name, size in MODEL_FILES.items()
        )

    # The worker process
    ####################################################################

    def _exchange(self, request: dict | None, timeout: float) -> dict:
        """Sends one request (or none, to read the worker's hello) and returns its reply.
        A worker that doesn't answer in time is stopped."""
        proc = self._proc
        assert proc is not None and proc.stdin is not None and proc.stdout is not None
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        try:
            if request is not None:
                proc.stdin.write(json.dumps(request) + "\n")
                proc.stdin.flush()
            line = proc.stdout.readline()
        except (OSError, ValueError):
            line = ""
        finally:
            timer.cancel()
        if not line:
            self._stop_locked()
            raise LocalError("The local voice stopped unexpectedly. Details are in " + self._log_path())
        try:
            return json.loads(line)
        except ValueError:
            self._stop_locked()
            raise LocalError("The local voice gave an unreadable answer.") from None

    def _log_path(self) -> str:
        return os.path.join(self.folder, f"{self.name}.log")

    def _start_locked(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        if not self.installed():
            raise LocalError("The voice isn't installed yet: Tools > StepSpeak > Install the voice.")
        worker = os.path.join(os.path.dirname(os.path.abspath(__file__)), "local_worker.py")
        try:
            with open(self._log_path(), "w") as log:
                self._proc = subprocess.Popen(
                    [self.python, worker, self.model_dir, str(self.threads)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=log,
                    text=True,
                    encoding="utf-8",
                    env=_clean_env(),
                    cwd=self.folder,
                    **_quiet(),
                )
        except OSError as e:
            self._proc = None
            raise LocalError(f"Couldn't start the local voice ({e}). Reinstall it from Tools > StepSpeak.") from e
        self._exchange(None, timeout=120)  # the first start loads a 300 MB model

    def _stop_locked(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
            proc.kill()
            proc.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass

    def warm_up(self) -> None:
        """Loads the model ahead of the first card. Quietly does nothing if it can't."""
        try:
            with self._lock:
                self._start_locked()
        except LocalError:
            pass

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    # Speaking
    ####################################################################

    def speak_to(self, voice: str, text: str, wav_path: str, spelling_guess: bool = False) -> None:
        """Writes a WAV file of the text read in the given voice."""
        request = {"text": text, "voice": voice, "lang": "en-gb" if voice.startswith("b") else "en-us", "out": wav_path}
        if spelling_guess:
            request["spelling_guess"] = True
        with self._lock:
            for attempt in (0, 1):
                try:
                    self._start_locked()
                    reply = self._exchange(request, timeout=30 + len(text) / 5)
                    break
                except LocalError:
                    if attempt == 1 or not self.installed():
                        raise
        if not reply.get("ok") or not os.path.exists(wav_path):
            raise LocalError(f"The local voice couldn't read this card: {reply.get('error', 'no audio was made')}")


########################################################################
# Installing
########################################################################


def find_python() -> str | None:
    """A Python 3.10 to 3.13 on this computer to build the voice's environment from: the one
    that came with Anki if there is one, else one the user has installed."""
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        anki = os.path.join(os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local")), "AnkiProgramFiles")
        candidates = (
            sorted(glob.glob(os.path.join(anki, "python", "*", "python.exe")), reverse=True)
            + [os.path.join(sys.base_prefix, "python.exe")]
            + sorted(glob.glob(os.path.join(home, "AppData", "Local", "Programs", "Python", "Python3*", "python.exe")), reverse=True)
            + [encode.which("python") or "", encode.which("python3") or ""]
        )
    else:
        programs = "Library/Application Support/AnkiProgramFiles" if sys.platform == "darwin" else ".local/share/AnkiProgramFiles"
        candidates = (
            sorted(glob.glob(os.path.join(home, programs, "python", "*", "bin", "python3")), reverse=True)
            + [os.path.join(sys.base_prefix, "bin", "python3")]
            + ["/opt/homebrew/bin/python3", "/usr/local/bin/python3"]
            + [os.path.join(home, d, "bin", "python3") for d in ("miniforge3", "miniconda3", "anaconda3")]
            + [encode.which("python3") or "", "/usr/bin/python3"]
        )
    for path in candidates:
        if not path or not os.path.exists(path):
            continue
        try:
            out = subprocess.run(
                [path, "-c", "import sys, venv; print(sys.version_info[0], sys.version_info[1])"],
                capture_output=True, text=True, timeout=20, env=_clean_env(), **_quiet(),
            )
            major, minor = (int(n) for n in out.stdout.split())
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        if major == 3 and 10 <= minor <= 13:
            return path
    return None


def install(folder: str, say: Callable[[str], None] = print) -> None:
    """Creates the environment and downloads the model. Safe to run again: finished parts are kept.
    Raises LocalError with a message for the user if something is missing."""
    import requests  # Anki ships it

    os.makedirs(folder, exist_ok=True)
    engine = Engine(folder)
    if not os.path.exists(engine.python):
        python = find_python()
        if python is None:
            raise LocalError(
                "The local voice needs Python 3.10 to 3.13 (with its venv module) on this computer, and none was "
                "found. Install it from python.org" + (", or with: sudo apt install python3-venv." if sys.platform == "linux" else ".")
            )
        say("Creating the voice's Python environment…")
        _run([python, "-m", "venv", os.path.join(folder, "venv")])
    say("Installing the voice software…")
    _run([engine.python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *PACKAGES], timeout=1200)

    os.makedirs(engine.model_dir, exist_ok=True)
    for name, size in MODEL_FILES.items():
        path = os.path.join(engine.model_dir, name)
        if os.path.exists(path) and os.path.getsize(path) >= size:
            continue
        say(f"Downloading the voice model ({name})…")
        tmp = path + ".part"
        try:
            with requests.get(_RELEASE + name, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
        except (OSError, requests.RequestException) as e:
            raise LocalError(f"Couldn't download the voice model: {e}") from e
        os.replace(tmp, path)
    if not engine.installed():
        raise LocalError("The voice model didn't download completely. Please try again.")


def add_ffmpeg(folder: str) -> bool:
    """Gives a voice installed by an earlier version its own ffmpeg (a download of about 50 MB),
    which phone audio needs to follow the reading speed. True if there is one afterwards."""
    engine = Engine(folder)
    if not encode.find_ffmpeg(folder) and os.path.exists(engine.python):
        _run([engine.python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", encode.PACKAGE], timeout=600)
    return bool(encode.find_ffmpeg(folder))


def _run(command: list[str], timeout: float = 300) -> None:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=_clean_env())
    except (OSError, subprocess.SubprocessError) as e:
        raise LocalError(f"Installing the local voice failed: {e}") from e
    if done.returncode != 0:
        raise LocalError("Installing the local voice failed:\n" + (done.stderr or done.stdout)[-600:])
