"""Turns the voice's WAV files into small AAC (.m4a) files, on any computer.

A Mac has its own encoder (afconvert). Everywhere else, and for changing the speed of phone
audio, ffmpeg is used: one already on the computer, or the copy that is installed together
with the voice (the imageio-ffmpeg package), so nobody has to install anything by hand."""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys

AFCONVERT = "/usr/bin/afconvert"
PACKAGE = "imageio-ffmpeg"  # a pip package that carries an ffmpeg program for Mac, Windows and Linux


def find_ffmpeg(voice_folder: str | None = None) -> str | None:
    """An ffmpeg on this computer (Anki doesn't see Homebrew's PATH), else the voice's own copy."""
    for path in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if path and os.path.exists(path):
            return path
    if voice_folder:
        for packages in ("lib/python*/site-packages", "Lib/site-packages"):
            found = sorted(glob.glob(os.path.join(voice_folder, "venv", packages, "imageio_ffmpeg", "binaries", "ffmpeg-*")))
            if found:
                return found[-1]
    return None


def has_mac_encoder() -> bool:
    return sys.platform == "darwin" and os.path.exists(AFCONVERT)


def can_encode(ffmpeg: str | None) -> bool:
    return has_mac_encoder() or bool(ffmpeg)


def _quiet() -> dict:
    """On Windows a console window would flash up for every file."""
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}


def to_aac(source: str, target: str, bitrate: int, ffmpeg: str | None = None, speed: float = 1.0, timeout: float = 60) -> None:
    """Writes `source` (WAV or m4a) to `target` as AAC in an .m4a file, sped up without a change
    of pitch if asked. Raises OSError or subprocess.SubprocessError when it can't be done; nothing
    is left at `target` then."""
    faster = abs(speed - 1.0) > 0.01
    if faster and not ffmpeg:
        raise OSError("ffmpeg is needed to change the speed")
    try:
        if has_mac_encoder():
            wav = source
            if faster:
                wav = target + ".speed.wav"
                subprocess.run(
                    [ffmpeg, "-v", "error", "-y", "-i", source, "-filter:a", f"atempo={speed:.3f}", "-ac", "1", wav],
                    check=True, capture_output=True, timeout=timeout,
                )
            try:
                subprocess.run(
                    [AFCONVERT, "-f", "m4af", "-d", "aac", "-b", str(bitrate), wav, target],
                    check=True, capture_output=True, timeout=timeout,
                )
            finally:
                if wav != source and os.path.exists(wav):
                    os.remove(wav)
            return
        if not ffmpeg:
            raise OSError("no audio encoder on this computer")
        command = [ffmpeg, "-v", "error", "-y", "-i", source]
        if faster:
            command += ["-filter:a", f"atempo={speed:.3f}"]
        # "ipod" is the .m4a container; faststart lets a phone begin playing at once
        command += ["-vn", "-ac", "1", "-c:a", "aac", "-b:a", str(bitrate), "-movflags", "+faststart", "-f", "ipod", target]
        subprocess.run(command, check=True, capture_output=True, timeout=timeout, **_quiet())
    except (OSError, subprocess.SubprocessError):
        if os.path.exists(target):
            os.remove(target)
        raise
