#!/usr/bin/env bash
# Runs as root inside the dedicated `nopalintucker` WSL distro (windows/install.ps1 pipes it in).
# 1) locks the distro away from Windows, 2) creates an unprivileged user, 3) installs the harness.
set -euo pipefail
REPO="${1:-https://github.com/thelastmachinist/nopalintucker.git}"
U=tf
H=/home/$U
export DEBIAN_FRONTEND=noninteractive

echo "== locking down /etc/wsl.conf (takes effect after the distro restarts)"
cat > /etc/wsl.conf <<CONF
# nopalintucker sandbox: no Windows drives, no launching Windows programs, no Windows PATH.
[automount]
enabled = false
mountFsTab = false

[interop]
enabled = false
appendWindowsPath = false

[user]
default = $U

[boot]
systemd = false
CONF

rmdir /mnt/c /mnt/d 2>/dev/null || true  # empty leftovers from first boot

echo "== user '$U' (no password, no sudo)"
id -u $U >/dev/null 2>&1 || useradd -m -s /bin/bash $U

echo "== packages"
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  python3 python3-venv python3-pip git ffmpeg libimage-exiftool-perl ca-certificates curl >/dev/null

echo "== code"
if [ -d $H/nopalintucker/.git ]; then
  sudo -u $U git -C $H/nopalintucker pull --ff-only
else
  sudo -u $U git clone -q "$REPO" $H/nopalintucker
fi

echo "== python env (a few minutes the first time)"
[ -d $H/venv ] || sudo -u $U python3 -m venv $H/venv
sudo -u $U $H/venv/bin/pip install -q --upgrade pip
sudo -u $U $H/venv/bin/pip install -q -r $H/nopalintucker/requirements.txt
sudo -u $U $H/venv/bin/python -m spacy download en_core_web_sm >/dev/null

echo "== local model runner (Ollama, user-level) + model (~8.5 GB the first time)"
sudo -u $U bash $H/nopalintucker/sandbox/install-llm.sh
sudo -u $U bash $H/nopalintucker/sandbox/install-deno.sh
[ "${TF_SKIP_MODEL:-0}" = 1 ] || sudo -u $U bash $H/nopalintucker/sandbox/pull-model.sh

echo "== done"
