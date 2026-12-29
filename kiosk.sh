#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
python_bin='.venv/bin/python'
if [[ ! -x "$python_bin" ]]; then
  echo 'Zuerst bash install_pi.sh ausfuehren.' >&2
  exit 1
fi
"$python_bin" -c '
import time, urllib.request
for _ in range(60):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8765/api/health", timeout=1) as r:
            if r.status == 200:
                break
    except OSError:
        pass
    time.sleep(1)
else:
    raise SystemExit("Spiegel-Dienst nicht erreichbar; systemctl --user status smartmirror")
'
exec chromium --kiosk --no-first-run --ozone-platform=wayland \
  --user-data-dir="$PWD/data/chromium-kiosk" http://127.0.0.1:8765
