#!/usr/bin/env bash
# Run on Raspberry Pi OS 64-bit Desktop, as the regular desktop user.
set -euo pipefail
cd -- "$(dirname -- "$0")"
if [[ "$(uname -s)" != Linux ]]; then
  echo 'Dieses Skript ist fuer Raspberry Pi OS / Debian Linux.' >&2
  exit 1
fi
if [[ "${EUID}" -eq 0 ]]; then
  echo 'Als normaler Desktop-Benutzer ausfuehren, nicht mit sudo bash.' >&2
  exit 1
fi
python3 -c 'import sys; assert (3,10) <= sys.version_info[:2] <= (3,13), "Python 3.10 bis 3.13 erforderlich"'
sudo apt update
sudo apt install -y python3-venv libgl1 libglib2.0-0 chromium
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
if [[ ! -f config.json ]]; then
  cp -- config.example.json config.json
fi
chmod 600 config.json
mkdir -p data/faces models
chmod 700 data data/faces
.venv/bin/python download_models.py
.venv/bin/python server.py --check
echo 'Installation abgeschlossen. Die Kamera wurde nicht gestartet.'
echo 'Vorschau: .venv/bin/python server.py --demo'
echo 'Dann Chromium: http://127.0.0.1:8765'
