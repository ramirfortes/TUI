"""Transcribe mic.wav (Yo) y system.wav (Otros), quita el eco y fusiona por tiempo.

uso: python reunion/transcribe.py <carpeta de la reunión>
"""
import json
import os
import re
import sys
import time
from difflib import SequenceMatcher
from pathlib import Path

import mlx_whisper
import vocab
import numpy as np
import wave

MODEL = "mlx-community/whisper-large-v3-turbo"


def load(path):
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def track(path, who):
    audio = load(path)
    res = mlx_whisper.transcribe(audio, path_or_hf_repo=MODEL, language=None,
                                 condition_on_previous_text=False, word_timestamps=True, initial_prompt=vocab.prompt(),
                                 hallucination_silence_threshold=2.0)
    out = []
    for s in res["segments"]:
        a, b = int(s["start"] * 16000), int(s["end"] * 16000)
        chunk = audio[a:b]
        text = vocab.fix(s["text"].strip())
        if not text or not len(chunk) or np.sqrt(np.mean(chunk**2)) < 0.002:
            continue
        if s.get("no_speech_prob", 0) > 0.6 and s.get("avg_logprob", 0) < -0.8:
            continue
        out.append({"start": round(s["start"], 2), "end": round(s["end"], 2), "who": who, "text": text})
    return out


def envelope(audio, frame=320):
    n = len(audio) // frame * frame
    return np.sqrt((audio[:n].reshape(-1, frame) ** 2).mean(1))


def sounds_like(seg, mic, system):
    """True si la envolvente del micro sigue a la del sistema (eco de los altavoces)."""
    pad = max(0, 2 - (seg["end"] - seg["start"])) / 2  # ventana mínima de 2 s
    i, j = max(0, int((seg["start"] - pad) * 50)), int((seg["end"] + pad) * 50)
    m, best = mic[i:j], 0
    for lag in range(-25, 26):
        o = system[i + lag:j + lag] if i + lag >= 0 else system[:0]
        if len(o) == len(m) and len(m) and m.std() and o.std():
            best = max(best, np.corrcoef(m, o)[0, 1])
    return best > 0.65


def words(t):
    return re.findall(r"\w+", t.lower())


def is_echo(seg, others):
    near = [w for o in others if o["start"] < seg["end"] + 6 and o["end"] > seg["start"] - 6 for w in words(o["text"])]
    mine = words(seg["text"])
    if not near or not mine:
        return False
    m = SequenceMatcher(None, mine, near, autojunk=False).get_matching_blocks()
    return sum(x.size for x in m) / len(mine) >= 0.6


def main(folder):
    os.umask(0o077)
    t = time.time()
    audio = folder / "audio"
    others = track(audio / "system.wav", "Otros")
    raw = track(audio / "mic.wav", "Yo")
    env_mic, env_sys = envelope(load(audio / "mic.wav")), envelope(load(audio / "system.wav"))
    mine = [s for s in raw if not (is_echo(s, others) or sounds_like(s, env_mic, env_sys))]
    segs = sorted(others + mine, key=lambda s: s["start"])
    lines = []
    for s in segs:
        m, sec = divmod(int(s["start"]), 60)
        h, m = divmod(m, 60)
        lines.append(f"[{h:02}:{m:02}:{sec:02}] **{s['who']}:** {s['text']}")
    (folder / "transcripcion.md").write_text("\n\n".join(lines) + "\n")
    (folder / "transcripcion.json").write_text(json.dumps(segs, ensure_ascii=False, indent=1))
    print(f"{time.time() - t:.0f}s | Otros: {len(others)} segmentos | Yo: {len(mine)} "
          f"(descartados por eco: {len(raw) - len(mine)})")


if __name__ == "__main__":
    main(Path(sys.argv[1]).expanduser())
