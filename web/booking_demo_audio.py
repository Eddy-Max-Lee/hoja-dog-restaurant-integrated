"""Local, cached speech for the two speakers in the booking preview."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from threading import Lock
import wave

from flask import Flask, Response, request
import numpy as np
from opencc import OpenCC
import sherpa_onnx

from booking_demo_blue_magpie import clip_path

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 4096

MODEL_VERSION = "vits-icefall-zh-aishell3"
MODEL_DIR = Path(os.environ["BOOKING_DEMO_MODEL_DIR"]) / MODEL_VERSION
CACHE_DIR = Path(os.environ["CACHE_DIRECTORY"])
SPEAKERS = {"agent": (10, 1.0), "clerk": (45, 1.0)}
CACHE_LIMIT = 192
BLUE_MAGPIE_CLIPS = os.environ.get("BOOKING_DEMO_BLUE_MAGPIE_CLIPS")
synthesis_lock = Lock()
converter = OpenCC("t2s")

tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
    model=sherpa_onnx.OfflineTtsModelConfig(
        vits=sherpa_onnx.OfflineTtsVitsModelConfig(
            model=str(MODEL_DIR / "model.onnx"),
            tokens=str(MODEL_DIR / "tokens.txt"),
            lexicon=str(MODEL_DIR / "lexicon.txt"),
        ),
        num_threads=1,
        provider="cpu",
    ),
    rule_fsts=",".join(str(path) for path in (MODEL_DIR / name for name in ("phone.fst", "date.fst", "number.fst"))),
    max_num_sentences=1,
))


def cache_lookup(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def synthesize(text, speaker, speed):
    audio = tts.generate(converter.convert(text), sid=speaker, speed=speed)
    if not len(audio.samples):
        return None
    samples = (np.clip(audio.samples, -1, 1) * 32767).astype("<i2")
    buffer = BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setparams((1, 2, audio.sample_rate, 0, "NONE", "not compressed"))
        output.writeframes(samples.tobytes())
    return buffer.getvalue()


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/speech")
def speech():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {"error": "invalid speech request"}, 400
    role, text = data.get("role"), data.get("text")
    if not isinstance(role, str) or role not in SPEAKERS or not isinstance(text, str):
        return {"error": "invalid speech request"}, 400
    text = " ".join(text.split())
    if not 1 <= len(text) <= 240:
        return {"error": "invalid speech length"}, 400

    if data.get("locale") == "zh-TW" and not BLUE_MAGPIE_CLIPS:
        return {"error": "Taiwan Mandarin voice unavailable"}, 424

    if BLUE_MAGPIE_CLIPS:
        audio = cache_lookup(clip_path(Path(BLUE_MAGPIE_CLIPS), role, text))
        if audio is None:
            return {"error": "BlueMagpie clip unavailable"}, 424
        return Response(audio, mimetype="audio/wav", headers={"X-Audio-Cache": "HIT"})

    speaker, speed = SPEAKERS[role]
    # Custom contact details should only be cached in the browser tab.
    private = data.get("private") is True
    key = sha256(f"{MODEL_VERSION}:1:{role}:{speaker}:{speed}:{text}".encode()).hexdigest()
    path = CACHE_DIR / f"{key}.wav"
    audio = None if private else cache_lookup(path)
    if audio is not None:
        return Response(audio, mimetype="audio/wav", headers={"X-Audio-Cache": "HIT"})
    if not synthesis_lock.acquire(timeout=2):
        return {"error": "speech engine busy"}, 503
    try:
        audio = None if private else cache_lookup(path)
        if audio is not None:
            return Response(audio, mimetype="audio/wav", headers={"X-Audio-Cache": "HIT"})
        audio = synthesize(text, speaker, speed)
        if audio is None:
            return {"error": "speech unavailable"}, 422
        if private:
            return Response(audio, mimetype="audio/wav", headers={
                "Cache-Control": "no-store", "X-Audio-Cache": "BYPASS",
            })
        pending = path.with_suffix(".tmp")
        pending.write_bytes(audio)
        pending.replace(path)
        cached = sorted(CACHE_DIR.glob("*.wav"), key=lambda clip: clip.stat().st_mtime)
        for expired in cached[:-CACHE_LIMIT]:
            expired.unlink(missing_ok=True)
        return Response(audio, mimetype="audio/wav", headers={"X-Audio-Cache": "MISS"})
    finally:
        synthesis_lock.release()
