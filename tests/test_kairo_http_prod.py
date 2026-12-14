"""Kairo HTTP checks in a fresh process (the app is imported once per process): new routes answer, the skill-questions
route no longer returns 422, an unapproved application can never be submitted over HTTP, and everything stays
owner-only with real auth on."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWNER = r"""
import json, time
from fastapi.testclient import TestClient
import main
b = main.BOARD
b.save_application("owner", {"key": "0123456789abcdef", "company": "Acme", "title": "SWE Intern", "status": "resume_ready", "apply": {}})
b.save_application("owner", {"key": "00000000000000aa", "company": "Coinbase", "title": "FDE Intern", "status": "applied", "applied_at": time.time()})
with TestClient(main.app) as c:
    out = {
      "index_kairo": "Kairo" in c.get("/").text and "24-Hour Jobs" in c.get("/").text,
      "fresh": c.get("/api/fresh").status_code, "daily": c.get("/api/daily").status_code,
      "pause": c.post("/api/daily/pause", json={"paused": True}).json().get("paused"),
      "gaps_missing_app": c.post("/api/resume/fedcba9876543210/gaps", json={"answers": [], "rebuild": False}).status_code,
      "gaps_ok": c.post("/api/resume/0123456789abcdef/gaps", json={"answers": [{"id": "g1", "skill": "Kafka", "used": False}], "rebuild": False}).status_code,
      "submit_unapproved": c.post("/api/apply/0123456789abcdef/run", json={"dry_run": False}).status_code,
      "build_all": c.post("/api/board/build-all").json().get("total"),
      "build_status": c.get("/api/board/build-all").status_code,
      "apply_status": c.get("/api/apply/all").status_code,
      "voice": c.get("/api/voice/config").status_code,
      "move_rejected": c.post("/api/board/applications/00000000000000aa/move", json={"status": "rejected", "stage": "applied", "note": "email to Outlook"}).json().get("ok"),
      "after_move": b.get_application("owner", "00000000000000aa")["status"],
      "move_bad": c.post("/api/board/applications/00000000000000aa/move", json={"status": "withdrawn"}).status_code,
      "undo": c.post("/api/mail/undo/" + [e for e in b.doc_list("owner", "mail_events") if e["kind"] == "manual"][0]["id"]).status_code,
      "after_undo": b.get_application("owner", "00000000000000aa")["status"],
      "css": c.get("/static/kairo.css").status_code, "js": c.get("/static/kairo.js").status_code, "bg": c.get("/static/kairo-light.jpg").status_code,
    }
print("OUT", json.dumps(out))
"""
GATED = r"""
from fastapi.testclient import TestClient
import main
with TestClient(main.app) as c:
    print("CODES", [c.get("/api/fresh").status_code, c.post("/api/daily/run").status_code, c.post("/api/apply/approve", json={"keys": []}).status_code,
                    c.get("/api/voice/config").status_code, c.post("/api/board/applications/00000000000000aa/move", json={"status": "rejected"}).status_code,
                    c.post("/api/cron/tick").status_code])
"""
BASE = {"JARVIS_V3": "1", "JARVIS_OWNER_ONLY": "1", "JARVIS_BOARD_BACKEND": "memory", "JARVIS_WARM_BROWSER": "0",
        "OPENAI_API_KEY": "", "GROQ_API_KEY": "", "NVIDIA_API_KEY": "", "GOOGLE_API_KEY": "", "TAVILY_API_KEY": "",
        "ELEVENLABS_API_KEY": "", "GMAIL_APP_PASSWORD": ""}


def _run(script, env):
    p = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=150)
    return p.stdout, p.stderr


class KairoHttp(unittest.TestCase):
    @unittest.skipUnless((ROOT / "private/profile.json").exists(), "owner profile not present")
    def test_owner_routes(self):
        env = {**os.environ, **BASE, "JARVIS_DEV_NO_AUTH": "1"}
        env.pop("JARVIS_SESSION_SECRET", None)
        out, err = _run(OWNER, env)
        line = next((l for l in out.splitlines() if l.startswith("OUT ")), None)
        self.assertIsNotNone(line, out[-500:] + err[-2000:])
        r = json.loads(line[4:])
        self.assertEqual(r, {"index_kairo": True, "fresh": 200, "daily": 200, "pause": True, "gaps_missing_app": 404, "gaps_ok": 200,
                             "submit_unapproved": 409, "build_all": 0, "build_status": 200, "apply_status": 200, "voice": 200,
                             "move_rejected": True, "after_move": "rejected", "move_bad": 422, "undo": 200, "after_undo": "applied",
                             "css": 200, "js": 200, "bg": 200})

    def test_owner_only_with_auth_on(self):
        env = {**os.environ, **BASE, "JARVIS_SESSION_SECRET": "x" * 40, "JARVIS_OWNER_PASSWORD": "pw-test-123", "CRON_SECRET": "s" * 20}
        env.pop("JARVIS_DEV_NO_AUTH", None)
        out, err = _run(GATED, env)
        line = next((l for l in out.splitlines() if l.startswith("CODES")), "")
        self.assertEqual(line, "CODES [401, 401, 401, 401, 401, 403]", out[-500:] + err[-1500:])


if __name__ == "__main__":
    unittest.main()
