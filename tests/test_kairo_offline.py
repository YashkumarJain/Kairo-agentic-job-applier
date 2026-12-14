"""Kairo (2026-11-04) offline tests: durable queue (Build all / Analyze all / daily run), verified posting times, the
daily 6 AM schedule (DST), the server-side 24-hour move, uploads (every PDF page, several files, link checks),
approval-before-submit, Gmail, voice wake phrase, the user's stated form answers and the LLM cost meter.
No network, no API keys."""
import asyncio
import json
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jarvis.board import MemoryBoard, job_key  # noqa: E402
from jarvis.v3 import fresh as F  # noqa: E402
from jarvis.v3 import jobqueue as Q  # noqa: E402

PT = ZoneInfo("America/Los_Angeles")


def run(coro):
    return asyncio.run(coro)


async def drain(b, bk, kind, timeout=10):
    Q.ensure_worker(b, bk, kind)
    t0 = time.time()
    while time.time() - t0 < timeout:
        t = Q.WORKERS.get((bk, kind))
        if t is None or t.done():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("queue did not finish")


# ---------------------------------------------------------------- durable queue
class DurableQueue(unittest.TestCase):
    def setUp(self):
        self.b, self.bk = MemoryBoard(), "owner"
        Q.WORKERS.clear()

    def test_one_at_a_time_in_order_and_state_is_stored(self):
        seen, active = [], {"n": 0, "max": 0}

        async def h(b, bk, item):
            active["n"] += 1
            active["max"] = max(active["max"], active["n"])
            await asyncio.sleep(0.01)
            seen.append(item["key"])
            active["n"] -= 1
            return {"built": True}
        Q.HANDLERS["t1"] = h

        async def go():
            Q.enqueue(self.b, self.bk, "t1", [{"key": k, "label": k} for k in ("a", "b", "c")])
            await drain(self.b, self.bk, "t1")
        run(go())
        self.assertEqual(seen, ["a", "b", "c"])
        self.assertEqual(active["max"], 1)                                  # never two builds at once
        s = Q.summary(Q.get(self.b, self.bk, "t1"))                         # progress lives in the store, not in memory
        self.assertEqual((s["running"], s["total"], s["built"], s["failed"]), (False, 3, 3, 0))

    def test_transient_error_retried_then_real_error_reported_and_retry_failed(self):
        calls = {"a": 0, "b": 0}

        async def h(b, bk, item):
            calls[item["key"]] += 1
            if item["key"] == "a" and calls["a"] == 1:
                raise RuntimeError("all providers failed (429 rate limit)")      # transient: tried again
            if item["key"] == "b":
                raise RuntimeError("this job has no description to analyze")     # real: failed with the reason
            return {}
        Q.HANDLERS["t2"] = h

        async def go():
            Q.enqueue(self.b, self.bk, "t2", [{"key": "a"}, {"key": "b"}])
            await drain(self.b, self.bk, "t2")
        run(go())
        s = Q.summary(Q.get(self.b, self.bk, "t2"))
        self.assertEqual((s["built"], s["failed"], calls["a"]), (1, 1, 2))
        self.assertIn("no description", s["failures"][0]["error"])
        r = Q.retry_failed(self.b, self.bk, "t2")
        self.assertEqual((r["requeued"], r["running"]), (1, True))

    def test_dead_worker_lease_is_taken_over(self):
        # another server copy was building 'a' and died: its lease expired, the item goes back to the queue
        self.b.doc_set(self.bk, "queues", "t3", {"kind": "t3", "running": True, "stop": False,
                                                 "lease": {"owner": "dead-instance", "until": time.time() - 5},
                                                 "items": [{"key": "a", "state": "running", "attempts": 1},
                                                           {"key": "b", "state": "queued", "attempts": 0}]})
        done = []

        async def h(b, bk, item):
            done.append(item["key"])
            return {}
        Q.HANDLERS["t3"] = h
        run(drain(self.b, self.bk, "t3"))
        self.assertEqual(sorted(done), ["a", "b"])
        self.assertFalse(Q.get(self.b, self.bk, "t3")["running"])

    def test_live_lease_elsewhere_is_respected(self):
        self.b.doc_set(self.bk, "queues", "t4", {"kind": "t4", "running": True, "lease": {"owner": "other", "until": time.time() + 60},
                                                 "items": [{"key": "a", "state": "running", "attempts": 1}]})
        Q.HANDLERS["t4"] = lambda *a: None

        async def go():
            return Q.ensure_worker(self.b, self.bk, "t4")
        self.assertFalse(run(go()))                                          # no second worker on the same queue

    def test_stop_skips_the_rest_and_on_done_runs(self):
        hits, done = [], []

        async def h(b, bk, item):
            hits.append(item["key"])
            Q.stop(b, bk, "t5")
            return {}
        Q.HANDLERS["t5"] = h
        Q.ON_DONE["t5"] = lambda b, bk, s, items: done.append(s["skipped"])

        async def go():
            Q.enqueue(self.b, self.bk, "t5", [{"key": "a"}, {"key": "b"}, {"key": "c"}])
            await drain(self.b, self.bk, "t5")
        run(go())
        self.assertEqual(hits, ["a"])
        self.assertEqual(Q.summary(Q.get(self.b, self.bk, "t5"))["skipped"], 2)

    def test_front_puts_24h_jobs_ahead_of_waiting_ones(self):
        b = MemoryBoard()
        Q.enqueue(b, "owner", "submit", [{"key": "a"}, {"key": "b"}])
        Q.enqueue(b, "owner", "submit", [{"key": "f", "data": {"fresh": True}}], front=True)
        items = Q.get(b, "owner", "submit")["items"]
        self.assertEqual([i["key"] for i in items], ["f", "a", "b"])
        self.assertEqual(items[0]["data"], {"fresh": True})

    def test_enqueue_does_not_duplicate_queued_keys(self):
        Q.enqueue(self.b, self.bk, "t6", [{"key": "a"}])
        s = Q.enqueue(self.b, self.bk, "t6", [{"key": "a"}, {"key": "b"}])
        self.assertEqual(s["total"], 2)


