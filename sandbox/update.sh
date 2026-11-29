#!/usr/bin/env bash
# Pull the latest code and dependencies (run inside the sandbox as tf).
set -e
git -C "$HOME/nopalintucker" pull --ff-only
"$HOME/venv/bin/pip" install -q -r "$HOME/nopalintucker/requirements.txt"
