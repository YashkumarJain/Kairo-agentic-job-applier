"""Regression tests for the live Meta search of 2026-10-26 (user report): PhD-only postings must be blocked once their
page is read, postings whose page was not read must never be counted as eligible, the page-reading budget is shared by
the whole search, the Jobs board keeps descriptions read earlier, and Analyze can read a page itself. No network."""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis.graph as G  # noqa: E402
from jarvis.analysis.eligibility import check  # noqa: E402
from jarvis.board import MemoryBoard  # noqa: E402
from jarvis.discovery import page_reader  # noqa: E402
from tests.test_planner_offline import Calls, _ORIG, job, run  # noqa: E402
from jarvis.llm import router  # noqa: E402

ME = {"citizen_or_pr": False, "visa": "F-1", "authorized_via": "CPT", "sponsorship_now": False, "sponsorship_future": True,
      "graduation": (2027, 12), "degree_level": "masters", "bachelor_year": 2022, "fulltime_years": 3.1, "gpa": 3.66,
      "available_terms": ["summer 2027"]}
PHD = ("Minimum Qualifications\nCurrently has, or is in the process of obtaining, a Ph.D. degree in engineering, materials "
       "science, chemistry, physics, or related field, with a focus on battery technology\nIntent to return to full-time "
       "degree program after completion of the internship")
MS = ("Minimum Qualifications\nCurrently has, or is in the process of obtaining, a Master's degree in Electrical Engineering, "
      "Computer Engineering, or a related technical field\nIntent to return to full-time degree program after completion "
      "of the internship")
_READ = page_reader.read_descriptions


def tearDownModule():
    router.complete, router.stream, G.mcp_call = _ORIG
    page_reader.read_descriptions = _READ
    G.DESC_LOOKUP = None


class EligibilityPhrasing(unittest.TestCase):
    def test_comma_after_obtaining_phd_is_blocked(self):         # Meta 'Battery Engineering Intern', Oct 26
        r = check("Battery Engineering Intern\n" + PHD, ME, title="Battery Engineering Intern")
        self.assertEqual(r["status"], "blocked")
        self.assertIn("degree_level_phd", [f["rule"] for f in r["findings"]])

    def test_comma_after_obtaining_masters_is_eligible(self):
        self.assertEqual(check("ASIC Engineer Intern\n" + MS, ME, title="ASIC Engineer Intern")["status"], "eligible")

    def test_ms_or_phd_is_eligible(self):
        t = "Currently has, or is in the process of obtaining, an MS or PhD degree in Electrical Engineering"
        self.assertEqual(check("Hardware Engineer Intern\n" + t, ME, title="Hardware Engineer Intern")["status"], "eligible")


def fake_reader(pages, calls):
    async def read(jobs, max_pages=10, concurrency=4, timeout_s=12.0, deadline_s=20.0):
        calls.append(deadline_s)
        n = 0
        for j in jobs:
            if not (j.get("description") or "").strip() and j["title"] in pages:
                j["description"] = pages[j["title"]]
                n += 1
        return {"read": n, "failed": 0, "skipped": sum(1 for j in jobs if not j.get("description")), "note": None}
    return read