# ---------------------------------------------------------------- daily schedule (6 AM Pacific, DST-safe)
class Schedule(unittest.TestCase):
    def at(self, y, m, d, h, mi=0):
        return datetime(y, m, d, h, mi, tzinfo=PT).timestamp()

    def test_next_run_is_6am_pacific_across_dst(self):
        for (y, m, d, h) in [(2026, 11, 1, 7), (2027, 3, 13, 9), (2027, 3, 14, 1), (2026, 11, 4, 5)]:
            nxt = datetime.fromtimestamp(F.next_run_at(self.at(y, m, d, h)), PT)
            self.assertEqual((nxt.hour, nxt.minute), (6, 0), (y, m, d, h, nxt))
        self.assertIsNone(F.next_run_at(time.time(), paused=True))

    def test_due_once_per_day_at_or_after_6(self):
        self.assertFalse(F.due({}, self.at(2026, 11, 5, 5, 59)))
        self.assertTrue(F.due({}, self.at(2026, 11, 5, 6, 0)))
        ran = {"last_run": {"started": self.at(2026, 11, 5, 6, 1)}}
        self.assertFalse(F.due(ran, self.at(2026, 11, 5, 9)))
        self.assertTrue(F.due(ran, self.at(2026, 11, 6, 6)))
        self.assertFalse(F.due({"paused": True}, self.at(2026, 11, 6, 7)))


# ---------------------------------------------------------------- verified posting time
NOW = datetime(2026, 11, 5, 8, 0, tzinfo=PT).timestamp()
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")  # noqa: E731


