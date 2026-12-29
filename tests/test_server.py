"""Meaningful privacy and HTTP boundary checks. No real camera/network needed."""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SOFTWARE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOFTWARE))
import server


def config():
    return server.validate_config({
        "face": {"enabled": False},
        "profiles": {
            "alice": {"display_name": "Alice", "events": [{"time": "09:30", "title": "Private appointment"}], "tasks": ["Private task"]},
            "bob": {"display_name": "Bob", "events": [], "tasks": ["Bob secret"]},
        },
    })


class SnapshotWorker:
    def __init__(self, status="recognized", profile_id="alice", age_seconds=0):
        self.result = {"status": status, "profile_id": profile_id, "age_seconds": age_seconds,
                       "message": "Never expose this internal diagnostic", "embedding": [123]}

    def snapshot(self):
        return self.result


class PrivacyTests(unittest.TestCase):
    def test_only_current_profile_and_public_fields(self):
        settings = config()
        settings["profiles"]["alice"]["secret"] = "No leak"
        settings["mirror"]["secret"] = "No leak"
        app = server.MirrorApplication(settings, worker=SnapshotWorker())
        state = app.state()
        payload = json.dumps(state)
        self.assertEqual(state["profile"]["display_name"], "Alice")
        for secret in ("Bob", "No leak", "profile_id", "embedding", "diagnostic", "threshold", "latitude"):
            self.assertNotIn(secret, payload)

    def test_all_nonrecognized_states_immediately_clear_personal_content(self):
        worker = SnapshotWorker()
        app = server.MirrorApplication(config(), worker=worker)
        self.assertIsNotNone(app.state()["profile"])
        for status in ("disabled", "starting", "ready", "unknown", "multiple", "error", "invalid", None, []):
            with self.subTest(status=status):
                worker.result["status"] = status
                state = app.state()
                self.assertIsNone(state["profile"])
                self.assertNotIn("Alice", json.dumps(state))

    def test_invalid_and_unknown_ids_fail_closed(self):
        for profile_id in (None, [], "missing", "../../alice", "ALICE", "alice\n"):
            with self.subTest(profile_id=profile_id):
                app = server.MirrorApplication(config(), worker=SnapshotWorker(profile_id=profile_id))
                self.assertIsNone(app.state()["profile"])
                self.assertNotEqual(app.state()["recognition"]["status"], "recognized")

    def test_stale_and_invalid_frame_age_fail_closed(self):
        for age in (2.51, 9, -1, True, "0", None, float("nan"), float("inf")):
            with self.subTest(age=age):
                app = server.MirrorApplication(config(), worker=SnapshotWorker(age_seconds=age))
                self.assertIsNone(app.state()["profile"])
                self.assertEqual(app.state()["recognition"]["status"], "error")

    def test_worker_exception_fails_closed(self):
        worker = Mock()
        worker.snapshot.side_effect = RuntimeError("Sensitive camera diagnostic")
        app = server.MirrorApplication(config(), worker=worker)
        state = app.state()
        self.assertIsNone(state["profile"])
        self.assertNotIn("Sensitive", json.dumps(state))

    def test_recognized_snapshot_without_age_fails_closed(self):
        worker = SnapshotWorker()
        del worker.result["age_seconds"]
        self.assertIsNone(server.MirrorApplication(config(), worker=worker).state()["profile"])

    def test_demo_does_not_import_camera_or_use_real_config(self):
        import builtins
        original_import = builtins.__import__
        def guarded_import(name, *args, **kwargs):
            if name in ("recognition", "cv2"):
                raise AssertionError("Demo attempted camera import")
            return original_import(name, *args, **kwargs)
        settings = config()
        settings["face"]["enabled"] = True
        supplied_worker = Mock()
        with patch("builtins.__import__", side_effect=guarded_import):
            app = server.MirrorApplication(settings, demo=True, worker=supplied_worker)
            app.start()
            state = app.state()
            app.stop()
        supplied_worker.start.assert_not_called()
        self.assertTrue(state["demo"])
        self.assertEqual(state["profile"]["display_name"], "Demo")
        self.assertFalse(state["weather_enabled"])
        self.assertNotIn("Alice", json.dumps(state))

    def test_disabled_mode_does_not_import_camera(self):
        with patch.dict(sys.modules, {"recognition": None, "cv2": None}):
            app = server.MirrorApplication(config())
            self.assertEqual(app.state()["recognition"]["status"], "disabled")


