"""Cliente del MCP de Notion con OAuth. Credenciales en el Llavero de macOS.

uso: python reunion/notion.py login
     python reunion/notion.py upload <carpeta de la reunión>
"""
import asyncio
import json
import re
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import keyring
from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider, TokenStorage
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

URL = "https://mcp.notion.com/mcp"
SERVICE = "reunion-notion-mcp"
PORT = 8765


class Keychain(TokenStorage):
    async def get_tokens(self):
        v = keyring.get_password(SERVICE, "tokens")
        if not v:
            return None
        d = json.loads(v)
        t = OAuthToken.model_validate(d["token"])
        if d.get("expires_at"):
            t.expires_in = int(d["expires_at"] - time.time())
        return t

    async def set_tokens(self, tokens):
        exp = time.time() + tokens.expires_in if tokens.expires_in else None
        keyring.set_password(SERVICE, "tokens", json.dumps(
            {"token": tokens.model_dump(mode="json"), "expires_at": exp}))

    async def get_client_info(self):
        v = keyring.get_password(SERVICE, "client")
        return OAuthClientInformationFull.model_validate_json(v) if v else None

    async def set_client_info(self, info):
        keyring.set_password(SERVICE, "client", info.model_dump_json())


result = {}
done = threading.Event()


class Callback(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urlparse(self.path)
        if u.path != "/callback":
            self.send_error(404)
            return
        q = parse_qs(u.query)
        result.update({k: v[0] for k, v in q.items()})
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("Listo, ya puedes cerrar esta pestaña.".encode())
        done.set()

    def log_message(self, *a):
        pass


class Provider(OAuthClientProvider):
    """El SDK no calcula la caducidad de los tokens leídos del Llavero: mandaba el caducado,
    recibía un 401 y pedía autorizar de nuevo en vez de usar el refresh token."""

    async def _initialize(self):
        await super()._initialize()
        if self.context.current_tokens:
            self.context.update_token_expiry(self.context.current_tokens)


@asynccontextmanager
async def session(interactive=False):
    server = None

    async def redirect(url):
        nonlocal server
        if not interactive:
            raise RuntimeError("La sesión de Notion ha caducado: ejecuta `notion.py login`")
        server = HTTPServer(("127.0.0.1", PORT), Callback)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        subprocess.run(["open", url], check=True)
        print("Esperando a que pulses Permitir...", flush=True)

    async def callback():
        if not await asyncio.to_thread(done.wait, 240):
            raise RuntimeError("No se ha recibido la autorización en 4 minutos")
        if "code" not in result:
            raise RuntimeError(f"Notion no ha autorizado: {result.get('error')}")
        return result["code"], result.get("state")

    auth = Provider(
        server_url=URL, storage=Keychain(), redirect_handler=redirect, callback_handler=callback,
        client_metadata=OAuthClientMetadata(
            client_name="reunion", redirect_uris=[f"http://localhost:{PORT}/callback"],
            grant_types=["authorization_code", "refresh_token"], response_types=["code"],
            token_endpoint_auth_method="none"))
    try:
        async with streamablehttp_client(URL, auth=auth) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                yield s
    finally:
        if server:
            server.shutdown()
            server.server_close()


async def login():
    async with session(interactive=True) as s:
        tools = (await s.list_tools()).tools
        print("Conectado. Herramientas:", ", ".join(t.name for t in tools))


DATA_SOURCE = "f19dc202-8dec-8306-b894-878d8d73bff9"  # Reuniones. Solo se escribe aquí.


def escape(text):
    return re.sub(r"([\\*~`$\[\]<>{}|^])", r"\\\1", text)


def text_of(res):
    out = "".join(c.text for c in res.content if c.type == "text")
    if res.isError:
        raise RuntimeError(out)
    return out


def build(folder):
    segs = json.loads((folder / "transcripcion.json").read_text())
    summary = (folder / "resumen.md").read_text()
    title_line, _, body = summary.partition("\n")
    title = title_line.lstrip("# ").strip()
    manual = folder / "titulo.txt"
    if manual.exists() and manual.read_text().strip():
        title = manual.read_text().strip()
    lines = []
    for s in segs:
        m, sec = divmod(int(s["start"]), 60)
        h, m = divmod(m, 60)
        lines.append(f"`{h:02}:{m:02}:{sec:02}` **{s['who']}:** {escape(s['text'])}")
    content = (body.strip() + '\n\n<toggle heading="h2">Conversación completa\n\n'
               + "\n\n".join(lines) + "\n</toggle>")
    return title, body, lines, content, segs


async def upload(folder):
    title, body, lines, content, segs = build(folder)
    start = datetime.strptime(folder.name[:15], "%Y-%m-%d_%H%M").astimezone()
    end = datetime.fromtimestamp((folder / "audio" / "system.wav").stat().st_mtime).astimezone()
    topics = re.findall(r"^### (.+)$", body, re.M)
    props = {"Nombre": title, "Resumen de IA": "; ".join(topics)[:1900],
             "date:Fecha:start": start.isoformat(timespec="minutes"),
             "date:Fecha:end": end.isoformat(timespec="minutes"), "date:Fecha:is_datetime": 1}
    async with session() as c:
        previous = folder / "notion-pagina.txt"
        if previous.exists() and previous.read_text().strip():
            # Ya se creó en un intento anterior: solo se vuelve a verificar, no se duplica.
            url = previous.read_text().strip()
            page = {"url": url, "id": url.split("?")[0].rstrip("/")[-32:]}
        else:
            out = text_of(await c.call_tool("notion-create-pages", {
                "parent": {"type": "data_source_id", "data_source_id": DATA_SOURCE},
                "pages": [{"properties": props, "content": content}]}))
            page = json.loads(out)["pages"][0]
        print("Página:", page.get("url"))
        # Se guarda antes de verificar: un reintento no debe crear una página duplicada.
        (folder / "notion-pagina.txt").write_text(page.get("url", "") + "\n")
        back = text_of(await c.call_tool("notion-fetch", {"id": page["id"]}))
    stamps = [l.split("`")[1] for l in lines]
    found = re.findall(r"(?:`|<code>)(\d\d:\d\d:\d\d)(?:`|</code>)", back)
    ok = found == stamps and "Conversación completa" in back
    if ok:
        (folder / "notion.url").write_text(page.get("url", "") + "\n")
    print(f"Verificación: {len(found)}/{len(stamps)} intervenciones en Notion ->", "OK" if ok else "INCOMPLETA")
    return ok


async def sync(folder):
    """Regenera el contenido de la página desde los archivos locales (nombres de voces, correcciones) y lo verifica."""
    title, body, lines, content, segs = build(folder)
    f = folder / "notion.url"
    page_id = f.read_text().strip().split("?")[0].rstrip("/")[-32:]
    async with session() as c:
        text_of(await c.call_tool("notion-update-page", {
            "page_id": page_id, "command": "replace_content", "new_str": content}))
        back = text_of(await c.call_tool("notion-fetch", {"id": page_id}))
    stamps = [l.split("`")[1] for l in lines]
    found = re.findall(r"(?:`|<code>)(\d\d:\d\d:\d\d)(?:`|</code>)", back)
    labels = re.findall(r"(?:\*\*|<b>)([^*<]+?):(?:\*\*|</b>)", back)
    ok = found == stamps and labels[-len(segs):] == [s["who"] for s in segs]
    print(f"Verificación: {len(found)}/{len(stamps)} intervenciones y quién habla en Notion ->", "OK" if ok else "INCOMPLETA")
    return ok


async def fix(folder):
    """Sustituye en la página las palabras mal reconocidas (correcciones del vocabulario)."""
    import vocab
    page_id = (folder / "notion.url").read_text().strip().split("?")[0].rstrip("/")[-32:]
    updates = [{"old_str": bad, "new_str": good, "replace_all_matches": True} for bad, good in vocab.load()[1]]
    async with session() as c:
        before = text_of(await c.call_tool("notion-fetch", {"id": page_id}))
        updates = [u for u in updates if u["old_str"] in before]
        if not updates:
            print("Nada que corregir en Notion")
            return
        print(text_of(await c.call_tool("notion-update-page", {
            "page_id": page_id, "command": "update_content", "content_updates": updates}))[:300])
        after = text_of(await c.call_tool("notion-fetch", {"id": page_id}))
    left = [u["old_str"] for u in updates if u["old_str"] in after]
    print("Pendiente tras corregir:", left or "nada")
    if left:
        sys.exit(1)


async def rename(folder):
    f = folder / "notion.url"
    if not f.exists():
        f = folder / "notion-pagina.txt"
    page_id = f.read_text().strip().split("?")[0].rstrip("/")[-32:]
    name = (folder / "titulo.txt").read_text().strip()
    async with session() as c:
        text_of(await c.call_tool("notion-update-page", {
            "page_id": page_id, "command": "update_properties",
            "properties": {"Nombre": name}, "content_updates": []}))


if __name__ == "__main__":
    if sys.argv[1] == "sync":
        sys.exit(0 if asyncio.run(sync(Path(sys.argv[2]).expanduser())) else 1)
    if sys.argv[1] == "fix":
        asyncio.run(fix(Path(sys.argv[2]).expanduser()))
        sys.exit()
    if sys.argv[1] == "rename":
        asyncio.run(rename(Path(sys.argv[2]).expanduser()))
        sys.exit()
    if sys.argv[1] == "upload":
        sys.exit(0 if asyncio.run(upload(Path(sys.argv[2]).expanduser())) else 1)
    asyncio.run(login())
