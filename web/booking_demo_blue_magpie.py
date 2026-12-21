"""Shared cache keys and offline rendering for the BlueMagpie V2 booking voices."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import wave

VOICES = {
    "agent": ("年輕成年女性，台灣華語，親切俐落，咬字清楚，自然電話客服語氣。", 1281),
    "clerk": ("成熟成年男性，台灣華語，中低音，親切自然，像餐廳老闆接電話。", 2773),
}


def clip_path(directory, role, text):
    prompt, seed = VOICES[role]
    key = sha256(f"blue-magpie-v2:1:{role}:{seed}:{prompt}:{text}".encode()).hexdigest()
    return directory / f"{key}.wav"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True, help="Official BlueMagpie V2 checkout with assets")
    parser.add_argument("--lines", type=Path, required=True, help="JSON array of objects with role and text")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", default="cpu")
    args = parser.parse_args()

    lines = json.loads(args.lines.read_text())
    pending = {}
    for line in lines:
        role, text = line["role"], " ".join(line["text"].split())
        if role not in VOICES or not 1 <= len(text) <= 240:
            parser.error("Each line needs a valid role (agent or clerk) and 1–240 characters")
        destination = clip_path(args.output, role, text)
        if not destination.is_file():
            pending[destination] = (role, text)
    if not pending:
        return

    import numpy as np

    sys.path.insert(0, str(args.checkout.resolve() / "renderer-v5"))
    from engine import Engine

    engine = Engine(device=args.device)
    embeddings = {}
    args.output.mkdir(parents=True, exist_ok=True)
    for destination, (role, text) in pending.items():
        prompt, seed = VOICES[role]
        samples, info = engine.synth(
            text, description=prompt, seed=seed, no_reference="prior", voice=embeddings.get(role)
        )
        if info.get("voice") is None:
            raise RuntimeError(f"No reusable BlueMagpie embedding produced for {role}")
        embeddings[role] = info["voice"]
        frames = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        if not frames:
            raise RuntimeError(f"No BlueMagpie audio produced for {role}")
        with NamedTemporaryFile(dir=args.output, suffix=".wav", delete=False) as temporary:
            try:
                with wave.open(temporary, "wb") as output:
                    output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                    output.writeframes(frames)
                temporary.flush()
                Path(temporary.name).replace(destination)
            finally:
                Path(temporary.name).unlink(missing_ok=True)
        print(destination.name)


if __name__ == "__main__":
    main()