class ConfigTests(unittest.TestCase):
    def test_invalid_config_is_rejected_before_start(self):
        cases = [
            {"face": {"enabled": "yes"}}, {"face": {"threshold": float("nan")}},
            {"face": {"camera_index": True}}, {"weather": {"enabled": 1}},
            {"weather": {"latitude": 91}}, {"weather": {"refresh_minutes": 1}},
            {"profiles": {"../alice": {"display_name": "Alice"}}},
            {"profiles": {"alice": {"display_name": "Alice", "events": [{"time": "28:01", "title": "bad"}]}}},
            {"profiles": {"alice": {"display_name": "Alice", "tasks": "not a list"}}},
            {"mirror": {"locale": "de-DE<script>"}},
        ]
        for settings in cases:
            with self.subTest(settings=settings), self.assertRaises(server.ConfigError):
                server.validate_config(settings)

    def test_face_option_bounds_match_recognition_engine(self):
        for field, bad_values in {
            "threshold": (0, 0.3629, 1.001),
            "margin": (0, 0.0099, 0.501),
            "stable_frames": (1, 2, 31, 3.5, True),
            "camera_index": (-1, 33, 0.5, True),
        }.items():
            for value in bad_values:
                with self.subTest(field=field, value=value), self.assertRaises(server.ConfigError):
                    server.validate_config({"face": {field: value}})
        for options in ({"threshold": 0.363, "margin": 0.01, "stable_frames": 3, "camera_index": 0},
                        {"threshold": 1, "margin": 0.5, "stable_frames": 30, "camera_index": 32}):
            server.validate_config({"face": options})

    def test_face_paths_must_stay_in_software_folder_on_both_platforms(self):
        for field in ("models_dir", "data_dir"):
            for value in ("/tmp/models", "../models", "data/../../models", "data/../models", ".",
                          "C:/models", "C:\\models", "C:models", "\\models", "\\\\host\\share", "..\\models"):
                with self.subTest(field=field, value=value), self.assertRaises(server.ConfigError):
                    server.validate_config({"face": {field: value}})
        server.validate_config({"face": {"models_dir": "models", "data_dir": "data/faces"}})

    def test_face_paths_reject_symlink_escape(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            base = folder / "software"
            outside = folder / "outside"
            base.mkdir()
            outside.mkdir()
            try:
                (base / "linked").symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("Directory symlinks unavailable on this host")
            with self.assertRaises(server.ConfigError):
                server.validate_config({"face": {"models_dir": "linked/models"}}, base_dir=base)

    def test_example_and_demo_validate(self):
        server.load_config(SOFTWARE / "config.example.json")
        server.validate_config(server.demo_config())

    def test_check_does_not_construct_application(self):
        with patch.object(server, "MirrorApplication") as constructor:
            self.assertEqual(server.main(["--check", "--config", str(SOFTWARE / "config.example.json")]), 0)
        constructor.assert_not_called()


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = server.MirrorApplication(config(), SOFTWARE, worker=SnapshotWorker("unknown"))
        cls.httpd = server.MirrorHTTPServer(cls.app, port=0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def request(self, path="/api/state", method="GET", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def test_api_and_security_headers(self):
        status, headers, payload = self.request()
        self.assertEqual(status, 200)
        self.assertIsNone(json.loads(payload)["profile"])
        self.assertIn("no-store", headers["Cache-Control"])
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")

    def test_health_contains_no_personal_data(self):
        status, _, payload = self.request("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(payload), {"ok": True})

    def test_only_explicit_static_assets(self):
        for path in ("/", "/index.html", "/style.css", "/app.js"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 200)
        for path in ("/config.json", "/config.example.json", "/server.py", "/models/model.onnx", "/data/faces/alice.json",
                     "/../config.example.json", "/%2e%2e/config.example.json", "/static/index.html", "/app.js?x=1"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)
        self.assertEqual(self.request("http://evil.test/api/state", headers={"Host":f"127.0.0.1:{self.port}"})[0], 404)

    def test_rebinding_and_cross_origin_blocked(self):
        for headers in ({"Host":"evil.test"}, {"Host":f"127.0.0.1:{self.port}.evil.test"},
                        {"Origin":"https://evil.test"}, {"Origin":"null"},
                        {"Sec-Fetch-Site":"cross-site"}, {"Sec-Fetch-Site":"same-site"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request(headers=headers)[0], 403)
        self.assertEqual(self.request(headers={"Origin":f"http://127.0.0.1:{self.port}"})[0], 200)

    def test_duplicate_host_blocked(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        connection.putrequest("GET", "/api/state")
        connection.putheader("Host", "evil.test")
        connection.endheaders()
        response = connection.getresponse()
        self.assertEqual(response.status, 403)
        response.read()
        connection.close()

    def test_no_mutating_methods(self):
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            with self.subTest(method=method):
                self.assertEqual(self.request(method=method)[0], 405)


class WeatherTests(unittest.TestCase):
    def test_disabled_weather_never_calls_network(self):
        cache = server.WeatherCache(config()["weather"])
        with patch("urllib.request.build_opener") as opener:
            cache.start()
            self.assertIsNone(cache.snapshot())
            cache.stop()
        opener.assert_not_called()

    def test_weather_uses_fixed_origin_coarse_coordinates_and_minimal_fields(self):
        cfg = config()["weather"]
        cfg.update({"enabled": True, "latitude": 52.52123, "longitude": 13.40588})
        cache = server.WeatherCache(cfg)
        response = Mock()
        response.read.return_value = json.dumps({"current": {
            "temperature_2m": 21.4, "apparent_temperature": 20.9,
            "weather_code": 2, "time": "2026-09-09T12:00"}}).encode()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch("urllib.request.build_opener", return_value=opener):
            cache.refresh()
        request = opener.open.call_args.args[0]
        self.assertTrue(request.full_url.startswith("https://api.open-meteo.com/v1/forecast?"))
        self.assertIn("latitude=52.5", request.full_url)
        self.assertIn("longitude=13.4", request.full_url)
        self.assertNotIn("52123", request.full_url)
        self.assertEqual(cache.snapshot()["temperature"], 21.4)
        # Relative fake time also works just after an OS restart, when the
        # monotonic clock may still be below the cache expiry interval.
        with patch("server.time.monotonic", return_value=cache._updated + 961):
            self.assertIsNone(cache.snapshot())


if __name__ == "__main__":
    unittest.main()
