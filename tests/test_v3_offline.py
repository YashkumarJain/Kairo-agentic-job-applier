"""Offline tests for Jarvis v3 (owner-only app): 48-hour rejected cleanup and Save, upload intake, analyze-all,
scheduler tick, and the Outlook email agent (fake Graph, fake classifier). No network, no keys."""
import asyncio
import base64
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update({"JARVIS_SESSION_SECRET": "test-secret-not-real", "JARVIS_OWNER_PASSWORD": "owner-test-pw",
                   "JARVIS_OWNER_USER": "yash", "CRON_SECRET": "cron-test"})
os.environ.setdefault("JARVIS_OUT_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from jarvis import workflow  # noqa: E402
from jarvis.board import MemoryBoard, job_key  # noqa: E402
from jarvis.v3 import housekeeping, intake, mail, routes  # noqa: E402

if not any(getattr(r, "path", "") == "/api/board/upload" for r in main.app.routes):
    routes.install(main.app, main)          # main was imported earlier by another test module without JARVIS_V3


def job(title, screening="pending", **kw):
    return {"company": "Acme", "title": title, "apply_url": f"https://boards.greenhouse.io/acme/jobs/{abs(hash(title)) % 10**6}",
            "description": "Software intern. Python. " * 20, **kw}


class Cleanup(unittest.TestCase):
    def setUp(self):
        self.b = MemoryBoard()
        self.b.save_jobs("owner", [job("Old Reject")], "r1", "rejected")
        self.b.save_jobs("owner", [job("Saved Reject")], "r1", "rejected")
        self.b.save_jobs("owner", [job("Fresh Pending")], "r1", "pending")

    def test_48h_delete_keeps_saved_and_pending(self):
        now = time.time()
        k_old, k_saved = job_key("Acme", "Old Reject"), job_key("Acme", "Saved Reject")
        self.b.update_job("owner", k_old, {"rejected_at": now - 49 * 3600})
        housekeeping.save_job(self.b, "owner", k_saved)
        self.b.update_job("owner", k_saved, {"rejected_at": now - 100 * 3600})
        r = housekeeping.cleanup_rejected(self.b, "owner", now)
        self.assertEqual(r["deleted"], 1)
        keys = {j["key"] for j in self.b.list_jobs("owner")}
        self.assertNotIn(k_old, keys)
        self.assertIn(k_saved, keys)
        saved = self.b.get_job("owner", k_saved)
        self.assertEqual(saved["screening"], "needs_review")
        self.assertTrue(saved["screening_reason"].startswith("Earlier rejected:"))
        self.b.save_jobs("owner", [job("Old Reject")], "r2", "rejected")         # same posting found again
        self.assertNotIn(k_old, {j["key"] for j in self.b.list_jobs("owner")})

    def test_clock_starts_for_old_rejections(self):
        k = job_key("Acme", "Old Reject")
        self.b.update_job("owner", k, {"rejected_at": None})
        r = housekeeping.cleanup_rejected(self.b, "owner")
        self.assertEqual((r["deleted"], r["clock_started"]), (0, 1))
        self.assertIsNotNone(self.b.get_job("owner", k)["rejected_at"])

    def test_saved_job_survives_new_rejection(self):
        k = job_key("Acme", "Saved Reject")
        housekeeping.save_job(self.b, "owner", k)
        self.b.save_jobs("owner", [job("Saved Reject")], "r3", "rejected")
        self.assertEqual(self.b.get_job("owner", k)["screening"], "needs_review")


class Intake(unittest.TestCase):
    def test_official_hosts(self):
        self.assertTrue(intake.official("https://jobs.ashbyhq.com/ramp/123"))
        self.assertTrue(intake.official("https://careers.acme.com/job/9"))
        for u in ("https://www.linkedin.com/jobs/view/1", "https://lnkd.in/x", "https://instagram.com/p/1", None):
            self.assertFalse(intake.official(u), u)

    def test_resolution(self):
        def fake_search(**kw):
            return {"jobs": [{"title": "Software Engineer Intern (Summer 2027)", "apply_url": "https://boards.greenhouse.io/ramp/jobs/1",
                              "location": "New York, NY", "description": "Intern. Python."}]} if kw["companies"] == ["Ramp"] else {"jobs": []}
        found = [{"company": "Ramp", "title": "Software Engineer Intern", "url": "https://www.linkedin.com/jobs/view/1"},
                 {"company": "Omnisys", "title": "Software Development Intern", "url": None, "apply_method": "email resume to x@y.com"},
                 {"company": "Stripe", "title": "SWE Intern", "url": "https://stripe.com/jobs/listing/123"}]
        ok = lambda url, co, ti: {"ok": True, "why": "the page opens and names this company and role", "url": url}  # noqa: E731
        ready, need = intake.to_board_jobs(found, fake_search, check=ok)          # Kairo: every official link is checked
        self.assertEqual([j["company"] for j in ready], ["Ramp", "Stripe"])
        self.assertEqual(ready[0]["apply_url"], "https://boards.greenhouse.io/ramp/jobs/1")
        self.assertEqual(need[0]["company"], "Omnisys")
        self.assertTrue(need[0]["needs_link"])
        self.assertEqual(need[0]["apply_method"], "email resume to x@y.com")

    def test_pdf_and_bad_type(self):
        r = asyncio.run(intake.extract_jobs(b"hello", "text/plain"))
        self.assertIn("unsupported", r["error"])
        self.assertIn("too large", asyncio.run(intake.extract_jobs(b"0" * (intake.MAX_BYTES + 1), "image/png"))["error"])


class FakeGraph:
    def __init__(self, msgs, me=None):
        self.msgs, self._me, self.events, self.deleted = msgs, me, [], []

    def me(self):
        return self._me or mail.mailbox()            # whichever mailbox this setup reads (Gmail since Kairo)

    def messages_since(self, since):
        return self.msgs

    def add_event(self, subject, start, minutes, reminder, body, link):
        self.events.append((subject, start, reminder, link))
        return f"ev{len(self.events)}"

    def delete_event(self, i):
        self.deleted.append(i)


def msg(i, addr, subject, body="..."):
    return {"id": i, "from": {"emailAddress": {"address": addr}}, "subject": subject, "receivedDateTime": "2026-10-28T10:00:00Z",
            "body": {"contentType": "text", "content": body}}


class Mail(unittest.TestCase):
    def setUp(self):
        self.b = MemoryBoard()
        self.b.save_application("owner", {"key": "k1", "company": "Stripe", "title": "SWE Intern", "status": "applied", "history": []})
        self.b.save_application("owner", {"key": "k2", "company": "Ramp", "title": "FDE Intern", "status": "resume_ready", "history": []})

    def test_stages_calendar_undo_and_alerts(self):
        g = FakeGraph([msg("m3", "jobs-noreply@linkedin.com", "Jobs for you"),
                       msg("m2", "recruiting@stripe.com", "Interview invitation"),
                       msg("m1", "no-reply@hackerrank.com", "Stripe coding assessment")])     # newest first, like Graph
        answers = {"m2": {"kind": "interview", "company": "Stripe", "summary": "Interview Thu.", "event_time": "2026-11-05T10:00", "links": ["https://zoom.us/j/1"]},
                   "m1": {"kind": "video", "company": "Stripe", "summary": "Record answers by Fri.", "deadline": "2026-11-07T23:59", "links": ["https://hirevue.com/x"]},
                   "m3": {"kind": "job_alert", "jobs": [{"company": "Figma", "title": "Software Engineer Intern", "location": "San Francisco, CA"}]}}
        async def fake_classify(m):
            return answers[m["id"]]
        added = []
        r = asyncio.run(mail.sync(self.b, "owner", force=True, graph=g, classify_fn=fake_classify,
                                  alerts_fn=lambda b, a, jobs: added.extend(jobs) or len(jobs)))
        self.assertEqual(r["moved"], 2)
        self.assertEqual(self.b.get_application("owner", "k1")["status"], "interview")      # oa then interview, oldest first
        reminders = sorted(e[2] for e in g.events)
        self.assertEqual(reminders, [60, 1440])                                                   # deadline: 24 h before
        self.assertEqual(self.b.get_application("owner", "k2")["status"], "resume_ready")       # not applied -> untouched
        self.assertEqual(added[0]["company"], "Figma")
        ev = mail.undo(self.b, "owner", "m2", graph=g)                                          # undo the interview move
        self.assertEqual(self.b.get_application("owner", "k1")["status"], "oa")
        self.assertEqual(g.deleted, ev["calendar_ids"])                                          # its calendar event removed
        self.assertTrue(ev["undone"])
        late = mail.apply_stage(self.b, "owner", {**self.b.get_application("owner", "k1"), "status": "interview"},
                                {"kind": "confirmation", "summary": ""}, msg("m9", "x@stripe.com", "We received"), g)
        self.assertEqual(late["to"], "interview")                                                # never moves backwards
        r2 = asyncio.run(mail.sync(self.b, "owner", force=True, graph=g, classify_fn=fake_classify, alerts_fn=lambda *a: 0))
        self.assertEqual(r2["read"], 0)                                                           # idempotent

    def test_only_the_outlook_mailbox(self):
        with self.assertRaises(RuntimeError):
            asyncio.run(mail.sync(self.b, "owner", force=True, graph=FakeGraph([], me="someone@gmail.com")))

    def test_alert_filter(self):
        n = mail.add_alert_jobs(self.b, "owner", [
            {"company": "Figma", "title": "Software Engineer Intern", "location": "San Francisco, CA", "url": "https://boards.greenhouse.io/figma/jobs/1"},
            {"company": "Figma", "title": "Senior Software Engineer", "location": "San Francisco, CA"},
            {"company": "Spotify", "title": "Backend Intern", "location": "London, UK"}], max_resolve=0)
        self.assertEqual(n, 1)
        j = self.b.list_jobs("owner")[0]
        self.assertEqual((j["origin"], j["screening"]), ("email", "pending"))


class Routes(unittest.TestCase):
    def owner(self):
        c = TestClient(main.app)
        self.assertEqual(c.post("/api/login", json={"username": "yash", "password": "owner-test-pw"}).status_code, 200)
        return c

    def test_owner_only_gate(self):
        self.assertTrue(routes.blocked("/api/board", False))
        self.assertFalse(routes.blocked("/tools/mcp", False))           # in-process agent calls; owner data needs the owner key
        self.assertFalse(routes.blocked("/api/login", False))
        self.assertFalse(routes.blocked("/api/board", True))
        self.assertFalse(routes.blocked("/", False))

    def test_upload_save_link_analyze_all_cron(self):
        with TestClient(main.app) as o:                                 # one event loop: analyze-all runs in the background
            self.assertEqual(o.post("/api/login", json={"username": "yash", "password": "owner-test-pw"}).status_code, 200)
            self._flow(o)

    def _flow(self, o):
        orig_ex, orig_an = intake.extract_jobs, workflow.analyze

        async def fake_extract(data, mime):
            return {"jobs": [{"company": "Omnisys", "title": "Software Development Intern", "url": None, "apply_method": "email"}], "model": "fake", "error": None}

        async def fake_analyze(account, key, j):
            return {"summary": "s", "eligibility": {"status": "eligible", "findings": []}, "keywords": [], "have": [], "missing": [], "trace": []}
        intake.extract_jobs, workflow.analyze = fake_extract, fake_analyze
        orig_find = intake.find_official
        intake.find_official = lambda c, t, s=None: None
        try:
            r = o.post("/api/board/upload", json={"mime": "image/png", "data_b64": base64.b64encode(b"png").decode()}).json()
            self.assertEqual((r["needs_link"], r["added_pending"]), (1, 0))
            k = job_key("Omnisys", "Software Development Intern")
            j = o.get(f"/api/board/jobs/{k}").json()
            self.assertEqual((j["screening"], j["needs_link"]), ("needs_review", True))
            main.BOARD.save_jobs("owner", [job("Batch A"), job("Batch B")], "t", "pending")
            st = o.post("/api/board/analyze-all").json()
            self.assertGreaterEqual(st["total"], 2)
            for _ in range(100):
                st = o.get("/api/board/analyze-all").json()
                if not st["running"]:
                    break
                time.sleep(0.05)
            self.assertEqual(st["done"], st["total"])
            self.assertEqual(o.get(f"/api/board/jobs/{job_key('Acme', 'Batch A')}").json()["screening"], "analyzed")
            main.BOARD.save_jobs("owner", [job("To Save")], "t", "rejected")
            ks = job_key("Acme", "To Save")
            self.assertEqual(o.post(f"/api/board/jobs/{ks}/save").json()["screening"], "needs_review")
            self.assertEqual(TestClient(main.app).post("/api/cron/tick").status_code, 403)
            self.assertIn("cleanup", TestClient(main.app).post("/api/cron/tick", headers={"x-cron-secret": "cron-test"}).json())
        finally:
            intake.extract_jobs, workflow.analyze, intake.find_official = orig_ex, orig_an, orig_find
            main.BOARD.clear_account("owner")


if __name__ == "__main__":
    unittest.main()
