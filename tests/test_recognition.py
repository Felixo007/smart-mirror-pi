"""Safety and behavior tests use synthetic vectors/mocks. Never opens a camera."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recognition as face
import recognition_cli
import download_models


def vector(a=1.0, b=0.0):
    return face.normalized([a, b] + [0.0] * 126)


class RecognitionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.worker = face.RecognitionWorker({"face": {"enabled": False}}, self.base)

    def tearDown(self):
        self.worker.stop()
        self.temp.cleanup()

    def test_disabled_does_not_import_or_open_engine(self):
        with patch.object(face, "load_engine", side_effect=AssertionError("Camera forbidden")):
            self.worker.start()
            self.assertEqual(self.worker.snapshot()["status"], "disabled")

    def test_requires_three_consecutive_matches(self):
        for _ in range(2):
            self.worker._observation("candidate", "felix")
            self.assertIsNone(self.worker.snapshot()["profile_id"])
        self.worker._observation("candidate", "felix")
        self.assertEqual(self.worker.snapshot()["profile_id"], "felix")

    def test_unknown_no_face_and_multiple_clear_immediately(self):
        for status in ("ready", "unknown", "multiple"):
            for _ in range(3):
                self.worker._observation("candidate", "felix")
            self.worker._observation(status)
            self.assertIsNone(self.worker.snapshot()["profile_id"])
            self.worker._observation("candidate", "felix")
            self.assertIsNone(self.worker.snapshot()["profile_id"])

    def test_identity_switch_does_not_show_previous_person(self):
        for _ in range(3):
            self.worker._observation("candidate", "felix")
        self.worker._observation("candidate", "anna")
        self.assertIsNone(self.worker.snapshot()["profile_id"])

    def test_snapshot_expires_and_observation_gap_restarts_stability(self):
        with patch.object(face.time, "monotonic", return_value=10.0):
            for _ in range(3):
                self.worker._observation("candidate", "felix")
        with patch.object(face.time, "monotonic", return_value=12.1):
            snapshot = self.worker.snapshot()
            self.assertEqual(snapshot["status"], "error")
            self.assertIsNone(snapshot["profile_id"])
            self.assertGreater(snapshot["age_seconds"], 2.0)
            self.worker._observation("candidate", "felix")
            self.assertIsNone(self.worker.snapshot()["profile_id"])

    def test_dead_thread_and_stop_clear_profile(self):
        for _ in range(3):
            self.worker._observation("candidate", "felix")
        class Dead:
            def is_alive(self): return False
            def join(self, timeout): pass
        self.worker._thread = Dead()
        self.assertIsNone(self.worker.snapshot()["profile_id"])
        self.worker.stop()
        self.worker._publish("recognized", "felix", "late result")
        self.assertEqual(self.worker.snapshot()["status"], "disabled")

    def test_matching_threshold_and_margin(self):
        profiles = {"anna": [vector()] * 3, "felix": [vector(0, 1)] * 3}
        self.assertEqual(face.choose_profile(vector(), profiles), "anna")
        self.assertIsNone(face.choose_profile(vector(-1, -1), profiles))
        self.assertIsNone(face.choose_profile(vector(1, 1), profiles))
        self.assertIsNone(face.choose_profile(vector(), {}))

    def test_bad_vectors_rejected(self):
        for bad in ([0.0] * 128, [float("nan")] * 128, [float("inf")] * 128, [1] * 127, [True] * 128, ["1"] * 128):
            with self.assertRaises(ValueError):
                face.normalized(bad)

    def test_profile_ids_and_path_escape_rejected(self):
        for bad in ("../anna", "Alice", "a/b", "a\\b", "a.json", "", "a" * 33):
            with self.assertRaises(ValueError):
                face.valid_profile_id(bad)
        with self.assertRaises(ValueError):
            face.local_path(self.base, "../outside")

    def test_storage_consent_roundtrip_no_overwrite_and_delete(self):
        folder = self.base / "faces"
        with self.assertRaises(ValueError):
            face.save_profile(folder, "anna", [vector()] * 3)
        path = face.save_profile(folder, "anna", [vector()] * 3, consent=True)
        document = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(set(document), {"schema_version", "model", "profile_id", "consent", "enrolled_at_utc", "embeddings"})
        self.assertEqual(set(face.load_profiles(folder)), {"anna"})
        with self.assertRaises(FileExistsError):
            face.save_profile(folder, "anna", [vector(0, 1)] * 3, consent=True)
        self.assertEqual(face.load_profiles(folder)["anna"][0], vector())
        self.assertTrue(face.delete_profile(folder, "anna"))
        self.assertFalse(face.delete_profile(folder, "anna"))

    def test_invalid_consent_or_schema_fails_closed(self):
        folder = self.base / "faces"
        path = face.save_profile(folder, "anna", [vector()] * 3, consent=True)
        document = json.loads(path.read_text(encoding="utf-8"))
        document["consent"] = False
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(ValueError):
            face.load_profiles(folder)

    def test_missing_models_and_no_enrollment_never_start_camera(self):
        with self.assertRaisesRegex(RuntimeError, "Gesichtsmodelle fehlen"):
            face.load_engine(self.base / "models")
        worker = face.RecognitionWorker({"face": {"enabled": True}}, self.base)
        with patch.object(face, "load_engine", side_effect=AssertionError("Camera forbidden")):
            worker._run()
        self.assertEqual(worker.snapshot()["status"], "error")
        self.assertIsNone(worker.snapshot()["profile_id"])

    def test_cli_enrollment_requires_explicit_consent_before_camera(self):
        with patch.object(recognition_cli, "enroll", side_effect=AssertionError("Camera forbidden")):
            with patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as error:
                    recognition_cli.main(["enroll", "--profile", "anna"])
                self.assertEqual(error.exception.code, 2)

    def test_camera_read_failure_releases_mock_camera_and_hides_profile(self):
        folder = self.base / "data" / "faces"
        face.save_profile(folder, "anna", [vector()] * 3, consent=True)
        cv2 = MagicMock()
        camera = cv2.VideoCapture.return_value
        camera.isOpened.return_value = True
        camera.read.return_value = (False, None)
        worker = face.RecognitionWorker({"face": {"enabled": True}}, self.base)
        with patch.object(face, "load_engine", return_value=(cv2, MagicMock(), MagicMock())):
            worker._run()
        camera.release.assert_called_once()
        self.assertEqual(worker.snapshot()["status"], "error")
        self.assertIsNone(worker.snapshot()["profile_id"])

    def test_detector_rejects_multiple_faces_before_embedding_extraction(self):
        frame = MagicMock()
        frame.shape = (480, 640, 3)
        detector, recognizer = MagicMock(), MagicMock()
        detector.detect.return_value = (1, [[10, 20, 100, 100], [200, 20, 100, 100]])
        self.assertEqual(face.extract_one(frame, detector, recognizer), ("multiple", None))
        recognizer.feature.assert_not_called()

    def test_downloader_checks_bytes_before_replacement(self):
        payload = b"test model bytes"
        asset = {"name": "test.onnx", "url": "https://example.invalid/test.onnx", "size": len(payload),
                 "sha256": hashlib.sha256(payload).hexdigest()}
        with patch.object(download_models.urllib.request, "urlopen", return_value=io.BytesIO(payload)):
            download_models.download_asset(asset, self.base)
        destination = self.base / "test.onnx"
        self.assertEqual(destination.read_bytes(), payload)
        bad = dict(asset, sha256="0" * 64)
        with patch.object(download_models.urllib.request, "urlopen", return_value=io.BytesIO(payload)):
            with self.assertRaises(ValueError):
                download_models.download_asset(bad, self.base)
        self.assertEqual(destination.read_bytes(), payload)
        self.assertEqual(list(self.base.glob(".download-*")), [])


if __name__ == "__main__":
    unittest.main()
