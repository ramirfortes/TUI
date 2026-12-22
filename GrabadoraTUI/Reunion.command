#!/bin/sh
# Lanzador con doble clic. El PATH incluye Homebrew, donde están uv y opencode.
export PATH="/opt/homebrew/bin:$PATH"
exec "$(cd "$(dirname "$0")" && pwd)/run.sh"
