"""Consent-only local enrollment. Run on the mirror with its screen attached."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

from recognition import (cosine, delete_profile, extract_one, load_engine,
                         load_profiles, local_path, save_profile, valid_profile_id)


def enroll(options, base_dir, profile_id, samples_count):
    data_dir = local_path(base_dir, options.get("data_dir", "data/faces"))
    if (data_dir / f"{profile_id}.json").exists():
        raise ValueError("Profil existiert bereits. Erst mit delete ausdrücklich löschen.")
    load_profiles(data_dir)
    cv2, detector, recognizer = load_engine(local_path(base_dir, options.get("models_dir", "models")))
    camera_index = options.get("camera_index", 0)
    if type(camera_index) is not int or not 0 <= camera_index <= 32:
        raise ValueError("camera_index muss eine lokale Kameranummer von 0 bis 32 sein.")
    camera = cv2.VideoCapture(camera_index)
    samples = []
    last_sample = 0.0
    started = time.monotonic()
    print("Nur die einwilligende Person darf im Bild sein. Leicht nach links/rechts schauen.")
    print("Im Kamerafenster LEERTASTE je Aufnahme; ESC bricht ohne Speicherung ab.")
    print("Keine Fotos gespeichert. Gesichtsvektoren sind personenbezogene Daten.")
    try:
        if not camera.isOpened():
            raise RuntimeError("Kamera nicht verfügbar. Spiegeldienst anhalten und Kamera prüfen.")
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        while len(samples) < samples_count:
            if time.monotonic() - started > 180:
                raise RuntimeError("Zeitlimit erreicht; keine Daten gespeichert.")
            ok, frame = camera.read()
            if not ok or frame is None:
                raise RuntimeError("Kamerabild ausgefallen; keine Daten gespeichert.")
            state, embedding = extract_one(frame, detector, recognizer, min_size=80)
            message = "Ein Gesicht, gut sichtbar: SPACE" if embedding is not None else "Genau ein gut sichtbares Gesicht erforderlich"
            cv2.putText(frame, f"{len(samples)}/{samples_count} | {message}", (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
            cv2.imshow("Smart Mirror - lokale Einwilligungsaufnahme", frame)
            key = cv2.waitKey(20) & 0xFF
            if key in (27, ord("q")):
                print("Abgebrochen; keine Daten gespeichert.")
                return False
            if cv2.getWindowProperty("Smart Mirror - lokale Einwilligungsaufnahme", cv2.WND_PROP_VISIBLE) < 1:
                return False
            if key == 32 and embedding is not None and time.monotonic() - last_sample >= 0.75:
                if samples and cosine(samples[0], embedding) < 0.50:
                    print("Aufnahme passt nicht eindeutig zu den bisherigen. Erneut frontal versuchen.")
                    continue
                samples.append(embedding)
                last_sample = time.monotonic()
                print(f"Aufnahme {len(samples)}/{samples_count} erfasst.")
        path = save_profile(data_dir, profile_id, samples, consent=True)
        print(f"Lokales Profil {profile_id} gespeichert ({len(samples)} Vektoren): {path}")
        print("Spiegeldienst wieder starten. Erkennung mit fremden Personen und Fotos prüfen.")
        return True
    finally:
        camera.release()
        cv2.destroyAllWindows()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Lokale Gesichtsprofile, ohne Cloud oder Fotospeicherung.")
    parser.add_argument("--config", default="config.json", help="Konfiguration relativ zu diesem Software-Ordner")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("enroll", help="Eine einwilligende Person am Spiegel aufnehmen")
    add.add_argument("--profile", required=True)
    add.add_argument("--consent", action="store_true", required=True,
                     help="Ich bestätige die ausdrückliche Einwilligung der aufgenommenen Person.")
    add.add_argument("--samples", type=int, default=8)
    remove = commands.add_parser("delete", help="Gesichtsvektoren eines Profils löschen")
    remove.add_argument("--profile", required=True)
    commands.add_parser("list", help="Nur IDs gespeicherter Profile anzeigen")
    args = parser.parse_args(argv)
    base_dir = Path(__file__).resolve().parent
    try:
        config_path = local_path(base_dir, args.config)
        config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
        options = config.get("face", {})
        data_dir = local_path(base_dir, options.get("data_dir", "data/faces"))
        if args.command == "list":
            print("\n".join(load_profiles(data_dir)) or "Keine lokalen Gesichtsprofile.")
            return 0
        valid_profile_id(args.profile)
        if args.command == "delete":
            deleted = delete_profile(data_dir, args.profile)
            print("Gesichtsvektoren gelöscht. Eventuelle Backups separat entfernen." if deleted else "Profil nicht vorhanden.")
            return 0
        if not 3 <= args.samples <= 30:
            raise ValueError("--samples muss zwischen 3 und 30 liegen.")
        return 0 if enroll(options, base_dir, args.profile, args.samples) else 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 2
    except Exception:
        print("Fehler: Kamera oder Vorschaufenster nicht verfügbar. Lokal am Spiegel mit Desktop ausführen; OpenCV prüfen.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