class PostingTime(unittest.TestCase):
    no_page = staticmethod(lambda url: "")

    def test_ats_api_time_wins(self):
        j = {"posted_ts": iso(NOW - 3 * 3600), "posted_ts_source": "greenhouse api", "apply_url": "https://x"}
        v = F.verify_posting_time(j, NOW, fetch=lambda u: '"datePosted": "2026-10-01"')
        self.assertEqual((round((NOW - v["ts"]) / 3600), v["precision"]), (3, "exact"))
        self.assertIn("greenhouse", v["source"])

    def test_posting_page_schema_date(self):
        page = '<script type="application/ld+json">{"@type":"JobPosting","datePosted":"2026-11-05T04:30:00-08:00"}</script>'
        v = F.verify_posting_time({"apply_url": "https://acme.wd1.myworkdayjobs.com/x"}, NOW, fetch=lambda u: page, use_web=False)
        self.assertEqual((v["precision"], round((NOW - v["ts"]) / 3600, 1)), ("exact", 3.5))
        self.assertIn("schema.org", v["source"])

    def test_web_search_relative_time(self):
        hits = lambda co, ti: [{"title": "Stripe Software Engineer Intern - LinkedIn", "url": "https://www.linkedin.com/jobs/view/1",  # noqa: E731
                                "content": "Stripe · Seattle, WA · 5 hours ago · Software Engineer Intern, Summer 2027"}]
        v = F.verify_posting_time({"company": "Stripe", "title": "Software Engineer Intern"}, NOW, fetch=self.no_page, search=hits)
        self.assertEqual((round((NOW - v["ts"]) / 3600), v["precision"], v["source"]), (5, "exact", "web search (linkedin.com)"))

    def test_web_hit_for_another_company_is_ignored_and_nothing_confirms(self):
        hits = lambda co, ti: [{"title": "Other Corp intern", "url": "https://x.com", "content": "Other Corp 2 hours ago"}]  # noqa: E731
        self.assertIsNone(F.verify_posting_time({"company": "Stripe", "title": "Software Engineer Intern"}, NOW,
                                                fetch=self.no_page, search=hits))

    def test_date_only_is_not_strict(self):
        v = F.verify_posting_time({"posted": "2026-11-05", "company": "A", "title": "B"}, NOW, fetch=self.no_page, search=lambda c, t: [])
        self.assertEqual(v["precision"], "date")
        self.assertLessEqual(v["ts"], NOW)

    def test_select_keeps_24h_newest_first_caps_and_dedupes(self):
        found = [{"company": f"C{i}", "title": "SWE Intern", "posted_ts": iso(NOW - i * 3600), "posted_ts_source": "lever api",
                  "apply_url": f"https://jobs.lever.co/c{i}/1"} for i in range(1, 60)]
        found.append({"company": "NoTime", "title": "SWE Intern"})                              # cannot be verified
        existing = {job_key("C1", "SWE Intern"): {"analysis": {"x": 1}}}                       # already on your board
        keep, st = F.select(found, existing, NOW, cap=40, fetch=self.no_page, search=lambda c, t: [], use_web=True, resolver=lambda pool: None)
        self.assertEqual(st["unverified"], 1)
        self.assertEqual(st["already"], 1)
        self.assertEqual(st["older"], 59 - 1 - 23)                                             # C25..C59 are older than 24 h
        self.assertEqual(len(keep), 23)                                                       # C2..C24 (24 h exactly still counts; under the cap of 40)
        self.assertEqual(keep[0]["company"], "C2")
        self.assertTrue(all(k["fresh"] and abs(k["fresh_until"] - (F.parse_ts(k["posted_ts"]) + 86400)) < 1 for k in keep))
        keep2, st2 = F.select(found[:50], {}, NOW + 0, cap=5, fetch=self.no_page, search=lambda c, t: [], resolver=lambda pool: None)
        self.assertEqual((len(keep2), st2["capped"]), (5, 19))        # 24 in the window, 5 kept


