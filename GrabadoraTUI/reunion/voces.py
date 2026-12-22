"""Separa las voces de system.wav y las asigna a la transcripción como Persona 1, 2...

Estado en la carpeta de la reunión:
  voces.json   {"umbral": 0.9, "asignacion": {"<índice de segmento>": "Persona N"}}
  nombres.json {"Persona 2": "Carlos"}   (lo que el usuario ha identificado)
La transcripción conserva en "quien" el original ("Otros") y "who" lleva el nombre mostrado.

uso: python reunion/voces.py <carpeta de la reunión> [umbral]
"""
import json
import os
import re
import sys
import wave
from pathlib import Path

MODELS = Path.home() / ".cache/reunion/models"
THRESHOLD = 0.9      # más bajo = más voces distintas; más alto = junta más
MIN_TURNS = 3        # una voz con menos intervenciones se queda como "Otros"
DOMINANCE = 0.7      # una voz debe cubrir el 70 % de la frase; si hay duda, "Otros"


def diarize(folder, threshold=THRESHOLD):
    import numpy as np
    import sherpa_onnx as so
    folder = Path(folder)
    with wave.open(str(folder / "audio/system.wav")) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2), "se espera WAV 16 kHz mono"
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    config = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(MODELS / "segmentacion.onnx"))),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=str(MODELS / "voz.onnx"), num_threads=4),
        clustering=so.FastClusteringConfig(num_clusters=-1, threshold=threshold))
    turns = so.OfflineSpeakerDiarization(config).process(audio).sort_by_start_time()
    segs = json.loads((folder / "transcripcion.json").read_text())
    raw = {}
    for i, s in enumerate(segs):
        if s.get("quien", s["who"]) != "Otros":
            continue
        overlap = {}
        for t in turns:
            d = min(s["end"], t.end) - max(s["start"], t.start)
            if d > 0:
                overlap[t.speaker] = overlap.get(t.speaker, 0) + d
        if overlap:
            best = max(overlap, key=overlap.get)
            if overlap[best] >= DOMINANCE * sum(overlap.values()):
                raw[i] = best
    sizes = {}
    for v in raw.values():
        sizes[v] = sizes.get(v, 0) + 1
    # Numeración por tamaño: Persona 1 es la que más habla.
    order = [v for v, n in sorted(sizes.items(), key=lambda x: -x[1]) if n >= MIN_TURNS]
    label = {v: f"Persona {k + 1}" for k, v in enumerate(order)}
    assign = {str(i): label[v] for i, v in raw.items() if v in label}
    out = folder / "voces.json"
    out.write_text(json.dumps({"umbral": threshold, "asignacion": assign}, ensure_ascii=False))
    os.chmod(out, 0o600)
    return assign


def names(folder):
    f = Path(folder) / "nombres.json"
    return json.loads(f.read_text()) if f.exists() else {}


def set_name(folder, persona, name):
    """Pone nombre a una voz. Si la cadena está vacía, la deja como estaba."""
    n = names(folder)
    if name.strip():
        n[persona] = name.strip()
    else:
        n.pop(persona, None)
    f = Path(folder) / "nombres.json"
    f.write_text(json.dumps(n, ensure_ascii=False, indent=1))
    os.chmod(f, 0o600)


def label_of(folder, persona):
    return names(folder).get(persona, persona)


def stamp(s):
    m, sec = divmod(int(s["start"]), 60)
    h, m = divmod(m, 60)
    return f"{h:02}:{m:02}:{sec:02}"


def apply(folder):
    """Reescribe transcripcion.json/.md con los nombres (o Persona N) y actualiza resumen.md."""
    folder = Path(folder)
    f = folder / "voces.json"
    if not f.exists():
        return
    assign = json.loads(f.read_text())["asignacion"]
    nom = names(folder)
    segs = json.loads((folder / "transcripcion.json").read_text())
    old_labels = {s["who"] for s in segs}
    for i, s in enumerate(segs):
        s.setdefault("quien", s["who"])
        p = assign.get(str(i))
        s["who"] = nom.get(p, p) if p else s["quien"]
    (folder / "transcripcion.json").write_text(json.dumps(segs, ensure_ascii=False, indent=1))
    (folder / "transcripcion.md").write_text("\n\n".join(
        f"[{stamp(s)}] **{s['who']}:** {s['text']}" for s in segs) + "\n")
    summary = folder / "resumen.md"
    if summary.exists():
        text = summary.read_text()
        for persona, name in nom.items():
            text = re.sub(rf"{re.escape(persona)}(?!\d)", name, text)
        summary.write_text(text)
    return old_labels


def overview(folder, samples=12):
    """Para la TUI: [{persona, nombre, intervenciones, segundos, ejemplos[(hora, texto)]}] de más a menos."""
    folder = Path(folder)
    f = folder / "voces.json"
    if not f.exists():
        return []
    assign = json.loads(f.read_text())["asignacion"]
    segs = json.loads((folder / "transcripcion.json").read_text())
    nom = names(folder)
    groups = {}
    for i, p in sorted(assign.items(), key=lambda x: int(x[0])):
        s = segs[int(i)]
        g = groups.setdefault(p, {"persona": p, "nombre": nom.get(p, ""), "intervenciones": 0, "segundos": 0.0, "ejemplos": []})
        g["intervenciones"] += 1
        g["segundos"] += s["end"] - s["start"]
        if len(s["text"]) > 25:
            g["ejemplos"].append((stamp(s), s["text"]))
    for g in groups.values():
        c = g["ejemplos"]
        n = len(c)
        if n > samples:
            if samples <= 0:
                g["ejemplos"] = []
            elif samples == 1:
                g["ejemplos"] = c[:1]
            else:
                g["ejemplos"] = [c[round(k * (n - 1) / (samples - 1))] for k in range(samples)]
    return sorted(groups.values(), key=lambda g: -g["intervenciones"])


if __name__ == "__main__":
    folder = Path(sys.argv[1]).expanduser()
    a = diarize(folder, float(sys.argv[2]) if len(sys.argv) > 2 else THRESHOLD)
    apply(folder)
    for g in overview(folder):
        print(f"{g['persona']}: {g['intervenciones']} intervenciones, {g['segundos']:.0f} s")