class SearchScreening(unittest.TestCase):
    def setUp(self):
        G.DESC_LOOKUP = None

    def test_read_phd_page_is_blocked_and_unread_is_not_eligible(self):
        jobs = [job("Meta", "Battery Engineering Intern", "2026-10-26"), job("Meta", "ASIC Engineer Intern", "2026-10-25"),
                job("Meta", "Signal Integrity Intern", "2026-10-24")]          # third page "not read in time"
        calls = []
        page_reader.read_descriptions = fake_reader({"Battery Engineering Intern": PHD, "ASIC Engineer Intern": MS}, calls)
        plan = {"in_scope": True, "agents": ["job_search"], "search": {"roles": [], "companies": ["Meta"], "limit": 10}}
        _, final = run("Find the latest internship at meta", {"plan": plan}, Calls({(): jobs}))
        js = final["results"]["job_search"]
        self.assertEqual(js["eligible_total"], 1)                                 # only the page that was read and passed
        self.assertEqual(js["unchecked_total"], 1)
        self.assertEqual(js["hidden_by_eligibility"]["count"], 1)
        titles = [j["title"] for j in js["jobs"]]
        self.assertEqual(titles, ["ASIC Engineer Intern", "Signal Integrity Intern"])
        self.assertIn("requirements_not_read", js["jobs"][1]["warnings"])
        self.assertNotIn("requirements_not_read", js["jobs"][0].get("warnings") or [])
        self.assertEqual(sorted(j["title"] for j in final["found_jobs"]), ["ASIC Engineer Intern", "Signal Integrity Intern"])
        self.assertEqual([j["title"] for j in final["blocked_jobs"]], ["Battery Engineering Intern"])
        self.assertEqual(len(calls), 1)                  # an unread shortfall must not trigger slow re-searches

    def test_titles_with_phd_are_not_read(self):
        seen = []

        async def read(jobs, **kw):
            seen.extend(j["title"] for j in jobs)
            return {"read": 0, "failed": 0, "skipped": 0, "note": None}
        page_reader.read_descriptions = read
        jobs = [job("Meta", "Research Scientist Intern - Search - PhD"), job("Meta", "Software Engineer Intern")]
        plan = {"in_scope": True, "agents": ["job_search"], "search": {"roles": [], "companies": ["Meta"], "limit": 10}}
        run("meta internships", {"plan": plan}, Calls({(): jobs}))
        self.assertEqual(seen, ["Software Engineer Intern"])

    def test_descriptions_saved_on_the_board_are_reused(self):
        calls = []
        page_reader.read_descriptions = fake_reader({}, calls)
        G.DESC_LOOKUP = lambda account, jobs: {"https://x/Battery Engineering Intern": PHD}
        plan = {"in_scope": True, "agents": ["job_search"], "search": {"roles": [], "companies": ["Meta"], "limit": 10}}
        _, final = run("meta internships", {"plan": plan}, Calls({(): [job("Meta", "Battery Engineering Intern")]}))
        self.assertEqual([j["title"] for j in final["blocked_jobs"]], ["Battery Engineering Intern"])


class BoardMerge(unittest.TestCase):
    def test_description_read_earlier_is_kept_and_rejection_wins(self):
        b = MemoryBoard()
        j = {**job("Meta", "Battery Engineering Intern"), "description": PHD}
        b.save_jobs("owner", [j], "chat")
        b.save_jobs("owner", [{**job("Meta", "Battery Engineering Intern"), "warnings": ["requirements_not_read"]}], "chat")
        rec = b.list_jobs("owner")[0]
        full = b.get_job("owner", rec["key"])
        self.assertEqual(full["description"], PHD)
        self.assertNotIn("requirements_not_read", full["warnings"])
        self.assertEqual(b.descriptions("owner", [job("Meta", "Battery Engineering Intern")]),
                         {"https://x/Battery Engineering Intern": PHD})
        b.save_jobs("owner", [j], "chat", "rejected")
        self.assertEqual(b.get_job("owner", rec["key"])["screening"], "rejected")


class ReaderDeadline(unittest.TestCase):
    def test_pages_not_read_by_the_deadline_are_skipped(self):
        import types

        class Page:
            async def goto(self, *a, **k):
                await asyncio.sleep(5)

            async def close(self):
                pass

        class Ctx:
            async def new_page(self):
                return Page()

        async def ctx():
            return Ctx()
        orig = page_reader._context
        page_reader._context = ctx
        try:
            jobs = [{"apply_url": f"https://www.metacareers.com/jobs/{i}", "title": str(i)} for i in range(6)]
            t0 = asyncio.get_event_loop_policy().new_event_loop()
            r = t0.run_until_complete(_READ(jobs, max_pages=6, concurrency=3, deadline_s=0.3))
            t0.close()
        finally:
            page_reader._context = orig
        self.assertEqual(r["skipped"], 6)
        self.assertEqual(r["read"], 0)
        del types


class JobPostingData(unittest.TestCase):
    QUAL = ("Currently has, or is in the process of obtaining, a Master's Degree in Electrical Engineering, Computer Engineering "
            "or related areas&nbsp;Programming skills in C, C++&nbsp;Intent to return to degree-program after the completion of "
            "the internship/co-op Currently has, or is in the process of obtaining, a PhD degree in Electrical Engineering, "
            "Computer Engineering or related areas&nbsp;Experience in GenAI")

    def ld(self):
        import json
        return [json.dumps({"@context": "https://schema.org", "@type": "JobPosting", "title": "ASIC Engineer Intern, Architecture",
                            "description": "Meta is seeking an ASIC Engineer Intern. " * 8, "qualifications": self.QUAL})]

    def test_meta_lists_are_split_and_preferred_phd_is_not_a_blocker(self):     # live posting, Oct 26
        t = page_reader.jobposting_text(self.ld())
        self.assertIn("Minimum Qualifications\nCurrently has, or is in the process of obtaining, a Master's", t)
        self.assertIn("internship/co-op\n\nPreferred Qualifications\nCurrently has, or is in the process of obtaining, a PhD", t)
        self.assertEqual(check("ASIC Engineer Intern - Architecture\n" + t, ME, title="ASIC Engineer Intern - Architecture")["status"],
                         "eligible")

    def test_same_ending_lines_are_told_apart(self):     # rendered page: MS required, PhD preferred, identical line endings
        t = ("Minimum Qualifications\nCurrently has, or is in the process of obtaining, a Master's Degree in Electrical "
             "Engineering, Computer Engineering or related areas\nIntent to return to degree-program after the internship\n"
             "Preferred Qualifications\nCurrently has, or is in the process of obtaining, a PhD degree in Electrical "
             "Engineering, Computer Engineering or related areas\nExperience in GenAI")
        self.assertEqual(check("ASIC Engineer Intern\n" + t, ME, title="ASIC Engineer Intern")["status"], "eligible")

    def test_not_a_jobposting_gives_nothing(self):
        self.assertIsNone(page_reader.jobposting_text(['{"@type": "Organization", "name": "Meta"}', "not json"]))


