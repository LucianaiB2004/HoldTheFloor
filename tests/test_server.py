"""Unit tests for HoldTheFloor backend logic, security invariants, and Sign-Speak /v1 contracts."""

from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import recovery_engine
import sample_data
import server


class MultipartAndContractTests(unittest.TestCase):
    def test_purpose_comes_strictly_before_file(self) -> None:
        body, ct = server.build_multipart_file_payload("clip name.mp4", "video/mp4", b"FAKEVIDEO", "input")
        self.assertIn("multipart/form-data; boundary=", ct)
        purpose_idx = body.find(b'name="purpose"')
        file_idx = body.find(b'name="file"')
        self.assertNotEqual(purpose_idx, -1)
        self.assertNotEqual(file_idx, -1)
        self.assertLess(purpose_idx, file_idx, "Sign-Speak /v1/files requires purpose BEFORE file.")
        self.assertIn(b"FAKEVIDEO", body)

    def test_parse_uploaded_file_from_multipart(self) -> None:
        raw, ct = server.build_multipart_file_payload("asl_demo.webm", "video/webm", b"1234567890", "input")
        fname, mime, payload = server.parse_uploaded_file_from_multipart(ct, raw)
        self.assertEqual(fname, "asl_demo.webm")
        self.assertEqual(mime, "video/webm")
        self.assertEqual(payload, b"1234567890")

    def test_realtime_session_payload_beta_headers_and_glimpse_guard(self) -> None:
        payload, headers = server.build_realtime_session_payload(
            {
                "model": "iris.5.glance",
                "interim_model": "iris.5.glimpse",
                "continuous": True,
                "sign_activity_detection": True,
                "autotrigger": True,
                "enable_asr": True,
                "enable_slg": True,
                "transparent_avatar": True,
            }
        )
        self.assertIn("slr", payload["session"]["modalities"])
        self.assertIn("asr", payload["session"]["modalities"])
        self.assertIn("slg", payload["session"]["modalities"])
        self.assertEqual(payload["session"]["slg"]["background"], "transparent")
        self.assertEqual(payload["session"]["slr"]["interim"]["model"], "iris.5.glimpse")
        self.assertIn("slr-continuous", headers["Sign-Speak-Beta"])
        self.assertIn("sign-activity-detection", headers["Sign-Speak-Beta"])

        # glimpse cannot enable continuous or Sign Activity Detection per docs.
        glimpse_payload, glimpse_headers = server.build_realtime_session_payload(
            {"model": "iris.5.glimpse", "continuous": True, "sign_activity_detection": True}
        )
        self.assertNotIn("Sign-Speak-Beta", glimpse_headers)
        self.assertNotIn("continuous", glimpse_payload["session"]["slr"])
        self.assertNotIn("sign_activity_detection", glimpse_payload["session"]["slr"])


class RecoveryEngineTests(unittest.TestCase):
    def test_recover_rules_finds_direct_question_and_changes(self) -> None:
        turns = sample_data.SAMPLE_SCENARIO["turns"]
        res = recovery_engine.recover_rules(turns, user_name="Alex", watchwords=["deadline", "room"], gap_seconds=75)
        self.assertTrue(res["addressed_to_you"]["detected"])
        self.assertEqual(res["addressed_to_you"]["speaker"], "Maya")
        self.assertGreaterEqual(len(res["threads"]), 2)
        self.assertTrue(any("Room 312" in c or "Friday 2 PM" in c for c in res["changes"]))
        self.assertTrue(res["plain_language_avatar_script"])

    def test_simplify_rules_strips_fillers_and_idioms(self) -> None:
        out = recovery_engine.simplify_rules("Basically, just push it back to Friday 2 PM — you know, Room 312.")
        self.assertNotIn("basically", out.lower())
        self.assertNotIn("you know", out.lower())
        self.assertIn("move it later", out.lower())
        self.assertIn("Room 312", out)

    def test_sanitize_recovery_payload_handles_invalid_enums_and_fences(self) -> None:
        fenced = """```json
        {
          "headline": "Maya asked if you can test Friday 2 PM build.",
          "addressed_to_you": {"detected": true, "speaker": "Maya", "summary": "Test captions", "urgency": "EXTREME"},
          "threads": [{"topic": "Release", "speakers": ["Maya"], "summary": "Moved to Friday 2 PM.", "status": "banana"}],
          "changes": ["Room 312"],
          "suggested_replies": ["Sure, sending notes soon."],
          "plain_language_avatar_script": "Maya asked you to test Friday at 2 PM."
        }
        ```"""
        parsed = json.loads(recovery_engine._strip_json_fences(fenced))
        clean = recovery_engine.sanitize_recovery_payload(parsed, [])
        self.assertEqual(clean["addressed_to_you"]["urgency"], "normal")
        self.assertEqual(clean["threads"][0]["status"], "open")
        self.assertEqual(clean["suggested_replies"][0]["text"], "Sure, sending notes soon.")

    def test_tone_rules_hedges_uncertainty(self) -> None:
        weak = recovery_engine.tone_rules("Okay.", {})
        self.assertIn("unclear", weak.lower())
        low_conf = recovery_engine.tone_rules("Room 312?", {"question": True, "confidence": 0.55})
        self.assertIn("question", low_conf.lower())
        self.assertIn("double-check", low_conf.lower())


class LiveHttpServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.HoldTheFloorHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _get_json(self, path: str) -> tuple[int, dict]:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def _post_json(self, path: str, data: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(data).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_config_never_leaks_secret_keys(self) -> None:
        status, body = self._get_json("/api/config")
        self.assertEqual(status, 200)
        serialized = json.dumps(body)
        self.assertNotIn("ark-", serialized)
        self.assertNotIn("s8k_sk_", serialized)
        self.assertNotIn("ARK_API_KEY", serialized)
        self.assertIn("models", body)
        self.assertIn("avatars", body)

    def test_sample_scenario_and_health(self) -> None:
        s1, health = self._get_json("/api/health")
        self.assertEqual(s1, 200)
        self.assertTrue(health["ok"])
        s2, scenario = self._get_json("/api/sample-scenario")
        self.assertEqual(s2, 200)
        self.assertGreaterEqual(len(scenario["turns"]), 5)

    def test_path_traversal_blocked(self) -> None:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{self.port}/../.env", timeout=5)
            # Some HTTP clients normalize /../.env before sending; check encoded form too.
        except urllib.error.HTTPError as e:
            self.assertIn(e.code, {403, 404})
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{self.port}/..%2f.env", timeout=5)
            self.fail("Path traversal should have been blocked")
        except urllib.error.HTTPError as e:
            self.assertIn(e.code, {403, 404})

    def test_missing_sign_speak_key_returns_503_gracefully(self) -> None:
        original = server.os.environ.get("SIGN_SPEAK_API_KEY")
        try:
            server.os.environ["SIGN_SPEAK_API_KEY"] = ""
            status, body = self._post_json("/api/realtime/session", {"model": "iris.5.glance"})
            self.assertEqual(status, 503)
            self.assertEqual(body["error"], "sign_speak_not_configured")
        finally:
            if original is not None:
                server.os.environ["SIGN_SPEAK_API_KEY"] = original


if __name__ == "__main__":
    unittest.main(verbosity=2)
