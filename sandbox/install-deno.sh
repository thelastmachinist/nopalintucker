#!/usr/bin/env bash
# Runs as tf (no root). YouTube now requires yt-dlp to have a JavaScript runtime to unlock media URLs
# (without it: 429 on captions, 403 on audio). Installs the official Deno release into ~/.local/bin.
set -euo pipefail
VER="${DENO_VERSION:-v2.9.8}"
mkdir -p "$HOME/.local/bin"
if [ -x "$HOME/.local/bin/deno" ]; then "$HOME/.local/bin/deno" --version | head -1; exit 0; fi
URL="https://github.com/denoland/deno/releases/download/$VER/deno-x86_64-unknown-linux-gnu.zip"
echo "downloading $URL"
curl -fL --progress-bar "$URL" -o /tmp/deno.zip
"$HOME/venv/bin/python" -c "import zipfile; zipfile.ZipFile('/tmp/deno.zip').extractall('$HOME/.local/bin')"
chmod +x "$HOME/.local/bin/deno"; rm -f /tmp/deno.zip
"$HOME/.local/bin/deno" --version | head -1
