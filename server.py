#!/usr/bin/env python3
"""Local Smart Mirror. Python 3.10+, standard library; camera support is optional.

Run ``python server.py --demo`` for a synthetic, camera-free preview.
Only the three public static assets are served; configuration never is.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import re
import signal
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
PROFILE_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
TIME_LABEL = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
KNOWN_STATUSES = {"disabled", "starting", "ready", "recognized", "unknown", "multiple", "error"}
PUBLIC_MESSAGES = {
    "disabled": "Gesichtserkennung ausgeschaltet",
    "starting": "Gesichtserkennung startet",
    "ready": "Persönliche Ansicht bei Erkennung",
    "recognized": "Persönliche Ansicht aktiv",
    "unknown": "Gastansicht",
    "multiple": "Mehrere Personen · Gastansicht",
    "error": "Erkennung nicht verfügbar · Gastansicht",
}


class ConfigError(ValueError):
    pass


def _text(value: Any, label: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ConfigError(f"{label}: nichtleerer Text mit höchstens {maximum} Zeichen erforderlich.")
    if any(ord(char) < 32 for char in value):
        raise ConfigError(f"{label}: Steuerzeichen sind nicht erlaubt.")
    return value


def _number(value: Any, label: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{label}: Zahl erforderlich.")
    if not math.isfinite(value) or not low <= value <= high:
        raise ConfigError(f"{label}: zulässiger Bereich {low} bis {high}.")
    return value


def validate_config(raw: Any, base_dir: Path = BASE_DIR) -> dict:
    """Validate local config before camera, network or server startup."""
    if not isinstance(raw, dict):
        raise ConfigError("Die Konfiguration muss ein JSON-Objekt sein.")
    cfg = copy.deepcopy(raw)
    mirror = cfg.setdefault("mirror", {})
    face = cfg.setdefault("face", {})
    weather = cfg.setdefault("weather", {})
    profiles = cfg.setdefault("profiles", {})
    for name, item in (("mirror", mirror), ("face", face), ("weather", weather), ("profiles", profiles)):
        if not isinstance(item, dict):
            raise ConfigError(f"{name}: JSON-Objekt erforderlich.")
    _text(mirror.setdefault("title", "Smart Mirror"), "mirror.title", 80)
    timezone = _text(mirror.setdefault("timezone", "Europe/Berlin"), "mirror.timezone", 80)
    if not re.fullmatch(r"[A-Za-z_+-]+(?:/[A-Za-z0-9_+-]+){0,2}", timezone):
        raise ConfigError("mirror.timezone: IANA-Zeitzone wie Europe/Berlin erforderlich.")
    _text(mirror.setdefault("locale", "de-DE"), "mirror.locale", 24)
    if not re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", mirror["locale"]):
        raise ConfigError("mirror.locale: Sprachcode wie de-DE erforderlich.")
    if not isinstance(face.setdefault("enabled", False), bool):
        raise ConfigError("face.enabled muss true oder false sein.")
    _number(face.setdefault("threshold", 0.5), "face.threshold", 0.363, 1)
    _number(face.setdefault("margin", 0.08), "face.margin", 0.01, 0.5)
    for field, default, low, high in (("camera_index", 0, 0, 32), ("stable_frames", 3, 3, 30)):
        value = face.setdefault(field, default)
        if type(value) is not int or not low <= value <= high:
            raise ConfigError(f"face.{field}: Ganzzahl {low} bis {high} erforderlich.")
    for field, default in (("models_dir", "models"), ("data_dir", "data/faces")):
        value = _text(face.setdefault(field, default), f"face.{field}", 240)
        # Validate both path syntaxes so a config stays confined after copying
        # from Windows to a Raspberry Pi. Also reject escaping local symlinks.
        if (PurePosixPath(value).is_absolute() or PureWindowsPath(value).drive
                or PureWindowsPath(value).root or ".." in value.replace("\\", "/").split("/")):
            raise ConfigError(f"face.{field}: relativer Unterordner ohne '..' erforderlich.")
        try:
            base = Path(base_dir).resolve()
            target = (base / value).resolve()
            if target == base or not target.is_relative_to(base):
                raise ConfigError(f"face.{field}: Pfad muss innerhalb des Software-Ordners liegen.")
        except (OSError, RuntimeError, ValueError) as exc:
            if isinstance(exc, ConfigError):
                raise
            raise ConfigError(f"face.{field}: lokaler Datenpfad ist ungültig.") from exc
    if len(profiles) > 20:
        raise ConfigError("Höchstens 20 lokale Profile sind vorgesehen.")
    for profile_id, profile in profiles.items():
        if not isinstance(profile_id, str) or not PROFILE_ID.fullmatch(profile_id):
            raise ConfigError("Profil-IDs: Kleinbuchstabe am Anfang, dann a-z, 0-9, _ oder -, maximal 32 Zeichen.")
        if not isinstance(profile, dict):
            raise ConfigError(f"profiles.{profile_id}: Objekt erforderlich.")
        _text(profile.get("display_name"), f"profiles.{profile_id}.display_name", 60)
        events = profile.setdefault("events", [])
        tasks = profile.setdefault("tasks", [])
        if not isinstance(events, list) or len(events) > 8:
            raise ConfigError(f"profiles.{profile_id}.events: Liste mit höchstens 8 Einträgen erforderlich.")
        if not isinstance(tasks, list) or len(tasks) > 8:
            raise ConfigError(f"profiles.{profile_id}.tasks: Liste mit höchstens 8 Einträgen erforderlich.")
        for event in events:
            if not isinstance(event, dict) or not isinstance(event.get("time"), str) or not TIME_LABEL.fullmatch(event["time"]):
                raise ConfigError(f"profiles.{profile_id}.events: Uhrzeit im Format HH:MM erforderlich.")
            _text(event.get("title"), "Termin-Titel", 120)
        for task in tasks:
            _text(task, "Aufgabe", 160)
    if not isinstance(weather.setdefault("enabled", False), bool):
        raise ConfigError("weather.enabled muss true oder false sein.")
    _text(weather.setdefault("label", "Berlin"), "weather.label", 60)
    _number(weather.setdefault("latitude", 52.5), "weather.latitude", -90, 90)
    _number(weather.setdefault("longitude", 13.4), "weather.longitude", -180, 180)
    _number(weather.setdefault("refresh_minutes", 15), "weather.refresh_minutes", 10, 120)
    return cfg


def load_config(path: Path) -> dict:
    try:
        if path.stat().st_size > 256_000:
            raise ConfigError("Konfigurationsdatei ist zu groß.")
        return validate_config(json.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Konfiguration konnte nicht gelesen werden: {exc}") from exc


def demo_config() -> dict:
    return validate_config({
        "mirror": {"title": "Smart Mirror · Demo", "timezone": "Europe/Berlin", "locale": "de-DE"},
        "face": {"enabled": False}, "weather": {"enabled": False},
        "profiles": {"demo": {"display_name": "Demo", "events": [
            {"time": "09:00", "title": "Beispiel: Tagesplanung"},
            {"time": "18:30", "title": "Beispiel: Zeit für Bewegung"}],
            "tasks": ["Beispiel: Wasserflasche einpacken", "Beispiel: Einen Moment durchatmen"]}},
    })


class DisabledWorker:
    def __init__(self, status: str = "disabled") -> None:
        self.status = status

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def snapshot(self) -> dict:
        return {"status": self.status, "profile_id": None}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Keep weather requests on the explicitly configured official API origin."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class WeatherCache:
    """Optional city-level weather; no client identifiers or face data are sent."""
    def __init__(self, config: dict) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cached: dict | None = None
        self._updated = 0.0

    def start(self) -> None:
        if self.config["enabled"]:
            self._thread = threading.Thread(target=self._run, daemon=True, name="weather")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=0.2)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception:
                # Do not retain old readings after a failed refresh.
                with self._lock:
                    self._cached = None
            self._stop.wait(self.config["refresh_minutes"] * 60)

    def refresh(self) -> None:
        query = urllib.parse.urlencode({
            "latitude": round(self.config["latitude"], 1),
            "longitude": round(self.config["longitude"], 1),
            "current": "temperature_2m,apparent_temperature,weather_code,is_day",
            "timezone": "UTC", "forecast_days": 1,
        })
        req = urllib.request.Request("https://api.open-meteo.com/v1/forecast?" + query,
                                     headers={"User-Agent": "LocalSmartMirror/1.0"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(req, timeout=6) as response:
            data = response.read(128_001)
        if len(data) > 128_000:
            raise ValueError("Weather response too large")
        current = json.loads(data)["current"]
        temperature = _number(current["temperature_2m"], "temperature", -100, 70)
        apparent = _number(current["apparent_temperature"], "apparent", -150, 100)
        code = _number(current["weather_code"], "weather_code", 0, 99)
        result = {"temperature": temperature, "apparent_temperature": apparent,
                  "code": int(code), "label": self.config["label"],
                  "observed_at": str(current.get("time", ""))[:40],
                  "updated_at": int(time.time() * 1000)}
        with self._lock:
            self._cached = result
            self._updated = time.monotonic()

    def snapshot(self) -> dict | None:
        with self._lock:
            if not self._cached or time.monotonic() - self._updated > self.config["refresh_minutes"] * 60 + 60:
                return None
            return dict(self._cached)


class MirrorApplication:
    def __init__(self, config: dict, base_dir: Path = BASE_DIR, demo: bool = False, worker=None):
        self.config = demo_config() if demo else validate_config(config, base_dir)
        self.base_dir = base_dir
        self.demo = demo
        self.weather = WeatherCache(self.config["weather"])
        self.worker = DisabledWorker() if demo else worker
        if self.worker is None:
            if self.config["face"]["enabled"]:
                try:
                    from recognition import RecognitionWorker
                    self.worker = RecognitionWorker(self.config, base_dir)
                except Exception:
                    self.worker = DisabledWorker("error")
                    print("Gesichtserkennung konnte nicht geladen werden; Gastansicht aktiv.", file=sys.stderr)
            else:
                self.worker = DisabledWorker()

    def start(self) -> None:
        try:
            self.worker.start()
        except Exception:
            try:
                self.worker.stop()
            except Exception:
                pass
            self.worker = DisabledWorker("error")
            print("Gesichtserkennung konnte nicht starten; Gastansicht aktiv.", file=sys.stderr)
        self.weather.start()

    def stop(self) -> None:
        try:
            self.worker.stop()
        finally:
            self.weather.stop()

    def state(self) -> dict:
        status, profile_id = "error", None
        if self.demo:
            status, profile_id = "recognized", "demo"
        else:
            try:
                snap = self.worker.snapshot()
                status = snap.get("status", "error")
                if status not in KNOWN_STATUSES:
                    status = "error"
                age = snap.get("age_seconds", None if status == "recognized" else 0)
                if not isinstance(age, (int, float)) or isinstance(age, bool) or not math.isfinite(age) or not 0 <= age <= 2.5:
                    status = "error"
                candidate = snap.get("profile_id")
                if status == "recognized" and isinstance(candidate, str) and PROFILE_ID.fullmatch(candidate):
                    if candidate in self.config["profiles"]:
                        profile_id = candidate
                    else:
                        status = "unknown"
                elif status == "recognized":
                    status = "unknown"
            except Exception:
                status = "error"
        # Never return recognition diagnostics, embeddings, IDs or other profiles.
        profile = self.config["profiles"].get(profile_id) if profile_id else None
        public_profile = None if profile is None else {
            "display_name": profile["display_name"],
            "events": [{"time": event["time"], "title": event["title"]} for event in profile["events"]],
            "tasks": list(profile["tasks"]),
        }
        return {
            "generated_at": int(time.time() * 1000), "valid_for_ms": 2200,
            "demo": self.demo, "mirror": {key: self.config["mirror"][key] for key in ("title", "timezone", "locale")},
            "recognition": {"status": status, "message": "DEMO · Kamera ausgeschaltet" if self.demo else PUBLIC_MESSAGES[status]},
            "profile": public_profile, "weather": self.weather.snapshot(),
            "weather_enabled": self.config["weather"]["enabled"],
        }


class MirrorHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, app: MirrorApplication, port: int = 8765):
        self.app = app
        super().__init__(("127.0.0.1", port), MirrorHandler)


class MirrorHandler(BaseHTTPRequestHandler):
    server_version = "SmartMirror"
    sys_version = ""
    protocol_version = "HTTP/1.0"

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, format, *args) -> None:
        # No persistent access log containing personal or request data.
        pass

    def _headers(self, status: int, mime: str, length: int) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()

    def _send(self, status: int, value: bytes, mime: str = "application/json; charset=utf-8") -> None:
        self._headers(status, mime, len(value))
        self.wfile.write(value)

    def _error(self, status: int, message: str) -> None:
        self._send(status, json.dumps({"error": message}).encode())

    def _authorized_origin(self) -> bool:
        port = self.server.server_address[1]
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed_hosts.update({"127.0.0.1", "localhost"})
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or hosts[0] not in allowed_hosts:
            return False
        origins = self.headers.get_all("Origin", [])
        if len(origins) > 1 or (origins and origins[0] != "http://" + hosts[0]):
            return False
        site = self.headers.get("Sec-Fetch-Site")
        return site not in ("cross-site", "same-site")

    def do_GET(self) -> None:
        if not self._authorized_origin():
            self._error(403, "Lokaler Zugriff erforderlich.")
            return
        # Absolute-form paths, traversal and arbitrary file paths are rejected.
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
            self._error(404, "Nicht gefunden.")
            return
        if parsed.path == "/api/state":
            payload = json.dumps(self.server.app.state(), ensure_ascii=False, allow_nan=False).encode("utf-8")
            self._send(200, payload)
            return
        if parsed.path == "/api/health":
            self._send(200, b'{"ok":true}')
            return
        assets = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/index.html": ("index.html", "text/html; charset=utf-8"),
                  "/style.css": ("style.css", "text/css; charset=utf-8"),
                  "/app.js": ("app.js", "text/javascript; charset=utf-8")}
        target = assets.get(parsed.path)
        if target is None:
            self._error(404, "Nicht gefunden.")
            return
        static_dir = (self.server.app.base_dir / "static").resolve()
        filepath = static_dir / target[0]
        try:
            if filepath.is_symlink() or filepath.resolve().parent != static_dir:
                raise OSError("Invalid static asset")
            payload = filepath.read_bytes()
        except OSError:
            self._error(404, "Nicht gefunden.")
            return
        self._send(200, payload, target[1])

    def _method_not_allowed(self) -> None:
        self._error(405, "Nur GET ist erlaubt.")

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = _method_not_allowed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Lokaler Smart Mirror")
    parser.add_argument("--demo", action="store_true", help="Nur synthetische Daten; keine Kamera oder Wetterabfrage")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--config", type=Path, default=None, help="Lokale JSON-Konfiguration")
    parser.add_argument("--check", action="store_true", help="Konfiguration prüfen; startet weder Kamera noch Server")
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("--port muss zwischen 1024 und 65535 liegen.")
    config_path = args.config or BASE_DIR / "config.json"
    if args.config is None and not config_path.exists():
        config_path = BASE_DIR / "config.example.json"
        if not args.demo:
            print("config.json fehlt: sichere Beispielkonfiguration wird verwendet.")
    try:
        config = demo_config() if args.demo else load_config(config_path)
    except ConfigError as exc:
        print(f"Konfigurationsfehler: {exc}", file=sys.stderr)
        return 2
    if args.check:
        print("Konfiguration ist gültig. Keine Kamera und kein Server gestartet.")
        return 0
    app = MirrorApplication(config, BASE_DIR, demo=args.demo)
    try:
        server = MirrorHTTPServer(app, args.port)
    except OSError as exc:
        print(f"Serverstart fehlgeschlagen: {exc}", file=sys.stderr)
        return 1
    # Run shutdown outside the request/serve loop to avoid a signal deadlock.
    def request_shutdown(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGINT, request_shutdown)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, request_shutdown)
    app.start()
    print(f"Smart Mirror: http://127.0.0.1:{args.port}", flush=True)
    if args.demo:
        print("DEMO: synthetische Inhalte, Kamera aus, Wetter aus.", flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        server.server_close()
        app.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
