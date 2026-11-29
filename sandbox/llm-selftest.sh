#!/usr/bin/env bash
# Quick check that the local model answers and emits a native tool call. Runs as tf.
export PATH="$HOME/.local/ollama/bin:$PATH" OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11535}"
MODEL="${TF_LOCAL_MODEL:-hf.co/llmfan46/gemma-4-12B-it-uncensored-heretic-GGUF:Q4_K_M}"
time curl -s "http://$OLLAMA_HOST/api/chat" -d '{
  "model": "'"$MODEL"'", "stream": false, "keep_alive": "5m",
  "messages": [{"role": "user", "content": "How many open tickets are there? Use the tool."}],
  "tools": [{"type": "function", "function": {"name": "list_tickets", "description": "List investigation tickets",
    "parameters": {"type": "object", "properties": {"status": {"type": "string"}}, "required": []}}}]
}' | python3 -c 'import json,sys; m=json.load(sys.stdin)["message"]; print("tool_calls:", m.get("tool_calls")); print("content:", m.get("content","")[:200])'
ollama ps