# ---------------------------------------------------------------- 24-hour move (server-side) and the board
class TwentyFourHours(unittest.TestCase):
    def setUp(self):
        self.b, self.bk = MemoryBoard(), "owner"
        now = time.time()
        self.b.save_jobs(self.bk, [{"company": "Old", "title": "Intern A", "fresh": True, "fresh_until": now - 5, "posted_ts": iso(now - 86405)},
                                   {"company": "New", "title": "Software Engineer Intern", "fresh": True, "fresh_until": now + 3600, "posted_ts": iso(now - 82800)}],
                         "daily-1", "pending")

    def test_expire_moves_only_jobs_past_24h(self):
        self.assertEqual(F.expire(self.b, self.bk), 1)
        jobs = {j["company"]: j for j in self.b.list_jobs(self.bk)}
        self.assertFalse(jobs["Old"]["fresh"])
        self.assertTrue(jobs["New"]["fresh"])
        self.assertEqual([j["company"] for j in F.fresh_jobs(self.b, self.bk)], ["New"])

    def test_stage_from_real_results(self):
        k = job_key("New", "Software Engineer Intern")
        self.assertEqual(F.fresh_jobs(self.b, self.bk)[0]["stage"], "analyzing")
        self.b.update_job(self.bk, k, {"screening": "analyzed"})
        self.assertEqual(F.fresh_jobs(self.b, self.bk)[0]["stage"], "building")
        self.b.save_application(self.bk, {"key": k, "company": "New", "title": "Software Engineer Intern", "status": "resume_ready", "resume_name": "r.docx"})
        self.assertEqual(F.fresh_jobs(self.b, self.bk)[0]["stage"], "ready")

    def test_daily_run_saves_fresh_jobs_and_queues_them(self):
        now = time.time()
        b, bk = MemoryBoard(), "owner"
        Q.HANDLERS["daily"] = lambda *a: None            # not started in this test (no loop worker)

        def search(profile):
            return {"jobs": [{"company": "Ramp", "title": "FDE Intern", "posted_ts": iso(now - 7200), "posted_ts_source": "ashby api",
                              "apply_url": "https://jobs.ashbyhq.com/ramp/1", "description": "x"},
                             {"company": "Late", "title": "Intern", "posted_ts": iso(now - 3 * 86400), "posted_ts_source": "ashby api"}]}

        async def go():
            Q.WORKERS.clear()
            return await F.run_daily(b, bk, {}, by="test", search_fn=search, fetch=lambda u: "", search=lambda c, t: [])
        rec = run(go())
        self.assertEqual((rec["state"], rec["stats"]["kept"], rec["stats"]["older"]), ("preparing", 1, 1))
        j = b.get_job(bk, job_key("Ramp", "FDE Intern"))
        self.assertTrue(j["fresh"] and j["daily_run"] == rec["id"] and j["posted_ts_source"].startswith("employer"))
        self.assertEqual([it["key"] for it in Q.get(b, bk, "daily")["items"]], [job_key("Ramp", "FDE Intern")])
        st = F.get_state(b, bk)
        self.assertEqual((st["running"], st["last_run"]["id"]), (False, rec["id"]))

    def test_finish_run_records_cost(self):
        b, bk = MemoryBoard(), "owner"
        F.set_state(b, bk, last_run={"id": "r1", "state": "preparing", "search_cost": {"usd": 0.01}}, history=[])
        F.finish_run(b, bk, {"failed": 0}, [{"result": {"built": True, "cost": {"usd": 0.03, "calls": 9}}},
                                            {"result": {"built": False, "cost": {"usd": 0.01, "calls": 3}}}])
        lr = F.get_state(b, bk)["last_run"]
        self.assertEqual((lr["state"], lr["built"], lr["total_usd"], lr["usd_per_job"]), ("done", 1, 0.05, 0.02))


# ---------------------------------------------------------------- uploads: every PDF page, several files, link check
class Uploads(unittest.TestCase):
    def test_every_pdf_page_and_scanned_pages(self):
        from jarvis.v3 import intake
        data = (ROOT / "tests/fixtures/kairo/three_pages.pdf").read_bytes()
        pages = intake.pdf_pages(data)
        self.assertEqual(len(pages), 3)
        calls = []

        async def fake_ask(content):
            calls.append(content)
            text = " ".join(c.get("text", "") for c in content if c["type"] == "text")
            jobs = []
            if "Stripe" in text:
                jobs.append({"company": "Stripe", "title": "Software Engineer Intern"})
            if "Ramp" in text:
                jobs.append({"company": "Ramp", "title": "Forward Deployed Engineer Intern"})
            return jobs, "fake:model", None
        orig_ask, orig_render = intake._ask, intake.render_pages
        intake._ask = fake_ask
        intake.render_pages = lambda d, idx, scale=1.6: [b"PNG"] * len(idx)
        try:
            r = run(intake.extract_jobs(data, "application/pdf"))
        finally:
            intake._ask, intake.render_pages = orig_ask, orig_render
        self.assertEqual(r["pages"], 3)
        self.assertEqual(sorted(j["company"] for j in r["jobs"]), ["Ramp", "Stripe"])        # text from page 2 is read too
        self.assertTrue(any(any(c["type"] == "image_url" for c in call) for call in calls))   # the scanned page went as an image

    def test_check_link(self):
        from jarvis.v3 import intake
        ok = lambda u: (200, "<h1>Stripe</h1> Software Engineer Intern, Summer 2027", u)  # noqa: E731
        closed = lambda u: (200, "Stripe - This job is no longer accepting applications", u)  # noqa: E731
        gone = lambda u: (404, "", u)  # noqa: E731
        self.assertTrue(intake.check_link("https://stripe.com/jobs/1", "Stripe", "Software Engineer Intern", fetch=ok)["ok"])
        self.assertFalse(intake.check_link("https://stripe.com/jobs/1", "Stripe", "Software Engineer Intern", fetch=closed)["ok"])
        self.assertFalse(intake.check_link("https://stripe.com/jobs/1", "Stripe", "Software Engineer Intern", fetch=gone)["ok"])
        self.assertFalse(intake.check_link("https://www.linkedin.com/jobs/1", "Stripe", "SWE Intern", fetch=ok)["ok"])
        other = lambda u: (200, "Acme careers: Data Analyst", u)  # noqa: E731
        self.assertIn("does not mention", intake.check_link("https://acme.com/jobs/1", "Stripe", "Software Engineer Intern", fetch=other)["why"])

    def test_failed_link_goes_to_needs_review_with_reason(self):
        from jarvis.v3 import intake
        bad = lambda url, co, ti: {"ok": False, "why": "the page says the posting is closed", "url": url}  # noqa: E731
        ready, need = intake.to_board_jobs([{"company": "Stripe", "title": "SWE Intern", "url": "https://stripe.com/jobs/1"}],
                                           search_fn=lambda **k: {"jobs": []}, check=bad)
        self.assertEqual((len(ready), len(need)), (0, 1))
        self.assertIn("closed", need[0]["origin_note"])
        good = lambda url, co, ti: {"ok": True, "why": "the page opens and names this company and role", "url": url}  # noqa: E731
        ready, need = intake.to_board_jobs([{"company": "Stripe", "title": "SWE Intern", "url": "https://stripe.com/jobs/1"}], check=good)
        self.assertEqual((len(ready), len(need)), (1, 0))

    def test_dedupe_across_files(self):
        from jarvis.v3 import intake
        out = intake.dedupe([{"company": "Ramp", "title": "FDE Intern", "_file": "a.png"},
                             {"company": "ramp", "title": "FDE intern", "url": "https://jobs.ashbyhq.com/ramp/1", "_file": "b.pdf"}])
        self.assertEqual((len(out), out[0].get("url")), (1, "https://jobs.ashbyhq.com/ramp/1"))