class SameTitle(unittest.TestCase):
    def test_same_title_different_postings_are_kept_apart_and_old_keys_stay(self):
        b = MemoryBoard()
        a1 = {**job("Meta", "Research Scientist Intern - Robotics"), "apply_url": "https://www.metacareers.com/jobs/1"}
        a2 = {**job("Meta", "Research Scientist Intern - Robotics"), "apply_url": "https://www.metacareers.com/jobs/2"}
        b.save_jobs("owner", [a1], "chat")
        first = b.list_jobs("owner")[0]["key"]
        b.save_jobs("owner", [a1, a2], "chat")
        b.save_jobs("owner", [a2, a1], "chat")                      # order does not matter, nothing is duplicated
        rows = b.list_jobs("owner")
        self.assertEqual(len(rows), 2)
        self.assertIn(first, [r["key"] for r in rows])                # the first posting keeps its original key
        self.assertEqual({r["apply_url"] for r in rows}, {a1["apply_url"], a2["apply_url"]})


class FakeFirestore:
    """Just enough of google.cloud.firestore for FirestoreBoard.save_jobs / descriptions / get_job."""
    def __init__(self):
        self.data = {}

    class Doc:
        def __init__(self, db, path):
            self.db, self.path, self.id = db, path, path[-1]

        def collection(self, name):
            return FakeFirestore.Col(self.db, self.path + (name,))

        def get(self, field_paths=None):
            return FakeFirestore.Snap(self.id, self.db.data.get(self.path))

        def set(self, d):
            self.db.data[self.path] = dict(d)

    class Col:
        def __init__(self, db, path):
            self.db, self.path = db, path

        def document(self, k):
            return FakeFirestore.Doc(self.db, self.path + (k,))

    class Snap:
        def __init__(self, id_, d):
            self.id, self._d, self.exists = id_, d, d is not None

        def to_dict(self):
            return dict(self._d) if self._d is not None else None

    class Batch:
        def __init__(self):
            self.ops = []

        def set(self, ref, d):
            self.ops.append((ref, d))

        def commit(self):
            for ref, d in self.ops:
                ref.set(d)

    def collection(self, name):
        return FakeFirestore.Col(self, (name,))

    def get_all(self, refs, field_paths=None):
        out = []
        for r in refs:
            d = self.data.get(r.path)
            out.append(FakeFirestore.Snap(r.id, {k: d.get(k) for k in field_paths if k in d} if d and field_paths else d))
        return out

    def batch(self):
        return FakeFirestore.Batch()


class FirestorePath(unittest.TestCase):
    def test_firestore_board_same_title_merge_and_descriptions(self):
        from jarvis.board import FirestoreBoard
        b = FirestoreBoard.__new__(FirestoreBoard)
        b.db, b.root = FakeFirestore(), "jarvis_boards"
        a1 = {**job("Meta", "Data Scientist Intern - Product Analytics"), "apply_url": "https://www.metacareers.com/jobs/1", "description": MS}
        a2 = {**job("Meta", "Data Scientist Intern - Product Analytics"), "apply_url": "https://www.metacareers.com/jobs/2"}
        b.save_jobs("owner", [a1, a2], "chat")
        b.save_jobs("owner", [a2, {**a1, "description": ""}], "chat")
        docs = {k[-1]: v for k, v in b.db.data.items() if k[-2] == "jobs"}
        self.assertEqual(len(docs), 2)
        by_url = {v["apply_url"]: v for v in docs.values()}
        self.assertEqual(by_url[a1["apply_url"]]["description"], MS)       # read earlier, kept
        self.assertEqual(b.descriptions("owner", [a1, a2]), {a1["apply_url"]: MS})


if __name__ == "__main__":
    unittest.main()
