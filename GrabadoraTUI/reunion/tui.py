"""TUI de reunion. uso: uv run python reunion/tui.py"""
import re
import subprocess

from textual import on, work
from textual.screen import ModalScreen
from textual.widgets import Input, Label
from textual.app import App
from textual.containers import Horizontal, Vertical
from textual.widgets import DataTable, Footer, Header, Markdown, Static
from textual.containers import VerticalScroll

import core
import vocab
import voces


def meter(level):
    n = min(30, int(float(level) ** 0.5 * 40))
    return "█" * n + "░" * (30 - n)


class Rename(ModalScreen):
    BINDINGS = [("escape", "cancel", "Cancelar")]
    DEFAULT_CSS = """
    Rename { align: center middle; }
    Rename Vertical { width: 80; height: auto; border: round $accent; padding: 1 2; background: $surface; }
    """

    def __init__(self, name):
        super().__init__()
        self.old = name

    def compose(self):
        with Vertical():
            yield Label("Nombre de la reunión (Enter para guardar, Esc para cancelar)")
            yield Input(value=self.old, select_on_focus=False)

    @on(Input.Submitted)
    def submit(self, event):
        self.dismiss(event.value.strip() or None)

    def action_cancel(self):
        self.dismiss(None)


class Vocabulary(ModalScreen):
    BINDINGS = [("a", "accept", "Aceptar"), ("x", "reject", "Rechazar"), ("escape", "close", "Cerrar")]
    DEFAULT_CSS = """
    Vocabulary { align: center middle; }
    Vocabulary Vertical { width: 90%; height: 85%; border: round $accent; padding: 1 2; background: $surface; }
    Vocabulary DataTable { height: 1fr; }
    """

    def __init__(self, suggestions):
        super().__init__()
        self.items = {str(i): s for i, s in enumerate(suggestions)}
        self.accepted_fix = False

    def compose(self):
        with Vertical():
            yield Label("Vocabulario sugerido: [a] aceptar  [x] rechazar (no se vuelve a proponer)  [Esc] cerrar")
            yield DataTable(cursor_type="row")
            yield Footer()

    def on_mount(self):
        t = self.query_one(DataTable)
        t.add_columns("Tipo", "Propuesta", "Veces")
        for k, s in self.items.items():
            label = f"{s['bad']}  →  {s['good']}" if s["kind"] == "fix" else s["good"]
            t.add_row("corrección" if s["kind"] == "fix" else "término", label, str(s["count"]), key=k)
        if not self.items:
            self.query_one(Label).update("No hay sugerencias de vocabulario para esta reunión.")
        t.focus()

    def _current(self):
        t = self.query_one(DataTable)
        if not t.row_count:
            return None, None
        key = t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        return key, self.items[key]

    def _done(self, action):
        key, s = self._current()
        if s:
            action(s)
            self.accepted_fix |= action is vocab.accept and s["kind"] == "fix"
            self.query_one(DataTable).remove_row(key)

    def action_accept(self):
        self._done(vocab.accept)

    def action_reject(self):
        self._done(vocab.reject)

    def action_close(self):
        self.dismiss(self.accepted_fix)