# ---------------------------------------------------------------- voice, answers, cost meter, connectors
class Misc(unittest.TestCase):
    def test_wake_phrase(self):
        from jarvis.v3 import voice
        self.assertEqual(voice.strip_wake("Hey, Cairo, open the resume page"), (True, "open the resume page"))
        self.assertEqual(voice.strip_wake("hey kairo what's new today"), (True, "what's new today"))
        self.assertEqual(voice.strip_wake("open the resume page")[0], False)
        self.assertNotIn("http", voice.speakable("See **this** [S1] https://x.com/a"))

    def test_voice_cannot_submit(self):
        js = (ROOT / "static/kairo.js").read_text(encoding="utf-8")
        self.assertIn("const NEVER = /\\b(submit|approve|approval", js)
        self.assertNotIn("/api/apply/approve", js)                               # voice code never calls the approval endpoint

    def test_stated_form_answers(self):
        from jarvis.v3.apply import answers as A
        std = {"eeo_voluntary": "answer", "gender": "Male", "race": "Asian", "hispanic_latino": False, "address_street": "123 Example St",
               "address_zip": "90007", "how_heard": "company website", "previous_employers": ["EY", "University of Southern California"]}
        prof = {"contact": {"first_name": "Y", "last_name": "J", "full_name": "Y J", "resume_email": "owner@example.com", "city": "Los Angeles", "state": "CA"}}
        c = A.Ctx(profile=prof, std=std, job={"company": "Stripe"})
        r = lambda lab, kind="select", opts=None: A.rule({"label": lab, "kind": kind, "options": opts or []}, c)  # noqa: E731
        self.assertEqual(r("Gender", opts=["Female", "Male", "Decline"])[1]["option"], "Male")
        self.assertEqual(r("Are you Hispanic/Latino?", opts=["Yes", "No", "Decline"])[1]["option"], "No")
        self.assertEqual(r("Race", opts=["White", "Asian (Not Hispanic or Latino)"])[1]["option"], "Asian (Not Hispanic or Latino)")
        self.assertEqual(r("How did you hear about us?", opts=["LinkedIn", "Company Website"])[1]["option"], "Company Website")
        self.assertEqual(r("Have you previously worked for Stripe?", "radio", ["Yes", "No"])[1]["option"], "No")
        self.assertEqual(r("Email", "email")[1]["value"], "owner@example.com")
        self.assertEqual(r("Address Line 1", "text")[1]["value"], "123 Example St")

    def test_cost_meter(self):
        from jarvis.llm import router
        with router.meter() as m:
            router.record("openai", "gpt-6-luna", 1_000_000, 0)
            with router.meter() as inner:
                router.record("groq", "openai/gpt-oss-120b", 0, 1_000_000)
        self.assertEqual((m.calls, inner.calls), (2, 1))
        self.assertAlmostEqual(m.usd, 0.10 + 0.60, places=4)

    def test_connector_keeps_posting_time(self):
        from jarvis.discovery.connectors import parse_greenhouse, parse_lever
        g = parse_greenhouse({"jobs": [{"id": 1, "title": "SWE Intern", "first_published": "2026-11-05T09:15:00-08:00",
                                        "updated_at": "2026-11-05T10:00:00-08:00", "content": "", "location": {"name": "NYC"}}]}, "acme")
        self.assertEqual((g[0].posted_ts, g[0].posted_ts_source), ("2026-11-05T17:15:00+00:00", "greenhouse api"))
        lv = parse_lever([{"id": "x", "text": "SWE Intern", "createdAt": 1793900000000, "categories": {}, "descriptionPlain": ""}], "acme")
        self.assertTrue(lv[0].posted_ts.startswith("2026-"))

    def test_gaps_models_are_module_level(self):
        from jarvis.v3.apply import routes
        self.assertTrue(hasattr(routes, "GapsIn") and hasattr(routes, "GapAnswer"))   # was the "[object Object]" 422


