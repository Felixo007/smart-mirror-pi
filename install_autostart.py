"""Set up desktop-user autostart on Raspberry Pi OS with labwc.

Creates a user service and adds exactly one marked labwc launch line.
Existing files are backed up before a change. Does not start the camera now.
"""
import datetime
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


def main():
    if sys.platform != 'linux' or os.geteuid() == 0:
        raise SystemExit('Auf dem Pi als normaler Desktop-Benutzer ausfuehren.')
    root = Path(__file__).resolve().parent
    python = root / '.venv/bin/python'
    if not python.is_file():
        raise SystemExit('Zuerst bash install_pi.sh ausfuehren.')
    if any(c in str(root) for c in '\n\r%'):
        raise SystemExit('Installationspfad darf keine Zeilenumbrueche oder %-Zeichen enthalten.')
    def unit_quote(value):
        return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'
    unit = '\n'.join([
        '[Unit]', 'Description=Local Smart Mirror', '', '[Service]', 'Type=simple',
        'WorkingDirectory=' + unit_quote(root),
        'ExecStart=' + unit_quote(python) + ' ' + unit_quote(root / 'server.py'),
        'Restart=on-failure', 'RestartSec=5', 'UMask=0077', 'NoNewPrivileges=true',
        '', '[Install]', 'WantedBy=default.target', ''
    ])
    cfg = Path.home() / '.config'
    unit_path = cfg / 'systemd/user/smartmirror.service'
    autostart = cfg / 'labwc/autostart'
    base = autostart if autostart.exists() else Path('/etc/xdg/labwc/autostart')
    previous = base.read_text() if base.exists() else ''
    marker = '# smartmirror-kiosk'
    previous = '\n'.join(line for line in previous.splitlines() if marker not in line)
    updated = previous.rstrip() + '\n' + 'bash ' + shlex.quote(str(root / 'kiosk.sh')) + ' & ' + marker + '\n'
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    for path, text in [(unit_path, unit), (autostart, updated)]:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.read_text() == text:
            continue
        if path.exists():
            shutil.copy2(path, path.with_name(path.name + '.backup-' + stamp))
        path.write_text(text)
    subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', '--user', 'enable', 'smartmirror.service'], check=True)
    print('Autostart eingerichtet. Dienst startet bei der naechsten Benutzeranmeldung.')
    print('Jetzt starten: systemctl --user start smartmirror')
    print('Rueckgaengig: systemctl --user disable --now smartmirror')
    print('Danach die Zeile mit # smartmirror-kiosk aus ~/.config/labwc/autostart entfernen.')
    print('Automatische Desktop-Anmeldung bitte in Raspberry-Pi-Konfiguration einstellen.')


if __name__ == '__main__':
    main()