class Voices(ModalScreen):
    BINDINGS = [("n", "name", "Poner nombre"), ("escape", "close", "Cerrar")]
    DEFAULT_CSS = """
    Voices { align: center middle; }
    Voices Vertical { width: 92%; height: 90%; border: round $accent; padding: 1 2; background: $surface; }
    Voices DataTable { height: 40%; }
    Voices VerticalScroll { height: 1fr; border: round $panel; padding: 0 1; }
    Voices Input { margin-top: 1; }
    """

    def __init__(self, folder):
        super().__init__()
        self.folder, self.changed, self.groups = folder, False, []

    def compose(self):
        with Vertical():
            yield Label("Voces de la reunión. Enter: poner nombre (vacío = quitarlo). Dos voces con el mismo nombre se juntan. Esc: cerrar y guardar.")
            yield DataTable(cursor_type="row")
            with VerticalScroll():
                yield Static(id="ejemplos")
            yield Input(placeholder="Nombre de esta voz...", id="nombre")

    def on_mount(self):
        t = self.query_one(DataTable)
        t.add_columns("Voz", "Nombre", "Intervenciones", "Tiempo")
        self.refresh_table()
        self.query_one(Input).display = False
        t.focus()

    def refresh_table(self):
        t = self.query_one(DataTable)
        self.groups = voces.overview(self.folder)
        row = t.cursor_row
        t.clear()
        for g in self.groups:
            t.add_row(g["persona"], g["nombre"] or "—", str(g["intervenciones"]), f"{g['segundos'] / 60:.1f} min", key=g["persona"])
        if self.groups:
            t.move_cursor(row=min(row, len(self.groups) - 1))
        self.show_examples()
        if not self.groups:
            self.query_one("#ejemplos", Static).update("Esta reunión no tiene voces separadas.")

    def show_examples(self):
        t = self.query_one(DataTable)
        if not self.groups or not 0 <= t.cursor_row < len(self.groups):
            return
        g = self.groups[t.cursor_row]
        self.query_one("#ejemplos", Static).update(
            f"{g['persona']}: {len(g['ejemplos'])} frases suyas\n\n" + "\n".join(f"  {h}  {x}" for h, x in g["ejemplos"]))

    @on(DataTable.RowHighlighted)
    def moved(self):
        self.show_examples()

    @on(DataTable.RowSelected)
    def selected_row(self):
        self.action_name()

    def action_name(self):
        if not self.groups:
            return
        box = self.query_one(Input)
        box.value = self.groups[self.query_one(DataTable).cursor_row]["nombre"]
        box.display = True
        box.focus()

    @on(Input.Submitted)
    def named(self, event):
        g = self.groups[self.query_one(DataTable).cursor_row]
        voces.set_name(self.folder, g["persona"], event.value)
        self.changed = True
        event.input.display = False
        self.refresh_table()
        self.query_one(DataTable).focus()

    def action_close(self):
        self.dismiss(self.changed)


