"""Download fixed official OpenCV models with SHA-256 and exact size checks.

Run locally when installing: python download_models.py
No images, embeddings or other local data are uploaded. This downloads ~39 MB.
Model SHA-256 values are Git LFS object IDs at the pinned official commit.
Sources: https://github.com/opencv/opencv_zoo
YuNet: MIT, Copyright (c) 2020 Shiqi Yu.
SFace: Apache-2.0, https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface
The complete upstream licenses are downloaded and verified alongside the models.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import urllib.request

from recognition import local_path

COMMIT = "47534e27c9851bb1128ccc0102f1145e27f23f98"
RAW = f"https://raw.githubusercontent.com/opencv/opencv_zoo/{COMMIT}/models"
MEDIA = f"https://media.githubusercontent.com/media/opencv/opencv_zoo/{COMMIT}/models"
ASSETS = [
    {"name": "LICENSE-YuNet.txt", "url": f"{RAW}/face_detection_yunet/LICENSE",
     "sha256": "c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958", "size": None},
    {"name": "LICENSE-SFace.txt", "url": f"{RAW}/face_recognition_sface/LICENSE",
     "sha256": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30", "size": None},
    {"name": "face_detection_yunet_2023mar.onnx",
     "url": f"{MEDIA}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
     "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4", "size": 232589},
    {"name": "face_recognition_sface_2021dec.onnx",
     "url": f"{MEDIA}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
     "sha256": "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79", "size": 38696353},
]


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_asset(asset, directory):
    destination = Path(directory) / asset["name"]
    if destination.is_symlink():
        raise ValueError("Symbolische Modelllinks werden nicht überschrieben.")
    if destination.exists() and sha256_file(destination) == asset["sha256"]:
        print(f"Bereits geprüft: {asset['name']}")
        return
    print(f"Lade und prüfe: {asset['name']}")
    fd, temp_name = tempfile.mkstemp(prefix=".download-", dir=directory)
    temp_path = Path(temp_name)
    digest = hashlib.sha256()
    total = 0
    try:
        with os.fdopen(fd, "wb") as stream:
            request = urllib.request.Request(asset["url"], headers={"User-Agent": "LocalSmartMirrorInstaller/1.0"})
            with urllib.request.urlopen(request, timeout=60) as response:
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > (asset["size"] or 100_000):
                        raise ValueError(f"Unerwartete Dateigröße: {asset['name']}")
                    stream.write(chunk)
                    digest.update(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        if (asset["size"] is not None and total != asset["size"]) or digest.hexdigest() != asset["sha256"]:
            raise ValueError(f"Prüfsumme/Größe stimmt nicht: {asset['name']}; Download verworfen.")
        os.replace(temp_path, destination)
    finally:
        temp_path.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offizielle YuNet- und SFace-Modelle mit Prüfsummen herunterladen.")
    parser.add_argument("--config", default="config.json")
    args = parser.parse_args(argv)
    base_dir = Path(__file__).resolve().parent
    try:
        config_path = local_path(base_dir, args.config)
        config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
        directory = local_path(base_dir, config.get("face", {}).get("models_dir", "models"))
        directory.mkdir(parents=True, exist_ok=True)
        for asset in ASSETS:
            download_asset(asset, directory)
        attribution = (f"OpenCV Zoo, commit {COMMIT}\nhttps://github.com/opencv/opencv_zoo/tree/{COMMIT}\n"
                       "YuNet: MIT; Copyright (c) 2020 Shiqi Yu. See LICENSE-YuNet.txt.\n"
                       "SFace: Apache-2.0. See LICENSE-SFace.txt.\n"
                       "Only original upstream ONNX models are used, without modifications.\n")
        (directory / "ATTRIBUTION.txt").write_text(attribution, encoding="utf-8")
        print("Modelle und Lizenzen vollständig geprüft. Jetzt ist die lokale Aufnahme möglich.")
        return 0
    except (OSError, ValueError) as exc:
        print(f"Download fehlgeschlagen: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
