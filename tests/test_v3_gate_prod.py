"""Regression: with real auth on (no dev bypass), the owner-only gate must not crash (500) on any path.
Runs in a fresh Python process so it never re-imports the app inside the shared test process."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = r"""
import os
from fastapi.testclient import TestClient
import main
with TestClient(main.app) as c:
    codes = [c.get("/").status_code, c.get("/static/style.css").status_code, c.get("/api/me").status_code,
             c.get("/api/board/jobs").status_code, c.get("/api/mail/status").status_code, c.get("/fill").status_code,
             c.post("/api/fill/resolve", json={"fields": []}).status_code]
print("CODES", codes)
"""


class GateProd(unittest.TestCase):
    def test_no_500_with_auth_on(self):
        env = {**os.environ, "JARVIS_V3": "1", "JARVIS_OWNER_ONLY": "1", "JARVIS_SESSION_SECRET": "x" * 40,
               "JARVIS_OWNER_PASSWORD": "pw-test-123", "JARVIS_BOARD_BACKEND": "memory", "JARVIS_WARM_BROWSER": "0"}
        env.pop("JARVIS_DEV_NO_AUTH", None)
        p = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT, env=env, capture_output=True, text=True, timeout=150)
        line = next((l for l in p.stdout.splitlines() if l.startswith("CODES")), "")
        self.assertEqual(line, "CODES [200, 200, 200, 401, 401, 200, 401]", p.stdout[-500:] + p.stderr[-1500:])


if __name__ == "__main__":
    unittest.main()