class Reunion(App):
    TITLE = "reunion"
    CSS = """
    #estado { height: 5; border: round $panel; padding: 0 1; }
    #estado.rec { border: round $error; }
    #lista { width: 48%; border: round $panel; }
    #visor { width: 52%; border: round $panel; }
    """
    BINDINGS = [("n", "new", "Grabar"), ("s", "stop", "Parar"), ("p", "process", "Procesar / reintentar"),
                ("r", "rename", "Renombrar"), ("v", "voices", "Voces"), ("d", "vocab", "Vocabulario"), ("o", "notion", "Abrir en Notion"), ("f", "folder", "Carpeta"), ("q", "quit", "Salir")]

    def __init__(self):
        super().__init__()
        self.folders, self.shown, self.current = [], None, None

    def compose(self):
        yield Header()
        yield Static(id="estado")
        with Horizontal():
            yield DataTable(id="lista", cursor_type="row")
            with VerticalScroll(id="visor"):
                yield Markdown()
        yield Footer()

    def on_mount(self):
        t = self.query_one(DataTable)
        t.add_column("Fecha", key="fecha")
        t.add_column("Reunión", key="titulo")
        t.add_column("Estado", key="estado")
        t.focus()
        self.current = core.recording()
        self.tick()
        self.set_interval(1, self.tick)

    def selected(self):
        row = self.query_one(DataTable).cursor_row
        return self.folders[row] if 0 <= row < len(self.folders) else None

    def tick(self):
        t = self.query_one(DataTable)
        folders = core.meetings()
        if folders != self.folders:
            self.folders = folders
            t.clear()
            for f in folders:
                n = f.name
                t.add_row(f"{n[8:10]}/{n[5:7]} {n[11:13]}:{n[13:15]}", core.title(f), core.state(f), key=n)
        else:
            for f in folders:
                t.update_cell(f.name, "titulo", core.title(f), update_width=True)
                t.update_cell(f.name, "estado", core.state(f), update_width=True)

        box = self.query_one("#estado", Static)
        rec = core.recording()
        box.set_class(bool(rec), "rec")
        if rec:
            self.current = rec
            st = rec / "audio/status.txt"
            s = st.read_text() if st.exists() else ""
            m = re.search(r"grabando (\d+)s mic=([\d.]+) system=([\d.]+)", s)
            if m:
                secs = int(m[1])
                box.update(f"● GRABANDO  {secs // 3600:02}:{secs // 60 % 60:02}:{secs % 60:02}   {core.title(rec)}\n"
                           f"Yo     {meter(m[2])}\nOtros  {meter(m[3])}")
            else:
                box.update(s.strip() or "Iniciando... (acepta los permisos si macOS los pide)")
        else:
            if self.current:
                done, self.current = self.current, None
                if list((done / "audio").glob("*.wav")):
                    core.launch_process(done)
                    self.notify("Grabación terminada. Procesando...")
            box.update("Listo. Pulsa n para grabar.")
        self.show()

    def show(self):
        f = self.selected()
        p = f / "resumen.md" if f else None
        text = p.read_text() if p and p.exists() else "*Todavía no hay resumen.*"
        if text != self.shown:
            self.shown = text
            self.query_one(Markdown).update(text)

    @on(DataTable.RowHighlighted)
    def highlighted(self):
        self.show()

    def action_new(self):
        if core.recording():
            self.notify("Ya hay una grabación en curso", severity="warning")
            return

        folder = core.start("Reunión")
        self.set_timer(4, lambda: core.keep_awake(folder))
        self.notify("Grabando. Recuerda avisar a los participantes.")

    def action_stop(self):
        rec = core.recording()
        if rec:
            core.stop(rec)
            self.notify("Parando...")
        else:
            self.notify("No se está grabando nada")

    def action_process(self):
        f = self.selected()
        if f and core.state(f) != "grabando":
            core.launch_process(f)
            self.notify(f"Procesando {core.title(f)}")

    def action_rename(self):
        f = self.selected()
        if not f:
            return

        def go(name):
            if name:
                self.rename(f, name)

        self.push_screen(Rename(core.title(f)), go)

    @work(thread=True)
    def rename(self, folder, name):
        try:
            core.rename(folder, name)
        except Exception as e:
            self.call_from_thread(self.notify, str(e), severity="error", timeout=10)
        else:
            self.call_from_thread(self.notify, "Nombre cambiado")

    def action_voices(self):
        f = self.selected()
        if not f or not (f / "voces.json").exists():
            self.notify("Esta reunión todavía no tiene las voces separadas", severity="warning")
            return

        def closed(changed):
            if changed:
                self.apply_voices(f)

        self.push_screen(Voices(f), closed)

    @work(thread=True)
    def apply_voices(self, folder):
        try:
            core.apply_voices(folder)
        except Exception as e:
            self.call_from_thread(self.notify, f"No se pudieron aplicar los nombres: {e}", severity="error", timeout=10)
        else:
            self.call_from_thread(self.notify, "Nombres aplicados en local y en Notion")

    def action_vocab(self):
        f = self.selected()
        if not f or not (f / "transcripcion.json").exists():
            self.notify("Esta reunión todavía no tiene transcripción", severity="warning")
            return

        def closed(fixed):
            if fixed:
                self.fix_meeting(f)

        self.push_screen(Vocabulary(vocab.suggest(f, 30)), closed)

    @work(thread=True)
    def fix_meeting(self, folder):
        try:
            core.fix(folder)
        except Exception as e:
            self.call_from_thread(self.notify, f"No se pudo corregir la reunión: {e}", severity="error", timeout=10)
        else:
            self.call_from_thread(self.notify, "Correcciones aplicadas en local y en Notion")

    def action_notion(self):
        f = self.selected()
        u = f / "notion.url" if f else None
        url = u.read_text().strip() if u and u.exists() else ""
        if url.startswith("https://"):
            subprocess.run(["open", url])
        else:
            self.notify("Esta reunión todavía no está en Notion", severity="warning")

    def action_folder(self):
        f = self.selected()
        if f:
            subprocess.run(["open", str(f)])


if __name__ == "__main__":
    Reunion().run()
