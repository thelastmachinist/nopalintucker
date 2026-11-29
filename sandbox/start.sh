#!/usr/bin/env bash
# Start the GUI if it isn't already running. Launched by the Start menu shortcut.
PORT="${TF_PORT:-8765}"
if curl -fs "http://127.0.0.1:$PORT/api/tickets" >/dev/null 2>&1; then exit 0; fi
cd "$HOME/nopalintucker" || exit 1
exec "$HOME/venv/bin/python" harness.py gui --port "$PORT" >>"$HOME/gui.log" 2>&1
