# GrabadoraTUI

Terminal UI para grabar reuniones en macOS (Teams, Zoom, Meet…), transcribirlas **en local**, generar un resumen y subirlo a una base de datos de Notion. Sin bots dentro de la reunión.

La grabación corre en un proceso aparte: cerrar la TUI no la corta.

---

## Qué hace

1. **Captura** el micrófono (*Yo*) y el audio del sistema (*Otros*) en dos pistas, con Core Audio process taps.
2. **Transcribe** en local con `mlx-whisper` (`large-v3-turbo`).
3. **Separa voces** (`Persona 1`, `Persona 2`…) y permite ponerles nombre desde la TUI.
4. **Resume** con `opencode`, solo con modelos gratuitos de una lista blanca.
5. **Sube** el resumen y la conversación completa a Notion (cliente del MCP de Notion, OAuth).

Cada reunión queda en `~/Reuniones/AAAA-MM-DD_HHMM_titulo/`.

---

## Requisitos

| Herramienta         | Versión mínima                                  |
|---------------------|-------------------------------------------------|
| macOS               | 14.2+ (Apple Silicon)                           |
| Python              | 3.12 (lo gestiona `uv`)                         |
| [uv](https://docs.astral.sh/uv/) | cualquiera                         |
| Xcode Command Line Tools | para compilar la captura (`swiftc`)        |
| [opencode](https://opencode.ai)  | para generar el resumen            |

```bash
brew install uv
xcode-select --install
```

---

## Instalación

```bash
git clone https://github.com/ramirfortes/TUI.git
cd TUI/GrabadoraTUI
sh capture/build.sh      # compila capture/build/ReunionCapture.app
```

Las dependencias Python se instalan solas la primera vez que se ejecuta `run.sh`.

En el primer uso macOS pedirá permiso de **micrófono** y de **captura de audio**.

Para conectar con Notion, autoriza una vez en el navegador:

```bash
uv run python reunion/notion.py login
```

---

## Uso

```bash
sh run.sh
```

También se puede abrir con doble clic en `Reunion.command`.

### Teclado

| Tecla | Acción                         |
|-------|--------------------------------|
| `n`   | Nueva grabación                |
| `s`   | Parar                          |
| `p`   | Procesar / reintentar          |
| `r`   | Renombrar reunión              |
| `v`   | Voces: poner nombre a cada persona |
| `d`   | Vocabulario: sugerencias de términos |
| `o`   | Abrir en Notion                |
| `f`   | Abrir carpeta                  |
| `q`   | Salir                          |

### Vocabulario

`~/.config/reunion/vocabulario.txt` guarda términos (pista para Whisper y el resumen) y correcciones con el formato `mal => bien`. Nada entra sin aceptarlo desde la TUI.

---

## Privacidad

- La transcripción y la separación de voces se hacen en el equipo.
- El resumen usa solo modelos gratuitos declarados sin retención ni entrenamiento; si no están disponibles, se para y avisa.
- Las credenciales de Notion se guardan en el Llavero de macOS.
- Informa a los participantes de que la reunión se graba (RGPD) y revisa la política de tu empresa.

> **Nota:** en `reunion/notion.py` el identificador `DATA_SOURCE` apunta a una base de datos concreta de Notion. Cámbialo por el de tu base de datos *Reuniones*.

---

## Estructura del proyecto

```
GrabadoraTUI/
├── reunion/           # Python: TUI, transcripción, voces, resumen y Notion
├── capture/           # Swift: captura de audio (build.sh la compila)
├── run.sh             # Lanza la TUI
├── Reunion.command    # Lanzador con doble clic
├── pyproject.toml     # Dependencias Python
└── README.md          # Este archivo
```

---

## Dependencias

| Paquete        | Uso                                   |
|----------------|---------------------------------------|
| `textual`      | Framework TUI                         |
| `mlx-whisper`  | Transcripción local                   |
| `sherpa-onnx`  | Separación de voces                   |
| `mcp`          | Cliente de Notion                     |
| `keyring`      | Credenciales en el Llavero            |

---

## Licencia

Apache 2.0 — ver [LICENSE](../LICENSE)
