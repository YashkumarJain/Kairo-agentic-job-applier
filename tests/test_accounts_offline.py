"""Login and account isolation: demo vs owner data, signed sessions, MCP owner access only with the server key,
downloads only from the caller's own folder. No network, no real passwords (test values set below)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update({"JARVIS_SESSION_SECRET": "test-secret-not-real", "JARVIS_OWNER_PASSWORD": "owner-test-pw",
                   "JARVIS_DEMO_PASSWORD": "demo-test-pw", "JARVIS_OWNER_USER": "yash", "JARVIS_DEMO_USER": "demo"})
os.environ.pop("CAREER_MCP_URL", None)
os.environ.pop("JARVIS_PROFILE_PATH", None)
TMP = tempfile.mkdtemp()
os.environ["JARVIS_OUT_DIR"] = TMP

from jarvis import accounts  # noqa: E402


class Sessions(unittest.TestCase):
    def test_passwords_and_sessions(self):
        self.assertTrue(accounts.check_password("owner", "owner-test-pw"))
        self.assertFalse(accounts.check_password("owner", "demo-test-pw"))
        self.assertFalse(accounts.check_password("demo", ""))
        tok = accounts.make_session("demo")
        self.assertEqual(accounts.read_session(tok), "demo")
        body, sig = tok.rsplit(".", 1)
        self.assertIsNone(accounts.read_session(body + "." + "0" * len(sig)))          # forged signature
        import base64
        forged = base64.urlsafe_b64encode(json.dumps({"a": "owner", "exp": 9999999999}).encode()).decode()
        self.assertIsNone(accounts.read_session(forged + "." + sig))                  # swapped body

    def test_owner_data_needs_server_key(self):
        self.assertEqual(accounts.verify_account("owner", ""), "demo")
        self.assertEqual(accounts.verify_account("owner", "local"), "demo")            # 'local' only works with login off
        self.assertEqual(accounts.verify_account("owner", accounts.account_key("owner")), "owner")
        self.assertEqual(accounts.verify_account("demo", accounts.account_key("owner")), "demo")

    def test_demo_profile_is_synthetic(self):
        d = accounts.data("demo")
        self.assertNotIn("Yashkumar", json.dumps(d["profile"]))
        self.assertEqual(d["variants"], {})


class Api(unittest.TestCase):
    """Public demo without sign-in, private owner mode, and backend-enforced isolation (API + downloads)."""
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        import main
        cls.main = main
        main.DEMO_SEED = True              # these tests use the optional fictional seed (JARVIS_DEMO_SEED=1)
        cls.c = TestClient(main.app)

    @classmethod
    def tearDownClass(cls):
        cls.main.DEMO_SEED = False

    def visitor(self):
        from fastapi.testclient import TestClient
        return TestClient(self.main.app)

    def test_demo_needs_no_login_and_is_labeled(self):
        v = self.visitor()
        me = v.get("/api/me").json()
        self.assertEqual(me["mode"], "demo")
        b = v.get("/api/board").json()
        self.assertEqual(b["mode"], "demo")
        self.assertTrue(b["jobs"] and all(j["demo"] and "(Demo)" in j["company"] for j in b["jobs"]))
        self.assertEqual({j["screening"] for j in b["jobs"]}, {"pending", "analyzed", "rejected"})
        self.assertTrue(all(a["demo"] for a in b["applications"]))
        self.assertNotIn("Yashkumar", json.dumps(b))
        k = b["applications"][0]["key"]
        self.assertEqual(v.get(f"/api/board/files/{k}/resume").status_code, 200)       # demo resume downloads
        self.assertTrue(v.get("/api/demo/conversation").json()["conversation"])

    def test_demo_visitors_are_isolated(self):
        v1, v2 = self.visitor(), self.visitor()
        k = v1.get("/api/board").json()["applications"][0]["key"]
        r = v1.patch(f"/api/board/applications/{k}", json={"status": "rejected", "confirmed": True, "rejection_note": "x"})
        self.assertEqual(r.status_code, 200)
        a2 = {a["key"]: a for a in v2.get("/api/board").json()["applications"]}
        self.assertNotEqual(a2[k]["status"], "rejected")                                 # visitor 2 unaffected

    def test_applied_needs_confirmation_and_apply_link_changes_nothing(self):
        v = self.visitor()
        apps = v.get("/api/board").json()["applications"]
        a = next(x for x in apps if x["status"] == "resume_ready")
        self.assertEqual(v.post(f"/api/board/applications/{a['key']}/apply-opened").json()["status"], "resume_ready")
        self.assertEqual(v.patch(f"/api/board/applications/{a['key']}", json={"status": "applied"}).status_code, 422)
        r = v.patch(f"/api/board/applications/{a['key']}", json={"status": "applied", "confirmed": True}).json()
        self.assertEqual(r["status"], "applied")
        self.assertTrue(r["applied_at"])
        persisted = {x["key"]: x for x in v.get("/api/board").json()["applications"]}[a["key"]]
        self.assertEqual(persisted["status"], "applied")

    def test_owner_login_isolation_and_logout(self):
        c = self.visitor()
        self.assertEqual(c.post("/api/login", json={"username": "demo", "password": "demo-test-pw"}).status_code, 401)  # no demo login
        self.assertEqual(c.post("/api/login", json={"username": "yash", "password": "wrong"}).status_code, 401)
        self.assertEqual(c.post("/api/login", json={"username": "yash", "password": "owner-test-pw"}).status_code, 200)
        self.assertEqual(c.get("/api/me").json()["mode"], "owner")
        self.main.BOARD.save_jobs("owner", [{"company": "Private Co", "title": "Secret Role", "description": "x"}], "t")
        owner_jobs = c.get("/api/board").json()["jobs"]
        self.assertTrue(any(j["company"] == "Private Co" for j in owner_jobs))
        self.assertFalse(any(j.get("demo") for j in owner_jobs))
        from jarvis.board import job_key
        key = job_key("Private Co", "Secret Role")
        self.main.BOARD.save_file("owner", key, "resume", "owner.docx", b"PRIVATE")
        self.assertEqual(c.get(f"/api/board/files/{key}/resume").content, b"PRIVATE")
        c.post("/api/logout")
        c.cookies.delete("jarvis_session")
        self.assertEqual(c.get("/api/me").json()["mode"], "demo")                      # back to demo
        self.assertFalse(any(j["company"] == "Private Co" for j in c.get("/api/board").json()["jobs"]))
        self.assertEqual(c.get(f"/api/board/files/{key}/resume").status_code, 404)      # owner file not reachable
        self.assertEqual(c.get(f"/api/board/jobs/{key}").status_code, 404)
        forged = c.get("/api/me", cookies={"jarvis_session": "eyJhIjoib3duZXIiLCJleHAiOjk5OTk5OTk5OTl9.00"})
        self.assertEqual(forged.json()["mode"], "demo")

    def test_downloads_are_per_account(self):
        own = accounts.out_dir("owner") / "run-0001"
        own.mkdir(parents=True, exist_ok=True)
        (own / "secret.docx").write_bytes(b"x")
        v = self.visitor()
        self.assertEqual(v.get("/api/files/run-0001/secret.docx").status_code, 404)    # demo cannot read owner files
        v.post("/api/login", json={"username": "yash", "password": "owner-test-pw"})
        self.assertEqual(v.get("/api/files/run-0001/secret.docx").status_code, 200)
        self.assertEqual(v.get("/api/files/run-0001/..%2F..%2Fx.docx").status_code, 404)


class McpTool(unittest.TestCase):
    def test_public_mcp_caller_gets_demo_data(self):
        from jarvis.mcp import career_server as cs
        jd = "Software Engineer Intern. Must be a U.S. citizen. Pursuing a Master's degree."
        a = cs.analyze_job(jd, "Software Engineer Intern", account="owner", account_key="guess")
        b = cs.analyze_job(jd, "Software Engineer Intern", account="demo")
        self.assertEqual(a["eligibility"]["status"], b["eligibility"]["status"])
        self.assertEqual(json.dumps(cs.profile("owner", "guess")), json.dumps(cs.profile("demo", "")))


if __name__ == "__main__":
    unittest.main()


class DemoDefault(unittest.TestCase):
    """Default demo (2026-10-27): no fictional seed - a visitor starts with an empty board and no sample chat, and the
    banner says search and analysis are real while only the candidate master data (JSON) is synthetic."""
    def test_demo_starts_empty_and_says_what_is_real(self):
        from fastapi.testclient import TestClient
        import main
        main.DEMO_SEED = False
        v = TestClient(main.app)
        b = v.get("/api/board").json()
        self.assertEqual((b["mode"], b["jobs"], b["applications"]), ("demo", [], []))
        self.assertEqual(v.get("/api/demo/conversation").json()["conversation"], [])
        label = v.get("/api/me").json().get("demo_label", "")
        self.assertIn("job search and job analysis are real", label)
        self.assertIn("JSON", label)


class AdminClear(unittest.TestCase):
    """Owner-only reset before submission; needs the exact phrase; visitors cannot call it."""
    def test_clear_owner_and_demo(self):
        from fastapi.testclient import TestClient
        import main
        main.DEMO_SEED = True
        v = TestClient(main.app)
        self.assertTrue(v.get("/api/board").json()["jobs"])                       # a seeded visitor sandbox exists
        self.assertEqual(v.post("/api/admin/clear?scope=demo", json={"confirm": "DELETE ALL"}).status_code, 404)
        o = TestClient(main.app)
        self.assertEqual(o.post("/api/login", json={"username": "yash", "password": "owner-test-pw"}).status_code, 200)
        main.BOARD.save_jobs("owner", [{"company": "Acme", "title": "SWE Intern", "apply_url": "https://x/1"}], "chat")
        self.assertEqual(o.post("/api/admin/clear?scope=owner", json={"confirm": "delete"}).status_code, 422)
        self.assertTrue(main.BOARD.list_jobs("owner"))
        r = o.post("/api/admin/clear?scope=owner", json={"confirm": "DELETE ALL"}).json()
        self.assertEqual(r["deleted"]["jobs"], 1)
        self.assertEqual(main.BOARD.list_jobs("owner"), [])
        r = o.post("/api/admin/clear?scope=demo", json={"confirm": "DELETE ALL"}).json()
        self.assertGreaterEqual(r["sandboxes"], 1)
        main.DEMO_SEED = False
        self.assertEqual(v.get("/api/board").json()["jobs"], [])


class AnalyzeOutcomes(unittest.TestCase):
    """Review finding 10: completion is separate from eligibility - eligible -> analyzed, blocked -> rejected (with the
    quote), undecided -> needs_review (never green). Real handler, simulated analyzer, in-memory board."""
    def test_three_outcomes(self):
        from fastapi.testclient import TestClient
        import main
        from jarvis import workflow
        orig = workflow.analyze
        outcomes = {
            "A": {"status": "eligible", "findings": []},
            "B": {"status": "blocked", "findings": [{"rule": "degree_level_phd", "severity": "block", "quote": "Currently has ... a Ph.D."}]},
            "C": {"status": "eligible", "findings": [{"rule": "needs_review", "severity": "warn", "quote": "Must be a junior or senior"}]},
            "D": {"status": None, "findings": []},
        }

        async def fake(account, key, job):
            return {"summary": "s", "eligibility": outcomes[job["title"][-1]], "keywords": [], "have": [], "missing": [], "trace": []}
        workflow.analyze = fake
        try:
            o = TestClient(main.app)
            self.assertEqual(o.post("/api/login", json={"username": "yash", "password": "owner-test-pw"}).status_code, 200)
            main.BOARD.save_jobs("owner", [{"company": "Acme", "title": f"Intern {x}", "apply_url": f"https://x/{x}",
                                            "description": "Software intern. " * 30} for x in "ABCD"], "chat")
            got = {}
            for j in o.get("/api/board").json()["jobs"]:
                if j["company"] == "Acme":
                    r = o.post(f"/api/board/jobs/{j['key']}/analyze").json()
                    got[j["title"][-1]] = (r["screening"], r.get("screening_quote"), r.get("title"))
            self.assertEqual(got["A"][0], "analyzed")
            self.assertEqual(got["B"][:2], ("rejected", "Currently has ... a Ph.D."))
            self.assertEqual(got["C"][0], "needs_review")
            self.assertEqual(got["D"][0], "needs_review")
            self.assertEqual(got["A"][2], "Intern A")                       # the UI names the job in its message
            board = {j["title"][-1]: j for j in o.get("/api/board").json()["jobs"] if j["company"] == "Acme"}
            self.assertTrue(all(board[x]["analysis_state"] == "complete" for x in "ABCD"))
            self.assertEqual(board["C"]["screening"], "needs_review")
        finally:
            workflow.analyze = orig
            main.BOARD.clear_account("owner")

