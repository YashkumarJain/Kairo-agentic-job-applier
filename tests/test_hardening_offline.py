"""Review findings 13-15: demo limits, auth that fails closed, RAG readiness reporting. No network."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jarvis import accounts  # noqa: E402


class Auth(unittest.TestCase):                    # finding 14
    def setUp(self):
        self.env = {k: os.environ.get(k) for k in ("K_SERVICE", "JARVIS_SESSION_SECRET", "JARVIS_DEV_NO_AUTH")}

    def tearDown(self):
        for k, v in self.env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_cloud_run_without_secret_refuses_to_start(self):
        os.environ["K_SERVICE"] = "jarvis-v2"; os.environ.pop("JARVIS_SESSION_SECRET", None)
        with self.assertRaises(RuntimeError):
            accounts.check_startup()
        os.environ["JARVIS_DEV_NO_AUTH"] = "1"                      # the dev bypass is never available on Cloud Run
        self.assertFalse(accounts.dev_bypass())
        with self.assertRaises(RuntimeError):
            accounts.check_startup()

    def test_no_secret_without_bypass_fails_closed(self):
        os.environ.pop("K_SERVICE", None); os.environ.pop("JARVIS_SESSION_SECRET", None); os.environ.pop("JARVIS_DEV_NO_AUTH", None)
        self.assertEqual(accounts.default_account(), "demo")
        self.assertEqual(accounts.account_key("owner"), "")
        self.assertEqual(accounts.verify_account("owner", "local"), "demo")     # the predictable key no longer works

    def test_explicit_local_bypass(self):
        os.environ.pop("K_SERVICE", None); os.environ.pop("JARVIS_SESSION_SECRET", None); os.environ["JARVIS_DEV_NO_AUTH"] = "1"
        self.assertTrue(accounts.dev_bypass())
        self.assertEqual(accounts.verify_account("owner", accounts.account_key("owner")), "owner")


class LimitsAndReady(unittest.TestCase):          # findings 13, 15
    @classmethod
    def setUpClass(cls):
        os.environ.update({"JARVIS_SESSION_SECRET": "test-secret-not-real", "JARVIS_OWNER_PASSWORD": "owner-test-pw"})
        os.environ.pop("K_SERVICE", None)
        import main
        cls.main = main

    def test_limits_are_configurable_and_reported(self):
        from fastapi.testclient import TestClient
        os.environ["DEMO_LIMITS"] = "search=2"
        try:
            v = TestClient(self.main.app)
            lim = v.get("/api/me").json()["limits"]
            self.assertEqual(lim["search"]["limit"], 2)
            self.assertEqual(lim["chat"]["limit"], 60)                          # defaults suit a grading session
            from types import SimpleNamespace
            req = SimpleNamespace(client=SimpleNamespace(host="10.0.0.9"))
            w = self.main.Who("demo", "demo:abc")
            self.main.limit(req, w, "search"); self.main.limit(req, w, "search")
            with self.assertRaises(Exception) as cm:
                self.main.limit(req, w, "search")
            self.assertEqual(cm.exception.status_code, 429)
            self.assertIn("Retry-After", cm.exception.headers)
            self.assertIn("Try again in about", cm.exception.detail)
            self.assertEqual(self.main.remaining(req, w)["search"]["left"], 0)
            w2 = self.main.Who("demo", "demo:other")                            # another visitor behind the same IP
            self.assertEqual(self.main.remaining(req, w2)["search"]["left"], 2)
        finally:
            os.environ.pop("DEMO_LIMITS", None)

    def test_health_reports_rag_readiness_separately(self):
        from fastapi.testclient import TestClient
        h = TestClient(self.main.app).get("/health").json()
        self.assertTrue(h["ok"])
        self.assertIn("ready", h)
        self.assertIn("rag", h)
        self.assertIn("degraded", h)
        if not h["rag"]["ready"]:
            self.assertTrue(any("RAG" in d for d in h["degraded"]))


if __name__ == "__main__":
    unittest.main()
