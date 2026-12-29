"""Local household face recognition. No images are stored or transmitted.

This selects a display profile only: SFace is not liveness detection or a lock.
OpenCV API reference: https://docs.opencv.org/4.13.0/d0/dd4/tutorial_dnn_face.html
The 0.50 cosine threshold is a conservative project default, not a measured
accuracy promise. Calibrate with consenting household members in actual light.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time

DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
RECOGNIZER_FILE = "face_recognition_sface_2021dec.onnx"
MODEL_ID = "opencv-sface-2021dec"
DIMENSIONS = 128
MAX_AGE_SECONDS = 2.0
PROFILE_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z", re.ASCII)


def valid_profile_id(value):
    if not isinstance(value, str) or not PROFILE_RE.fullmatch(value):
        raise ValueError("Profil-ID: 1–32 Zeichen, beginnend mit a-z, danach a-z, 0-9, _ oder -.")
    return value


def local_path(base_dir, value):
    base = Path(base_dir).resolve()
    if not isinstance(value, str) or not value:
        raise ValueError("Lokaler Datenpfad fehlt.")
    result = (base / value).resolve()
    if result == base or not result.is_relative_to(base):
        raise ValueError("Modell- und Datenpfade müssen innerhalb des Software-Ordners liegen.")
    return result


def normalized(values):
    if not isinstance(values, (list, tuple)) or not all(type(v) in (int, float) for v in values):
        raise ValueError("Ungültiger Gesichtsvektor.")
    values = [float(v) for v in values]
    if len(values) != DIMENSIONS or not all(math.isfinite(v) for v in values):
        raise ValueError("Ungültiger Gesichtsvektor.")
    norm = math.sqrt(sum(v * v for v in values))
    if not math.isfinite(norm) or norm < 1e-10:
        raise ValueError("Leerer Gesichtsvektor.")
    return [v / norm for v in values]


def cosine(first, second):
    return sum(a * b for a, b in zip(first, second))


def load_profiles(data_dir):
    """Read versioned JSON, never pickle or photographs. Invalid data fails closed."""
    data_dir = Path(data_dir).resolve()
    if not data_dir.exists():
        return {}
    profiles = {}
    paths = sorted(data_dir.glob("*.json"))
    if len(paths) > 30:
        raise ValueError("Maximal 30 lokale Gesichtsprofile unterstützt.")
    for path in paths:
        valid_profile_id(path.stem)
        if path.is_symlink() or path.stat().st_size > 200_000:
            raise ValueError("Ungültige lokale Profildatei.")
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError("Ungültiges Profilformat.")
        if (document.get("schema_version") != 1 or document.get("model") != MODEL_ID
                or document.get("consent") is not True or document.get("profile_id") != path.stem):
            raise ValueError("Profilformat oder lokale Einwilligung ungültig.")
        samples = document.get("embeddings")
        if not isinstance(samples, list) or not 3 <= len(samples) <= 30:
            raise ValueError("Ein Profil benötigt 3–30 Gesichtsvektoren.")
        profiles[path.stem] = [normalized(sample) for sample in samples]
    return profiles


def save_profile(data_dir, profile_id, samples, *, consent=False):
    """Create a profile without silently replacing an existing enrollment."""
    valid_profile_id(profile_id)
    if consent is not True:
        raise ValueError("Explizite Einwilligung ist erforderlich (--consent).")
    if not 3 <= len(samples) <= 30:
        raise ValueError("3–30 Aufnahmen erforderlich.")
    samples = [normalized(sample) for sample in samples]
    data_dir = Path(data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        data_dir.chmod(0o700)
    path = data_dir / f"{profile_id}.json"
    # O_EXCL refuses existing files and symbolic links, so enrollment cannot
    # accidentally replace another household member's data.
    document = {"schema_version": 1, "model": MODEL_ID, "profile_id": profile_id,
                "consent": True, "enrolled_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "embeddings": samples}
    payload = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    # Write fully first, then hard-link exclusively. Other readers never see
    # partially written JSON; same-filesystem hardlinks work on Linux/NTFS.
    fd, temp_name = tempfile.mkstemp(prefix=".enrollment-", dir=data_dir)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def delete_profile(data_dir, profile_id):
    valid_profile_id(profile_id)
    path = Path(data_dir).resolve() / f"{profile_id}.json"
    if path.is_symlink():
        raise ValueError("Symbolische Profillinks werden nicht verarbeitet.")
    if not path.exists():
        return False
    path.unlink()
    return True


def choose_profile(embedding, profiles, threshold=0.50, margin=0.08):
    embedding = normalized(embedding)
    scores = []
    for profile_id, samples in profiles.items():
        # Average over all consent-enrolled samples: one outlier does not win.
        score = sum(cosine(embedding, sample) for sample in samples) / len(samples)
        scores.append((score, profile_id))
    scores.sort(reverse=True)
    if not scores or scores[0][0] < threshold:
        return None
    if len(scores) > 1 and scores[0][0] - scores[1][0] < margin:
        return None
    return scores[0][1]


def load_engine(models_dir):
    """Lazy import: disabled/demo operation needs neither OpenCV nor NumPy."""
    models_dir = Path(models_dir)
    if not all((models_dir / name).is_file() for name in (DETECTOR_FILE, RECOGNIZER_FILE)):
        raise RuntimeError("Gesichtsmodelle fehlen. Zuerst python download_models.py ausführen.")
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("OpenCV fehlt. requirements.txt in der virtuellen Umgebung installieren.") from exc
    version = tuple(int(n) for n in cv2.__version__.split(".")[:2])
    if not (version >= (4, 8) and version < (5, 0)):
        raise RuntimeError("Dieses Projekt benötigt OpenCV 4.8–4.13; requirements.txt installieren.")
    detector = cv2.FaceDetectorYN.create(str(models_dir / DETECTOR_FILE), "", (640, 480), 0.9, 0.3, 5000)
    recognizer = cv2.FaceRecognizerSF.create(str(models_dir / RECOGNIZER_FILE), "")
    return cv2, detector, recognizer


def extract_one(frame, detector, recognizer, min_size=64):
    detector.setInputSize((frame.shape[1], frame.shape[0]))
    _, faces = detector.detect(frame)
    if faces is None or len(faces) == 0:
        return "ready", None
    if len(faces) != 1:
        return "multiple", None
    face = faces[0]
    if min(float(face[2]), float(face[3])) < min_size:
        return "unknown", None
    aligned = recognizer.alignCrop(frame, face)
    features = recognizer.feature(aligned)
    return "candidate", normalized(features.reshape(-1).tolist())


class RecognitionWorker:
    def __init__(self, config: dict, base_dir: Path):
        self.options = dict(config.get("face", config))
        self.base_dir = Path(base_dir).resolve()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._candidate = None
        self._count = 0
        self._last_observation = 0.0
        self._state = {"status": "disabled", "profile_id": None, "message": "Gesichtserkennung deaktiviert."}
        self._updated_at = time.monotonic()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        if self.options.get("enabled", False) is not True:
            return
        self._stop.clear()
        self._candidate, self._count = None, 0
        self._publish("starting", None, "Gesichtserkennung startet.")
        self._thread = threading.Thread(target=self._run, name="local-face-recognition", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        with self._lock:
            self._state = {"status": "disabled", "profile_id": None, "message": "Gesichtserkennung angehalten."}
            self._updated_at = time.monotonic()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)

    def snapshot(self):
        with self._lock:
            state = dict(self._state)
            age = max(0.0, time.monotonic() - self._updated_at)
        if state["status"] in {"recognized", "ready", "unknown", "multiple"}:
            if age > MAX_AGE_SECONDS or (self._thread is not None and not self._thread.is_alive()):
                state = {"status": "error", "profile_id": None,
                         "message": "Kein aktuelles Kamerasignal; allgemeine Ansicht."}
        state["age_seconds"] = round(age, 3)
        return state

    def _publish(self, status, profile_id, message):
        with self._lock:
            if self._stop.is_set():
                return
            self._state = {"status": status,
                           "profile_id": profile_id if status == "recognized" else None,
                           "message": message}
            self._updated_at = time.monotonic()

    def _observation(self, status, profile_id=None):
        now = time.monotonic()
        if now - self._last_observation > MAX_AGE_SECONDS:
            self._candidate, self._count = None, 0
        self._last_observation = now
        if status != "candidate" or profile_id is None:
            self._candidate, self._count = None, 0
            messages = {"ready": "Bereit; kein Gesicht im Bild.",
                        "multiple": "Mehrere Personen; allgemeine Ansicht.",
                        "unknown": "Kein eindeutiges Profil; allgemeine Ansicht."}
            self._publish(status if status in messages else "unknown", None, messages.get(status, messages["unknown"]))
            return
        if self._candidate == profile_id:
            self._count += 1
        else:
            self._candidate, self._count = profile_id, 1
        stable = max(3, int(self.options.get("stable_frames", 3)))
        if self._count >= stable:
            self._publish("recognized", profile_id, "Lokales Profil erkannt.")
        else:
            self._publish("unknown", None, "Profil wird geprüft; allgemeine Ansicht.")

    def _run(self):
        camera = None
        try:
            threshold = float(self.options.get("threshold", 0.50))
            margin = float(self.options.get("margin", 0.08))
            if not (math.isfinite(threshold) and 0.363 <= threshold <= 1.0
                    and math.isfinite(margin) and 0.01 <= margin <= 0.5):
                raise ValueError("Gesichtsschwelle muss 0.363–1.0 und Abstand 0.01–0.5 sein.")
            camera_index = self.options.get("camera_index", 0)
            if type(camera_index) is not int or not 0 <= camera_index <= 32:
                raise ValueError("camera_index muss eine lokale Kameranummer von 0 bis 32 sein.")
            stable_frames = self.options.get("stable_frames", 3)
            if type(stable_frames) is not int or not 3 <= stable_frames <= 30:
                raise ValueError("stable_frames muss zwischen 3 und 30 liegen.")
            models_dir = local_path(self.base_dir, self.options.get("models_dir", "models"))
            data_dir = local_path(self.base_dir, self.options.get("data_dir", "data/faces"))
            if not load_profiles(data_dir):
                raise RuntimeError("Noch kein lokales Gesichtsprofil. Zuerst recognition_cli.py enroll verwenden.")
            cv2, detector, recognizer = load_engine(models_dir)
            if self._stop.is_set():
                return
            camera = cv2.VideoCapture(camera_index)
            if not camera.isOpened():
                raise RuntimeError("Kamera nicht verfügbar. USB-Anschluss, Kameranummer und andere Kamera-Apps prüfen.")
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            while not self._stop.is_set():
                started = time.monotonic()
                ok, frame = camera.read()
                if not ok or frame is None:
                    raise RuntimeError("Kamerabild ausgefallen. Kamera prüfen und Dienst neu starten.")
                status, embedding = extract_one(frame, detector, recognizer)
                # Rereading makes deletion/revocation effective on the next frame.
                profiles = load_profiles(data_dir)
                profile_id = choose_profile(embedding, profiles, threshold, margin) if embedding is not None else None
                if time.monotonic() - started > MAX_AGE_SECONDS:
                    self._observation("unknown")
                else:
                    self._observation(status, profile_id)
                self._stop.wait(max(0.0, 0.17 - (time.monotonic() - started)))
        except (ValueError, RuntimeError) as exc:
            self._publish("error", None, str(exc))
        except Exception:
            # Never return embeddings, frame data, or environment information.
            self._publish("error", None, "Gesichtserkennung fehlgeschlagen. Modelle, Profildateien und OpenCV-Installation prüfen.")
        finally:
            if camera is not None:
                camera.release()
