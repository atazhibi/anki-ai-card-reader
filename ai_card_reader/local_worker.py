"""The local voice, run as its own process by local_tts.py with the Python in user_files/local/venv.

It loads the Kokoro model once, then answers one request per line on stdin:
  {"text": ..., "voice": ..., "lang": ..., "out": path of the WAV to write}
with one line on stdout: {"ok": true} or {"error": "..."}. It ends when stdin closes.

The words are turned into sounds by local_g2p.py (dictionary first, see there), not by the
model's own spelling-based guesser."""

import json
import os
import sys


def main() -> None:
    model_dir = sys.argv[1]
    for stream in (sys.stdin, sys.stdout):  # Windows would otherwise use its own character set
        stream.reconfigure(encoding="utf-8")
    replies = sys.stdout
    sys.stdout = sys.stderr  # anything a library prints must not land among the replies

    import soundfile
    from kokoro_onnx import Kokoro

    threads = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    if threads > 0:  # several of these run side by side while phone audio is prepared
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        session = onnxruntime.InferenceSession(
            os.path.join(model_dir, "kokoro-v1.0.onnx"), options, providers=["CPUExecutionProvider"]
        )
        kokoro = Kokoro.from_session(session, os.path.join(model_dir, "voices-v1.0.bin"))
    else:
        kokoro = Kokoro(os.path.join(model_dir, "kokoro-v1.0.onnx"), os.path.join(model_dir, "voices-v1.0.bin"))

    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    import local_g2p

    speakers: dict = {}

    def phonemes(text: str, british: bool) -> str:
        if british not in speakers:
            speakers[british] = local_g2p.G2P(os.path.join(here, "lexicon"), local_g2p.espeak_fallback(british), british)
        return speakers[british].phonemes(text)

    import numpy

    def speech_seconds(samples, rate: int) -> float:
        loud = numpy.nonzero(numpy.abs(samples) > 0.02)[0]
        return float(loud[-1] - loud[0]) / rate if len(loud) else 0.0

    def say(sounds: str, voice: str, speed: float, lang: str):
        """The audio for these sounds. A word or two on its own now and then comes out garbled
        ("hydrogen" as "hydrage", a third longer than it should be): the voice was trained on
        sentences. Such audio is far from the usual length for its number of sounds, so it is
        made again with (or without) a closing period, and the more ordinary one is kept."""
        body = sounds.strip().rstrip(".!?…")
        if body and body == sounds.strip() and body[-1] in local_g2p.VOWELS:
            # An answer that ends in a vowel ("No", "vertigo") is cut short unless it closes like
            # a sentence: without the period the last sound comes out clipped ("nuh").
            sounds = body + "."
        samples, rate = kokoro.create(sounds, voice=voice, speed=speed, lang=lang, is_phonemes=True)
        count = sum(1 for ch in body if ch.isalpha() or ch in "ᵊᵻ")
        if not body or count > 40 or any(ch in body for ch in ",.;:!?()—…"):
            return samples, rate
        usual = (0.20 + 0.047 * count) / speed  # measured on 600 one-word answers; spread 0.065 s

        def off(s) -> float:
            return abs(speech_seconds(s, rate) - usual)

        if off(samples) > 0.25 / speed:
            other = body if sounds.strip() != body else body + "."
            try:
                again, _ = kokoro.create(other, voice=voice, speed=speed, lang=lang, is_phonemes=True)
                if off(again) < off(samples):
                    samples = again
            except Exception:
                pass
        return samples, rate

    print(json.dumps({"ready": True, "voices": sorted(kokoro.get_voices())}), file=replies, flush=True)

    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            lang = req.get("lang", "en-us")
            if req.get("spelling_guess"):  # the old way, kept for comparing
                samples, rate = kokoro.create(req["text"], voice=req["voice"], speed=float(req.get("speed", 1.0)), lang=lang)
            else:
                sounds = phonemes(req["text"], lang == "en-gb")
                if not sounds.strip():
                    raise ValueError("nothing to say")
                samples, rate = say(sounds, req["voice"], float(req.get("speed", 1.0)), lang)
            soundfile.write(req["out"], samples, rate, subtype="PCM_16")
            reply = {"ok": True}
        except Exception as e:  # one bad sentence must not end the process
            reply = {"error": repr(e)}
        print(json.dumps(reply), file=replies, flush=True)


if __name__ == "__main__":
    main()
