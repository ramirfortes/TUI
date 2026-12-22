"""Lógica común: iniciar, parar, procesar y listar reuniones.

El procesado se ejecuta en un proceso aparte: python reunion/core.py process <carpeta>
"""
import os
import re
import signal
import subprocess
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "capture/build/ReunionCapture.app"
BASE = Path.home() / "Reuniones"


def alive(pidfile):
    try:
        pid = int(pidfile.read_text())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def recording():
    for p in BASE.glob("*/audio/capture.pid"):
        if alive(p):
            return p.parent.parent
    return None


def start(title):
    if recording():
        raise RuntimeError("Ya hay una grabación en curso")
    slug = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-") or "reunion"
    folder = BASE / f"{datetime.now():%Y-%m-%d_%H%M}_{slug}"
    n = 2
    while folder.exists():
        folder = folder.with_name(f"{folder.name}-{n}")
        n += 1
    (folder / "audio").mkdir(parents=True, mode=0o700)
    subprocess.run(["open", "-n", "-a", str(APP), "--args", "--out", str(folder / "audio")], check=True)
    return folder


def stop(folder):
    pid = alive(folder / "audio/capture.pid")
    if pid:
        os.kill(pid, signal.SIGINT)


def keep_awake(folder):
    pid = alive(folder / "audio/capture.pid")
    if pid:
        subprocess.Popen(["caffeinate", "-i", "-w", str(pid)], start_new_session=True)


def set_state(folder, text):
    (folder / "estado.txt").write_text(text + "\n")


def state(folder):
    if alive(folder / "audio/capture.pid"):
        return "grabando"
    f = folder / "estado.txt"
    text = f.read_text().strip() if f.exists() else ""
    if alive(folder / "proceso.pid"):
        return text or "procesando"
    if (folder / "notion.url").exists():
        return "en Notion"
    if text.startswith("error"):
        return text
    return "pendiente"


def title(folder):
    """Título del resumen cuando ya existe; hasta entonces, el de la carpeta."""
    try:
        manual = (folder / "titulo.txt").read_text().strip()
        if manual:
            return manual
    except OSError:
        pass
    try:
        with open(folder / "resumen.md") as f:
            line = f.readline()
        if line.startswith("# ") and line[2:].strip():
            return line[2:].strip()
    except OSError:
        pass
    return folder.name[16:]


def rename(folder, name):
    """Cambia el título en local y, si la reunión ya está subida, también en Notion."""
    (folder / "titulo.txt").write_text(name + "\n")
    summary = folder / "resumen.md"
    if summary.exists():
        first, sep, rest = summary.read_text().partition("\n")
        if first.startswith("# "):
            summary.write_text(f"# {name}{sep}{rest}")
    if (folder / "notion-pagina.txt").exists() or (folder / "notion.url").exists():
        r = subprocess.run([sys.executable, str(HERE / "notion.py"), "rename", str(folder)],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=90)
        if r.returncode:
            err = (r.stderr.strip().splitlines() or ["error desconocido"])[-1]
            raise RuntimeError(f"Cambiado en local, pero no en Notion: {err}")


def fix(folder):
    """Aplica las correcciones del vocabulario a una reunión ya hecha, también en su página de Notion."""
    import vocab
    fixes = vocab.load()[1]
    for name in ("transcripcion.json", "transcripcion.md", "resumen.md", "titulo.txt"):
        f = folder / name
        if f.exists():
            old = f.read_text()
            if (new := vocab.fix(old, fixes)) != old:
                f.write_text(new)
    if (folder / "notion.url").exists():
        subprocess.run([sys.executable, str(HERE / "notion.py"), "fix", str(folder)], check=True)


def apply_voices(folder):
    """Aplica nombres de voces a los archivos locales y a la página de Notion."""
    import voces
    voces.apply(folder)
    if (folder / "notion.url").exists():
        subprocess.run([sys.executable, str(HERE / "notion.py"), "sync", str(folder)], check=True)


def meetings():
    if not BASE.exists():
        return []
    return sorted((d for d in BASE.iterdir() if (d / "audio").is_dir()), reverse=True)


def launch_process(folder):
    if alive(folder / "proceso.pid"):
        return
    with open(folder / "reunion.log", "a") as log:
        p = subprocess.Popen([sys.executable, str(HERE / "core.py"), "process", str(folder)],
                             stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    (folder / "proceso.pid").write_text(str(p.pid))


def process(folder):
    os.umask(0o077)
    audio = folder / "audio"
    steps = []
    if list(audio.glob("*.caf")):
        steps.append(("recuperando audio", [str(APP / "Contents/MacOS/capture"), "--recover", str(audio)]))
    if not (folder / "transcripcion.json").exists():
        steps.append(("transcribiendo", [sys.executable, str(HERE / "transcribe.py"), str(folder)]))
    steps.append(("traduciendo", [sys.executable, str(HERE / "translate.py"), str(folder)]))
    if not (folder / "voces.json").exists():
        steps.append(("separando voces", [sys.executable, str(HERE / "voces.py"), str(folder)], True))
    if not (folder / "resumen.md").exists():
        steps.append(("resumiendo", [sys.executable, str(HERE / "summary.py"), str(folder)]))
    if not (folder / "notion.url").exists():
        steps.append(("subiendo a Notion", [sys.executable, str(HERE / "notion.py"), "upload", str(folder)]))
    try:
        for name, cmd, *optional in steps:
            set_state(folder, name)
            if subprocess.run(cmd).returncode:
                if optional:  # sin voces separadas la reunión sigue adelante, con "Otros"
                    print(f"AVISO: {name} ha fallado; se continúa sin ello", flush=True)
                    continue
                set_state(folder, f"error {name}")
                sys.exit(1)
        set_state(folder, "en Notion")
    finally:
        (folder / "proceso.pid").unlink(missing_ok=True)


if __name__ == "__main__" and sys.argv[1] == "process":
    process(Path(sys.argv[2]))
elif __name__ == "__main__" and sys.argv[1] == "fix":
    fix(Path(sys.argv[2]).expanduser())
