"""Auto-apply (v3) offline tests: resolver on three real scanned forms, limits, the apply queue with a fake bot,
Option A answers, Jarvis Fill routes. No network, no LLM, nothing is ever submitted."""
import asyncio
import json
import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FORMS = ROOT / "tests/fixtures/forms"

from jarvis.board import MemoryBoard          # noqa: E402
from jarvis.v3.apply import answers as A      # noqa: E402
from jarvis.v3.apply import runner as R       # noqa: E402

PROFILE = json.loads((ROOT / "private/profile.json").read_text()) if (ROOT / "private/profile.json").exists() else json.loads((ROOT / "corpus/demo_profile.json").read_text())
STD = {"work_authorized_us": True, "visa_status": "F-1 student visa (authorized for internships through CPT)", "sponsorship_internship": False,
       "sponsorship_future": True, "us_citizen": False, "permanent_resident": False, "protected_veteran": False, "disability": False,
       "start_date": "2027-05-15", "end_date": "2027-08-20", "relocate": True, "salary_monthly": 5000, "salary_annual": 60000, "salary_hourly": 29,
       "age_18_plus": True, "privacy_ack": True, "current_title": "Student Worker (Space Management)", "current_employer": "University of Southern California"}


def ctx(**kw):
    return A.Ctx(profile=PROFILE, std=STD, **kw)


def form(name):
    return json.loads((FORMS / f"{name}.json").read_text())


def by_label(res, frag):
    for k in ("answers", "pending", "human", "skipped", "essays"):
        for x in res[k]:
            if frag.lower() in x["label"].lower():
                return k, x
    return None, None


class Resolver(unittest.TestCase):
    def test_greenhouse_stripe(self):
        r = A.resolve(form("job-boards.greenhouse.io"), ctx(job={"company": "Stripe"}))
        k, x = by_label(r, "visa sponsorship, now or in the future")
        self.assertEqual(k, "answers"); self.assertTrue(x["option"].startswith("Yes"))           # user: future sponsorship = yes
        k, x = by_label(r, "eligible to work in Canada")
        self.assertEqual(k, "human")                                                              # non-US role is never guessed
        k, x = by_label(r, "BrightHire")
        self.assertEqual((k, x["category"]), ("pending", "recording_consent"))                    # consent is asked once
        k, x = by_label(r, "School")
        self.assertEqual(x.get("option"), "University of Southern California")
        self.assertTrue(any(a.get("file") == "resume" for a in r["answers"]))                     # "Attach" upload = resume

    def test_lever_palantir(self):
        r = A.resolve(form("jobs.lever.co"), ctx(job={"company": "Palantir"}))
        k, x = by_label(r, "Language Skill")
        self.assertEqual(sorted(x["options"]), ["English (ENG)", "Hindi (HIN)"])
        k, x = by_label(r, "legally authorized")
        self.assertEqual(x["option"], "Yes")
        k, x = by_label(r, "Singapore citizen")
        self.assertEqual(x["option"], "No")
        k, x = by_label(r, "Why do you want to work at Palantir")
        self.assertEqual(k, "essays"); self.assertTrue(x["auto"])
        k, x = by_label(r, "how you heard")
        self.assertEqual((k, x["category"]), ("pending", "how_heard"))

    def test_ashby_puzzle_is_human_only(self):
        r = A.resolve(form("jobs.ashbyhq.com"), ctx(job={"company": "Ramp"}))
        self.assertTrue(any("anti-bot" in h["reason"] for h in r["human"]))
        k, x = by_label(r, "experience building software in AWS")
        self.assertEqual(k, "essays"); self.assertFalse(x["auto"])                                # experience claims need approval

    def test_options_and_eeo(self):
        c = ctx()
        f = lambda label, opts, kind="select": {"id": "x", "label": label, "kind": kind, "options": opts, "required": True}   # noqa: E731
        self.assertEqual(A.rule(f("Gender", ["Male", "Female", "Decline To Self Identify"]), c)[1]["option"], "Decline To Self Identify")
        self.assertEqual(A.rule(f("Veteran Status", ["I am a protected veteran", "I am not a protected veteran", "I don't wish to answer"]), c)[1]["option"], "I am not a protected veteran")
        self.assertEqual(A.rule(f("What is your graduation date?", ["Earlier than Fall 2027", "Fall 2027", "Spring 2028"]), c)[1]["option"], "Fall 2027")
        self.assertEqual(A.rule(f("What is your GPA", ["3.4 - 3.5 (out of 4.0)", "3.6 or above (out of 4.0)"]), c)[1]["option"], "3.6 or above (out of 4.0)")
        self.assertEqual(A.rule(f("Will you require sponsorship for this internship?", ["Yes", "No"]), c)[1]["option"], "No")
        self.assertEqual(A.rule(f("Expected hourly rate", [], "text"), c)[1]["value"], "$29/hour")
        self.assertEqual(A.rule(f("Please select the country where you currently reside", ["Australia", "Canada", "United States"]), c)[1]["option"], "United States")
        self.assertNotEqual((A.rule(f("Will this be your final internship before graduating?", ["Yes", "No"], "radio"), c) or ("none",))[0], "answer")

    def test_password_only_for_jarvis_fill(self):
        f = {"id": "p", "label": "Password", "kind": "password", "required": True}
        self.assertEqual(A.rule(f, ctx())[0], "human")
        r = A.rule(f, ctx(allow_password=True, password="pw-test"))
        self.assertEqual(r[1]["value"], "pw-test")
        from jarvis.v3.apply.bot import _public
        self.assertNotIn("pw-test", json.dumps(_public({"label": "Password", **r[1]})))

    def test_category_learning_covers_other_wording(self):
        bank = {}
        A.learn(bank, {"category": "how_heard", "key": "x", "label": "How did you hear about us?"}, "Company website")
        fields = [{"id": "a", "label": "Please tell us how you heard about this opportunity.", "kind": "select", "required": True,
                   "options": ["LinkedIn", "Company Website", "Referral"]}]
        r = A.resolve(fields, ctx(bank=bank))
        self.assertEqual(r["answers"][0]["option"], "Company Website")


