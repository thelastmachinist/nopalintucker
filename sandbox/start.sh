#!/usr/bin/env bash
# Start everything (safe to run twice): Ollama (local model), the MCP server (tools), the GUI.
# Launched by the Start menu shortcut. All three listen on 127.0.0.1 only.
export PATH="$HOME/.local/bin:$HOME/.local/ollama/bin:$PATH"   # deno (for yt-dlp) + ollama
export OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11535}"
PORT="${TF_PORT:-8765}"
MCP_PORT="${TF_MCP_PORT:-8766}"
listening() { (echo >"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

if command -v ollama >/dev/null && ! listening "${OLLAMA_HOST##*:}"; then
  nohup ollama serve >>"$HOME/ollama.log" 2>&1 &
fi
cd "$HOME/nopalintucker" || exit 1
if ! listening "$MCP_PORT"; then
  nohup "$HOME/venv/bin/python" harness.py mcp --port "$MCP_PORT" >>"$HOME/mcp.log" 2>&1 &
fi
if listening "$PORT"; then exit 0; fi
exec "$HOME/venv/bin/python" harness.py gui --port "$PORT" >>"$HOME/gui.log" 2>&1