class OfficialLinks(unittest.TestCase):
    def test_third_party_link_replaced_by_employer_posting(self):
        from jarvis.v3 import official
        board = lambda **kw: {"jobs": [{"title": "Software Engineering Intern - HP IQ", "apply_url": "https://hp.wd5.myworkdayjobs.com/x/job/1"}]}  # noqa: E731
        jobs = [{"company": "HP", "title": "Software Engineering Intern - HP IQ", "apply_url": "https://jobright.ai/jobs/info/abc"},
                {"company": "Ramp", "title": "FDE Intern", "apply_url": "https://jobs.ashbyhq.com/ramp/1"}]
        out = official.fix_jobs(jobs, search_fn=board, web=lambda c, t: [], check=lambda *a: {"ok": True, "why": "ok"})
        self.assertEqual((out["checked"], out["fixed"]), (1, 1))                         # the employer link is left alone
        self.assertEqual(jobs[0]["apply_url"], "https://hp.wd5.myworkdayjobs.com/x/job/1")
        self.assertEqual(jobs[0]["third_party_url"], "https://jobright.ai/jobs/info/abc")

    def test_web_search_only_ats_or_careers_and_checked(self):
        from jarvis.v3 import official
        web = lambda c, t: [{"url": "https://www.linkedin.com/jobs/view/1", "title": "Software Engineer Intern"},       # noqa: E731
                            {"url": "https://boards.greenhouse.io/acme/jobs/9", "title": "Software Engineer Intern - Acme"}]
        r = official.resolve({"company": "Acme", "title": "Software Engineer Intern", "apply_url": "https://jobright.ai/x"},
                             search_fn=lambda **k: {"jobs": []}, web=web, check=lambda u, c, t: {"ok": True, "why": "live", "url": u})
        self.assertEqual((r["ok"], r["url"]), (True, "https://boards.greenhouse.io/acme/jobs/9"))

    def test_unresolved_never_keeps_the_third_party_link(self):
        from jarvis.v3 import official
        jobs = [{"company": "Nowhere", "title": "Intern", "apply_url": "https://jobright.ai/jobs/info/zz"}]
        official.fix_jobs(jobs, search_fn=lambda **k: {"jobs": []}, web=lambda c, t: [])
        self.assertEqual((jobs[0]["apply_url"], jobs[0]["needs_link"]), (None, True))