def sup(decision):
    async def complete(task, messages, **kw):
        return {"text": json.dumps({"decision": decision, "reason": f"test {decision}", "concerns": []}), "route": {}}
    return complete


class Queue(unittest.TestCase):
    def setUp(self):
        self.b, self.bk = MemoryBoard(), "owner"
        self.b.save_application(self.bk, {"key": "k1", "company": "Acme", "title": "SWE Intern", "status": "resume_ready",
                                          "apply_url": "https://job-boards.greenhouse.io/acme/jobs/1", "updated": time.time()})
        self.b.save_file(self.bk, "k1", "resume", "r.docx", b"PK..")
        self.b._col(self.bk, "jobs")["k1"] = {"key": "k1", "company": "Acme", "title": "Software Engineer Intern", "location": "Austin, TX",
                                               "screening": "analyzed", "apply_url": "https://job-boards.greenhouse.io/acme/jobs/1"}
        R.std_answers = lambda: STD                                                                # no private file needed
        import jarvis.accounts as acc
        acc.data = lambda account: {"profile": PROFILE, "apply_answers": STD}

    def test_limits(self):
        now = time.time()
        for i in range(R.DAILY):
            self.b.doc_set(self.bk, "apply_log", str(i), {"at": now - 60, "company": f"C{i}", "state": "submitted"})
        ok, why = R.limits_ok(self.b, self.bk, "Other", now)
        self.assertFalse(ok); self.assertIn("daily limit", why)
        b2 = MemoryBoard(); b2.doc_set("owner", "apply_log", "x", {"at": now - 3 * 86400, "company": "Acme Inc.", "state": "submitted"})
        self.assertFalse(R.limits_ok(b2, "owner", "acme inc", now)[0])
        self.assertTrue(R.limits_ok(b2, "owner", "Acme Inc", now + 8 * 86400)[0])

    def approve(self):
        self.b.update_application(self.bk, "k1", {"apply": {"approved": True, "approved_at": time.time()}})

    def test_never_submits_without_approval(self):
        self.b.doc_set(self.bk, "apply", "settings", {"auto_submit": False})                # the owner turned auto-submit off
        called = []

        async def fake(**kw):
            called.append(kw)
            return {"state": "submitted", "reason": "ok"}
        rec = asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=fake))
        self.assertEqual(rec["state"], "awaiting_approval")
        self.assertEqual(called, [])                                                     # the bot never even opened the form
        self.assertEqual(self.b.get_application(self.bk, "k1")["status"], "resume_ready")
        self.assertEqual(self.b.doc_list(self.bk, "apply_log"), [])

    def test_auto_submit_on_needs_no_approval(self):
        called = []

        async def fake(**kw):
            called.append(kw)
            return {"state": "submitted", "reason": "ok"}
        rec = asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=fake, sup_complete=sup("apply")))   # default: auto-submit on
        self.assertEqual(rec["state"], "submitted")
        self.assertEqual(len(called), 1)
        self.assertTrue(called[0]["ctx"].autopilot)
        self.assertEqual(self.b.get_application(self.bk, "k1")["supervisor"]["decision"], "apply")

    def test_supervisor_hold_and_skip_never_submit(self):
        for d in ("hold", "skip"):
            self.b.update_application(self.bk, "k1", {"supervisor": None, "apply": {}})
            called = []

            async def fake(**kw):
                called.append(kw)
                return {"state": "submitted"}
            rec = asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=fake, sup_complete=sup(d)))
            self.assertEqual(rec["state"], "supervisor_" + d)
            self.assertEqual(called, [])
            self.assertNotIn("k1", R.queue_keys(self.b, self.bk))                          # not re-queued every run
            self.assertNotIn("k1", R.retry_keys(self.b, self.bk))

    def test_rebuilt_resume_is_judged_again(self):
        async def fake(**kw):
            return {"state": "submitted"}
        asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=fake, sup_complete=sup("hold")))
        self.assertNotIn("k1", R.queue_keys(self.b, self.bk))
        self.b.update_application(self.bk, "k1", {"resume_name": "v2.docx", "ats_match": 92})          # rebuilt
        self.assertIn("k1", R.queue_keys(self.b, self.bk))
        self.assertEqual(asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=fake, sup_complete=sup("apply")))["state"], "submitted")

    def test_decisions_under_older_rules_are_redone(self):
        from jarvis.v3.apply import supervisor as SUP
        a = self.b.get_application(self.bk, "k1")
        self.b.update_application(self.bk, "k1", {"supervisor": {"decision": "hold", "by": "supervisor", "at": time.time(), "rules": 1,
                                                                 "resume_name": a.get("resume_name"), "ats_match": a.get("ats_match")},
                                                  "apply": {"state": "supervisor_hold"}})
        self.assertIsNone(SUP._fresh_decision(self.b.get_application(self.bk, "k1")))
        self.assertIn("k1", R.queue_keys(self.b, self.bk))

    def test_supervisor_silent_means_hold(self):
        async def broken(*a, **k):
            raise RuntimeError("no model")
        rec = asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=None, sup_complete=broken))
        self.assertEqual(rec["state"], "supervisor_hold")

    def test_your_approval_skips_the_supervisor(self):
        self.approve()

        async def fake(**kw):
            return {"state": "submitted"}

        async def never(*a, **k):
            raise AssertionError("the supervisor must not be asked")
        self.assertEqual(asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=fake, sup_complete=never))["state"], "submitted")

    def test_24h_applies_even_with_auto_submit_off(self):
        self.b.doc_set(self.bk, "apply", "settings", {"auto_submit": False})

        async def fake(**kw):
            return {"state": "submitted"}
        self.assertEqual(asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=fake, sup_complete=sup("apply")))["state"], "awaiting_approval")
        self.assertEqual(asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=fake, auto=True, sup_complete=sup("apply")))["state"], "submitted")

    def test_rules_floor_supervisor_cannot_rescue(self):
        self.b._col(self.bk, "jobs")["k1"]["location"] = "London, United Kingdom"
        from jarvis.v3.apply import supervisor as SUP
        d = asyncio.run(SUP.decide(self.b.get_job(self.bk, "k1"), self.b.get_application(self.bk, "k1"), [], complete=sup("apply"), auth="x"))
        self.assertEqual((d["decision"], d["by"]), ("skip", "rules"))

    def test_prepare_then_approve_then_submit(self):
        self.b.doc_set(self.bk, "apply", "settings", {"auto_submit": False})
        async def dry(**kw):
            self.assertTrue(kw["dry_run"])
            return {"state": "dry_run", "reason": "filled", "shot": "AAAA"}
        rec = asyncio.run(R.apply_one(self.b, self.bk, "k1", dry_run=True, runner=dry))
        self.assertEqual(rec["state"], "awaiting_approval")
        self.assertNotIn("k1", R.queue_keys(self.b, self.bk))                           # prepared: not prepared again
        self.approve()

        async def real(**kw):
            self.assertFalse(kw["dry_run"])
            return {"state": "submitted", "reason": "ok"}
        self.assertEqual(asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=real))["state"], "submitted")

    def test_submitted_moves_to_dashboard(self):
        async def fake(**kw):
            return {"state": "submitted", "reason": "ok", "ats": "greenhouse", "answers_used": [{"label": "Email", "answer": "x", "source": "approved answers"}]}
        self.approve()
        rec = asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=fake))
        a = self.b.get_application(self.bk, "k1")
        self.assertEqual((rec["state"], a["status"], a["applied_by"]), ("submitted", "applied", "agent"))
        self.assertEqual(len(self.b.doc_list(self.bk, "apply_log")), 1)
        self.assertEqual(asyncio.run(R.apply_one(self.b, self.bk, "k1", runner=fake))["reason"], "already applied")   # never twice

    def test_needs_answer_then_queue_skips(self):
        async def fake(**kw):
            return {"state": "needs_answer", "reason": "1 new", "pending": [{"id": "f1", "label": "Q?", "kind": "text", "options": [], "required": True, "key": "q", "category": None}]}
        asyncio.run(R.apply_one(self.b, self.bk, "k1", dry_run=True, runner=fake))
        self.assertEqual(self.b.get_application(self.bk, "k1")["apply"]["state"], "needs_answer")
        self.assertEqual(R.queue_keys(self.b, self.bk), [])                                         # waits for you, not retried blindly

    def test_dry_run_does_not_mark(self):
        async def fake(**kw):
            self.assertTrue(kw["dry_run"])
            return {"state": "dry_run", "reason": "filled"}
        asyncio.run(R.apply_one(self.b, self.bk, "k1", dry_run=True, runner=fake))
        self.assertEqual(self.b.get_application(self.bk, "k1")["status"], "resume_ready")
        self.assertEqual(self.b.doc_list(self.bk, "apply_log"), [])

    def test_match_app_for_jarvis_fill(self):
        self.assertEqual(R.match_app(self.b, self.bk, "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=1")["key"], "k1")
        self.assertIsNone(R.match_app(self.b, self.bk, "https://example.com/careers/123", "Some page"))


