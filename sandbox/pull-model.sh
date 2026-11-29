#!/usr/bin/env bash
# Runs as tf. Starts Ollama on the sandbox-private port if needed and pulls the model.
export PATH="$HOME/.local/ollama/bin:$PATH"
export OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11535}"
MODEL="${TF_LOCAL_MODEL:-hf.co/llmfan46/gemma-4-12B-it-uncensored-heretic-GGUF:Q4_K_M}"
if ! curl -fs "http://$OLLAMA_HOST/api/version" >/dev/null; then
  nohup ollama serve >>"$HOME/ollama.log" 2>&1 &
  for i in $(seq 1 30); do curl -fs "http://$OLLAMA_HOST/api/version" >/dev/null && break; sleep 1; done
fi
ollama pull "$MODEL"
