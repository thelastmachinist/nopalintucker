#!/usr/bin/env bash
# Runs as the unprivileged tf user (no root). Installs Ollama's official GitHub release build
# into ~/.local/ollama. The CUDA libraries are bundled; the GPU comes through WSL's /dev/dxg.
set -euo pipefail
VER="${OLLAMA_VERSION:-v0.40.19}"
DEST="$HOME/.local/ollama"
if [ -x "$DEST/bin/ollama" ]; then "$DEST/bin/ollama" --version; exit 0; fi
mkdir -p "$DEST"
URL="https://github.com/ollama/ollama/releases/download/$VER/ollama-linux-amd64.tar.zst"
"$HOME/venv/bin/pip" install -q zstandard
echo "downloading $URL"
curl -fL --progress-bar "$URL" -o "$DEST/ollama.tar.zst"
"$HOME/venv/bin/python" - "$DEST" <<'PY'
import sys, tarfile, zstandard
dest = sys.argv[1]
with open(f"{dest}/ollama.tar.zst", "rb") as f, zstandard.ZstdDecompressor().stream_reader(f) as r, \
        tarfile.open(fileobj=r, mode="r|") as t:
    t.extractall(dest, filter="data")
PY
rm "$DEST/ollama.tar.zst"
"$DEST/bin/ollama" --version || true