class FitGate(unittest.TestCase):
    def test_fit_levels(self):
        from jarvis.v3.fit import assess
        self.assertEqual(assess({"title": "12-Month Aerodynamics AI Industrial Placement", "location": "Silverstone, England, United Kingdom"})["level"], "ineligible")
        self.assertEqual(assess({"title": "ASIC Engineer Intern - Design Verification", "location": "Sunnyvale, CA"})["level"], "low")
        self.assertEqual(assess({"title": "Machine Learning Intern", "location": "Toronto, ON, CA"})["level"], "ineligible")
        self.assertEqual(assess({"title": "Forward Deployed Engineer, Internship", "location": "San Francisco, CA; London, UK"})["level"], "ok")
        self.assertEqual(assess({"title": "Software Engineer Intern", "location": "Boston, MA", "description": "6 months of parental leave"})["level"], "ok")
        self.assertEqual(assess({"title": "Software Engineer Intern", "location": "Remote"},
                                {"ai_reviews": {"reviews": [{"status": "ok", "score": 15}, {"status": "ok", "score": 25}]}})["level"], "low")

    def test_build_and_apply_queues_skip_low_fit(self):
        b = MemoryBoard()
        col = b._col("owner", "jobs")
        col["a"] = {"key": "a", "title": "Software Engineer Intern", "location": "Austin, TX", "screening": "analyzed"}
        col["b"] = {"key": "b", "title": "ASIC Engineer Intern", "location": "Sunnyvale, CA", "screening": "analyzed"}
        col["c"] = {"key": "c", "title": "Data Science Intern", "location": "London, UK", "screening": "analyzed"}
        self.assertEqual(R.build_keys(b, "owner"), ["a"])
        for k in "abc":
            b.save_application("owner", {"key": k, "company": k, "title": col[k]["title"], "status": "resume_ready", "updated": 1})
        self.assertEqual(R.queue_keys(b, "owner"), ["a"])

    def test_off_scope_resume_header_uses_own_role(self):
        from jarvis.resume import compose as C
        if not (ROOT / "private/profile.json").exists():
            self.skipTest("needs the owner profile")
        c = C.compose("Design verification of ASIC blocks with SystemVerilog and UVM.", "ASIC Engineer Intern - Design Verification", PROFILE)
        self.assertNotIn("ASIC", c["tagline"]); self.assertNotIn("ASIC", c["summary"] or "")
        self.assertTrue(c["tagline"].startswith("Software Engineer Intern"))


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # reuse an already-imported app (re-importing main twice in one process breaks the vector store's native module)
        if "main" in sys.modules and getattr(sys.modules["main"], "_v3_routes", None):
            cls.m = sys.modules["main"]
            return
        env = {"JARVIS_V3": "1", "JARVIS_OWNER_ONLY": "1", "JARVIS_SESSION_SECRET": "test-secret-not-real",
               "JARVIS_OWNER_PASSWORD": "owner-test-pw", "JARVIS_OWNER_USER": "yash", "CRON_SECRET": "cron-test"}
        for k, v in env.items():
            os.environ.setdefault(k, v)
        import main
        cls.m = main

    def login(self, c):
        if self.m.accounts.auth_enabled():
            r = c.post("/api/login", json={"username": os.environ.get("JARVIS_OWNER_USER", "yash"), "password": os.environ["JARVIS_OWNER_PASSWORD"]})
            self.assertEqual(r.status_code, 200, r.text)

    def test_answers_fill_and_mark(self):
        from fastapi.testclient import TestClient
        m = self.m
        b = m.BOARD
        key = "a" * 16
        b.save_application("owner", {"key": key, "company": "Palantir", "title": "Intern", "status": "resume_ready", "updated": time.time(),
                                     "apply_url": "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd",
                                     "apply": {"state": "needs_answer", "pending": [{"id": "f50", "label": "How did you hear about this opportunity?", "kind": "select",
                                                                                     "options": ["LinkedIn", "Company Website"], "required": True, "key": "x", "category": "how_heard"}]}})
        b.save_file("owner", key, "resume", "r.docx", b"PK..")
        import jarvis.v3.apply.answers as AA
        async def no_llm(*a, **k):
            return {}
        AA.draft_essays = no_llm
        async def no_drafts(p, c, complete=None):
            for x in p:
                x["draft"] = None
        AA.draft_pending = no_drafts
        import jarvis.accounts as acc
        acc.data = lambda account: {"profile": PROFILE, "apply_answers": STD}
        c = TestClient(m.app)          # no lifespan: the shared app's startup (MCP session manager) may run only once per process
        if True:
            self.login(c)
            r = c.post(f"/api/apply/{key}/answers", json={"answers": [{"id": "f50", "value": "Company Website"}], "retry": False})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("cat:how_heard", b.doc_get("owner", "apply", "bank"))
            fields = form("jobs.lever.co")
            r = c.post("/api/fill/resolve", json={"url": "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd/apply", "title": "Palantir", "fields": fields})
            self.assertEqual(r.status_code, 200, r.text)
            d = r.json()
            self.assertEqual(d["job"]["key"], key)
            self.assertTrue(any(x.get("file") for x in d["answers"]))                       # resume travels as a file
            how = next(x for x in fields if "how you heard" in x["label"].lower())
            self.assertEqual(next(x for x in d["answers"] if x["id"] == how["id"])["option"], "Palantir Website")   # learned "Company website" reused
            r = c.post("/api/fill/mark-applied", json={"url": "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd/apply"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(b.get_application("owner", key)["status"], "applied")
            self.assertEqual(c.get("/fill").status_code, 200)
            inst = c.get("/fill/install").text
            self.assertIn("javascript:", inst); self.assertIn("JarvisFillCore", inst)
            z = c.get("/fill/jarvis-fill-extension.zip")
            self.assertEqual(z.status_code, 200); self.assertEqual(z.content[:2], b"PK")


if __name__ == "__main__":
    unittest.main()
