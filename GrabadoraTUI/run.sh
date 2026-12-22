#!/bin/sh
# Abre la TUI de reunion.
dir="$(cd "$(dirname "$0")" && pwd)"
exec uv run --project "$dir" python "$dir/reunion/tui.py"
