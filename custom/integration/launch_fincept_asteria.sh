#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SYSTEM_PREFIX="/opt/fincept-terminal-community"
PORTABLE_PREFIX="$ROOT_DIR/runtime/fincept-desktop/opt/fincept-terminal-community"
FINCEPT_DB="$HOME/.local/share/com.fincept.terminal.community/data/fincept.db"

if [ -x "$SYSTEM_PREFIX/bin/FinceptTerminal" ]; then
    FINCEPT_PREFIX="$SYSTEM_PREFIX"
elif [ -x "$PORTABLE_PREFIX/bin/FinceptTerminal" ]; then
    FINCEPT_PREFIX="$PORTABLE_PREFIX"
else
    echo "ERROR: FinceptTerminal binary not found in $SYSTEM_PREFIX or $PORTABLE_PREFIX" >&2
    exit 1
fi

# Register Asteria MCP + Agents automatically if FinceptTerminal's DB already exists.
if [ -f "$FINCEPT_DB" ]; then
    "$ROOT_DIR/.venv/bin/python" -m custom.integration.install_into_fincept --runtime-dir "$FINCEPT_PREFIX" >/dev/null
fi

export LD_LIBRARY_PATH="$FINCEPT_PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export QT_PLUGIN_PATH="$FINCEPT_PREFIX/plugins"
export QML2_IMPORT_PATH="$FINCEPT_PREFIX/qml"

exec "$FINCEPT_PREFIX/bin/FinceptTerminal" "$@"
