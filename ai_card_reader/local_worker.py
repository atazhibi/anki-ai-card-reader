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
                samples, rate = kokoro.create(
                    sounds, voice=req["voice"], speed=float(req.get("speed", 1.0)), lang=lang, is_phonemes=True
                )
            soundfile.write(req["out"], samples, rate, subtype="PCM_16")
            reply = {"ok": True}
        except Exception as e:  # one bad sentence must not end the process
            reply = {"error": repr(e)}
        print(json.dumps(reply), file=replies, flush=True)


if __name__ == "__main__":
    main()