class AtsPass(unittest.TestCase):
    def test_only_proven_soft_and_hard_skills(self):
        from jarvis.v3 import resume_agent as RA
        prof = {"experience": [{"title": "Consultant", "bullets": [{"text": "Coordinated with stakeholders and clients on validation"}], "tech": ["PyTorch"]}]}
        pt = RA.profile_text(prof)
        # live test 2026-11-26: a soft skill the records only imply ('stakeholders') was flagged by the checker as stuffing;
        # it is added only when the records show it AND name it
        self.assertEqual(RA.soft_proven(["Communication", "Empathy", "Attention to detail"], pt), [])
        pt2 = RA.profile_text({"experience": [{"title": "Consultant", "bullets": [{"text": "Communicated test results to stakeholders and clients"}]}]})
        self.assertEqual(RA.soft_proven(["Communication", "Empathy"], pt2), ["Communication"])
        self.assertEqual(RA.hard_proven(["PyTorch", "Kubernetes"], pt), ["PyTorch"])

    def test_fact_summary(self):
        from jarvis.v3 import resume_agent as RA
        prof = {"education": [{"short": "M.S. Computer Science", "institution": "University of Southern California", "end_is_expected": True}],
                "experience": [{"title": "Technology Risk Consultant", "organization": "Ernst & Young", "employment_type": "full-time",
                                "start": "2022-07", "end": "2025-08"}]}
        self.assertEqual(RA.fact_summary(prof, ["Python", "SQL"], []),
                         "M.S. Computer Science student at USC with three years as a Technology Risk Consultant at EY; builds with Python and SQL.")


class RejectionReview(unittest.TestCase):
    JOB = {"company": "Coinbase", "title": "Forward Deployed Engineer Intern", "description": "We cannot sponsor visas for this role. Go, Kubernetes required.",
           "analysis": {"missing": [{"skill": "Go", "required": True}, {"skill": "Kubernetes", "required": True}, {"skill": "Rust"}],
                        "match_pct": 48, "eligibility": {"findings": [{"rule": "no_sponsorship", "quote": "We cannot sponsor visas"}]}}}

    def test_checks_are_facts(self):
        app = {"applied_at": 1000.0, "ats_match": 61, "quality": 78, "status": "rejected", "rejected_stage": "applied"}
        ck = __import__("jarvis.v3.rejection", fromlist=["x"]).checks(self.JOB, app, 1000.0 + 5 * 3600)
        self.assertEqual(ck["required_missing"], ["Go", "Kubernetes"])
        self.assertEqual(ck["hours_to_reject"], 5.0)
        self.assertIn("sponsor", ck["visa_line"])
        joined = " | ".join(ck["flags"])
        for want in ("Go, Kubernetes", "61/100", "automated screen", "no sponsorship"):
            self.assertIn(want, joined)

    def test_review_saves_and_labels_uncertainty(self):
        from jarvis.v3 import rejection as RJ

        async def fake(task, msgs, **kw):
            self.assertIn("RESUME SENT", msgs[1]["content"])
            return {"text": json.dumps({"verdict": "Likely screened out on Go/Kubernetes", "resume_factors": [{"factor": "Missing Go", "evidence": "Go required", "confidence": "likely", "fix": "skip Go-heavy roles"}],
                                        "other_factors": [{"factor": "Visa", "evidence": "We cannot sponsor visas", "confidence": "likely"}], "keep": ["FDE projects"], "next_time": ["x"]}),
                    "route": {"provider_name": "Fake", "model": "m"}}
        b = MemoryBoard()
        b._col("owner", "jobs")["k1"] = {**self.JOB, "key": "k1"}
        b.save_application("owner", {"key": "k1", "company": "Coinbase", "title": "FDE Intern", "status": "rejected", "review_pending": True,
                                     "resume_text": "Yashkumar Jain ...", "applied_at": 1.0})
        rv = run(RJ.run_and_save(b, "owner", "k1", {"body": "we decided not to move forward", "at": 2.0}, complete=fake))
        a = b.get_application("owner", "k1")
        self.assertEqual((a["review_pending"], a["rejection_review"]["verdict"]), (False, "Likely screened out on Go/Kubernetes"))
        self.assertEqual(rv["other_factors"][0]["factor"], "Visa")

    def test_email_rejection_queues_a_review(self):
        from jarvis.v3 import mail

        class G:
            def add_event(self, *a):
                return "x"
        b = MemoryBoard()
        b.save_application("owner", {"key": "k2", "company": "Coinbase", "title": "FDE Intern", "status": "applied"})
        mail.apply_stage(b, "owner", b.get_application("owner", "k2"), {"kind": "rejection", "summary": "no"},
                         {"id": "m1", "subject": "Update", "from": {"emailAddress": {"address": "no-reply@coinbase.com"}}, "body": {"content": "no"}}, G())
        a = b.get_application("owner", "k2")
        self.assertEqual((a["status"], a["rejected_stage"], a["review_pending"]), ("rejected", "applied", True))


if __name__ == "__main__":
    unittest.main()
