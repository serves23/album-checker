#!/usr/bin/env bash
# Double-click runnable on macOS to launch the cover checker dialog.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PY_BIN="/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"
if [ -x "$PY_BIN" ]; then
  exec "$PY_BIN" "$SCRIPT_DIR/find_missing_covers.py"
else
  exec python3 "$SCRIPT_DIR/find_missing_covers.py"
fi
