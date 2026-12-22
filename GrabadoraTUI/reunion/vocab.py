"""Vocabulario propio: ~/.config/reunion/vocabulario.txt (ver el archivo para el formato).

Además propone términos y correcciones nuevas a partir de cada reunión; nada entra sin que el usuario lo acepte.
"""
import json
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

DIR = Path.home() / ".config/reunion"
FILE = DIR / "vocabulario.txt"
REJECTED = DIR / "rechazados.txt"
PROMPT_CHARS = 500  # Whisper admite unos 220 tokens de pista; más largo empeora la transcripción.


def load():
    """Devuelve (términos, correcciones) donde correcciones es una lista de (mal, bien)."""
    terms, fixes = [], []
    if FILE.exists():
        for line in FILE.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=>" in line:
                bad, good = (x.strip() for x in line.split("=>", 1))
                if bad and good:
                    fixes.append((bad, good))
            else:
                terms.append(line)
    return terms, fixes


def fix(text, fixes=None):
    for bad, good in load()[1] if fixes is None else fixes:
        text = re.sub(rf"(?<!\w){re.escape(bad)}(?!\w)", good, text, flags=re.I)
    return text


def prompt():
    """Pista para Whisper. Si no caben todos los términos, se prefieren los añadidos más recientemente."""
    chosen, size = [], 0
    for t in reversed(load()[0]):
        if size + len(t) + 2 > PROMPT_CHARS:
            break
        chosen.append(t)
        size += len(t) + 2
    return "Reunión técnica de sistemas informáticos. Vocabulario: " + ", ".join(reversed(chosen)) + "." if chosen else None


# ---------- sugerencias ----------

def rejected():
    return set(REJECTED.read_text().splitlines()) if REJECTED.exists() else set()


def _append(path, line):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(line + "\n")


def accept(s):
    _append(FILE, f"{s['bad']} => {s['good']}" if s["kind"] == "fix" else s["good"])


def reject(s):
    _append(REJECTED, s["key"])


def _candidates(text):
    """Palabras que parecen términos técnicos: siglas, CamelCase y nombres propios fuera de inicio de frase."""
    found = Counter()
    for sentence in re.split(r"(?<=[.!?¿¡:])\s+|\n+|\]\s*|\*\*", text):
        words = re.findall(r"[\wÁÉÍÓÚÑáéíóúñ][\wÁÉÍÓÚÑáéíóúñ.+#-]*", sentence)
        for i, w in enumerate(words):
            w = w.strip(".-")
            if len(w) < 3 and not (w.isupper() and len(w) == 2):
                continue
            acronym = w.isupper() and len(w) <= 6 and w.isalpha()
            camel = bool(re.search(r"[a-záéíóúñ][A-Z]", w)) or bool(re.search(r"\d", w) and re.search(r"[A-Za-z]", w))
            proper = w[0].isupper() and w[1:].islower() and i > 0
            if acronym or camel or proper:
                found[w] += 1
    return found


def suggest(folder, limit=15):
    """Devuelve sugerencias [{kind: 'term'|'fix', good, bad?, count, key}] para una reunión."""
    folder = Path(folder)
    terms, fixes = load()
    known = {t.lower() for t in terms} | {b.lower() for b, _ in fixes} | {g.lower() for _, g in fixes}
    skip = {r.lower() for r in rejected()}
    segments = json.loads((folder / "transcripcion.json").read_text())
    spoken = _candidates("\n".join(s["text"] for s in segments))
    written = _candidates((folder / "resumen.md").read_text()) if (folder / "resumen.md").exists() else Counter()
    out = []
    for w, n in (spoken + written).items():
        low = w.lower()
        if low in known or f"term:{low}" in skip:
            continue
        # ¿Se parece mucho a un término ya conocido? Entonces es más probable un error de transcripción.
        close = [t for t in terms if t.lower() != low and SequenceMatcher(None, low, t.lower()).ratio() >= 0.66
                 and abs(len(t) - len(w)) <= 1 and (w.isupper() or w[0].isupper())]
        if close and spoken[w] and f"fix:{low}>{close[0].lower()}" not in skip:
            out.append({"kind": "fix", "bad": w, "good": close[0], "count": spoken[w], "key": f"fix:{low}>{close[0].lower()}"})
        elif n >= 2 or w.isupper() or re.search(r"[a-z][A-Z]", w):
            out.append({"kind": "term", "good": w, "count": n, "key": f"term:{low}"})
    out.sort(key=lambda s: (s["kind"] != "fix", -s["count"], s["good"]))
    return out[:limit]
