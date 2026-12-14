"""Integration (offline, in-memory board, simulated analyzer): the real FastAPI app and Analyze handler across
persistence, refresh, repeated and concurrent clicks, separate demo visitors, demo description reuse and readiness.
No live model, no Firestore - those are covered by the deployed-browser run."""
import asyncio
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update({"JARVIS_SESSION_SECRET": "test-secret-not-real", "JARVIS_OWNER_PASSWORD": "owner-test-pw",
                   "JARVIS_OWNER_USER": "yash"})
os.environ.setdefault("JARVIS_OUT_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from jarvis import workflow  # noqa: E402

DESC = "Software engineering intern. Pursuing a BS or MS in Computer Science. " * 10


def visitor():
    c = TestClient(main.app)
    c.get("/api/me")
    return c, "demo:" + c.cookies.get(main.DEMO_COOKIE)


class AnalyzeAcrossVisitors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        main.DEMO_SEED = False
        cls.orig = workflow.analyze
        cls.calls = []

        async def fake(account, key, job):
            cls.calls.append(job["title"])
            await asyncio.sleep(0.2)                       # long enough for a second click to overlap
            st = {"Eligible Intern": "eligible", "Blocked Intern": "blocked"}.get(job["title"])
            f = [{"rule": "degree_level_phd", "severity": "block", "quote": "PhD required"}] if st == "blocked" else []
            return {"summary": "s", "eligibility": {"status": st, "findings": f}, "keywords": [], "have": [], "missing": [], "trace": []}
        workflow.analyze = fake

    @classmethod
    def tearDownClass(cls):
        workflow.analyze = cls.orig

    def seed(self, tag, titles):
        store, key = main.board_for(main.Who("demo", tag))
        store.save_jobs(key, [{"company": "Acme", "title": t, "apply_url": f"https://acme.example/{t.split()[0]}",
                               "description": DESC} for t in titles], "chat")
        return store, key

    def keys(self, c):
        return {j["title"]: j["key"] for j in c.get("/api/board").json()["jobs"]}

    def test_outcomes_persist_and_survive_refresh(self):
        c, tag = visitor()
        self.seed(tag, ["Eligible Intern", "Blocked Intern", "Unknown Intern"])
        k = self.keys(c)
        got = {t: c.post(f"/api/board/jobs/{k[t]}/analyze").json()["screening"] for t in k}
        self.assertEqual(got, {"Eligible Intern": "analyzed", "Blocked Intern": "rejected", "Unknown Intern": "needs_review"})
        board = {j["title"]: j for j in c.get("/api/board").json()["jobs"]}          # refresh
        self.assertEqual({t: board[t]["screening"] for t in board}, got)
        self.assertTrue(all(board[t]["analysis_state"] == "complete" for t in board))
        n = len(self.calls)
        again = c.post(f"/api/board/jobs/{k['Blocked Intern']}/analyze").json()          # repeated click: saved outcome
        self.assertTrue(again["cached"])
        self.assertEqual(again["screening"], "rejected")
        self.assertEqual(len(self.calls), n)

    def test_concurrent_clicks_run_once(self):
        c, tag = visitor()
        self.seed(tag, ["Eligible Intern"])
        k = self.keys(c)["Eligible Intern"]
        n = len(self.calls)
        out = []
        ts = [threading.Thread(target=lambda: out.append(c.post(f"/api/board/jobs/{k}/analyze").json())) for _ in range(3)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(self.calls) - n, 1, "three overlapping clicks -> one analysis")
        self.assertEqual({o["screening"] for o in out}, {"analyzed"})
        self.assertEqual(sum(1 for o in out if o.get("cached")), 2)

    def test_visitors_are_separate(self):
        a, ta = visitor()
        b, tb = visitor()
        self.assertNotEqual(ta, tb)
        self.seed(ta, ["Eligible Intern"])
        ka = self.keys(a)["Eligible Intern"]
        self.assertEqual(a.post(f"/api/board/jobs/{ka}/analyze").json()["screening"], "analyzed")
        self.assertEqual(b.get("/api/board").json()["jobs"], [])                        # B never sees A's board
        self.assertEqual(b.post(f"/api/board/jobs/{ka}/analyze").status_code, 404)     # nor analyzes A's card

    def test_demo_reuses_only_its_own_descriptions(self):
        a, ta = visitor()
        b, tb = visitor()
        sa, kya = self.seed(ta, ["Eligible Intern"])
        main.board_for(main.Who("demo", tb))
        kyb = main.board_for(main.Who("demo", tb))[1]
        job = [{"company": "Acme", "title": "Eligible Intern", "apply_url": "https://acme.example/Eligible"}]
        self.assertTrue(main._saved_descriptions(kya, job))                             # A reuses what A read
        self.assertEqual(main._saved_descriptions(kyb, job), {})                        # B gets nothing of A's
        self.assertEqual(main._saved_descriptions("", job), {})


class Readiness(unittest.TestCase):
    def test_rag_failure_is_visible(self):
        from jarvis.rag import store
        saved, orig = dict(main.RAG_STATUS), store.collection

        def broken():
            raise RuntimeError("OperationalError: disk I/O error")

        class Ok:
            def count(self):
                return 7765
        try:
            store.collection = broken
            c = TestClient(main.app)
            r = c.get("/ready")
            self.assertEqual(r.status_code, 503)
            h = c.get("/health").json()
            self.assertFalse(h["rag"]["ready"])
            self.assertIn("disk I/O", h["rag"]["error"])
            self.assertTrue(any("RAG" in d for d in h["degraded"]))
            store.collection = lambda: Ok()
            r = c.get("/ready")
            if main.available("openai"):
                self.assertEqual(r.status_code, 200)
            else:                                     # readiness also needs the primary provider's key
                self.assertEqual(r.status_code, 503)
            self.assertIsNone(c.get("/health").json()["rag"]["error"])
        finally:
            store.collection = orig
            main.RAG_STATUS.clear()
            main.RAG_STATUS.update(saved)


if __name__ == "__main__":
    unittest.main()
