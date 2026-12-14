"""Dashboards and the one-page resume: job board store, account isolation, page fill, same-employer grouping, summary
gate and the score report. Uses the synthetic demo profile only. No network."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis.board import MemoryBoard, job_key  # noqa: E402
from jarvis.resume.docx_render import _org_groups, count_lines, docx_text, render_docx, text_width  # noqa: E402

DEMO = json.loads((ROOT / "corpus/demo_profile.json").read_text(encoding="utf-8"))
JD = ("Software Engineer Intern, Summer 2027. Build backend services and REST APIs in Python with PostgreSQL. "
      "Write unit tests, work with Docker and Git, and collaborate with product teams. Experience with React is a plus. ") * 3


class Board(unittest.TestCase):
    def test_save_keeps_progress_and_isolates_accounts(self):
        b = MemoryBoard()
        job = {"company": "Acme", "title": "SWE Intern", "description": "x" * 50, "apply_url": "https://a"}
        self.assertEqual(b.save_jobs("owner", [job], "r1"), 1)
        k = job_key("Acme", "SWE Intern")
        b.update_job("owner", k, {"analysis": {"match_pct": 70}, "state": "dismissed"})
        self.assertEqual(b.save_jobs("owner", [job], "r2"), 0)            # re-found: not new, progress kept
        self.assertEqual(b.get_job("owner", k)["analysis"]["match_pct"], 70)
        self.assertEqual(b.get_job("owner", k)["state"], "dismissed")
        self.assertEqual(b.list_jobs("demo"), [])                          # other account sees nothing
        b.save_file("owner", k, "resume", "r.docx", b"PK")
        self.assertIsNone(b.get_file("demo", k, "resume"))
        self.assertNotIn("description", b.list_jobs("owner")[0])          # list view stays small

    def test_key_is_stable(self):
        self.assertEqual(job_key("Acme Inc", "SWE  Intern"), job_key("acme inc", "swe intern"))


class Layout(unittest.TestCase):
    def test_width_and_wrap(self):
        self.assertGreater(text_width("W" * 10, 9), text_width("i" * 10, 9))
        self.assertEqual(count_lines([("word " * 5, 9, False)], 500), 1)
        self.assertGreater(count_lines([("word " * 200, 9, False)], 500), 5)

    def test_same_employer_grouped(self):
        recs = {"a": {"organization": "U"}, "b": {"organization": "X"}, "c": {"organization": "U"}}
        groups = _org_groups([{"id": "a"}, {"id": "b"}, {"id": "c"}], recs)
        self.assertEqual([[e["id"] for e in g] for g in groups], [["a", "c"], ["b"]])


class Resume(unittest.TestCase):
    def test_fills_page_and_writes_score_report(self):
        from jarvis.resume.compose import compose_docx
        with tempfile.TemporaryDirectory() as td:
            r = compose_docx(JD, "Software Engineer Intern", "Acme", DEMO, Path(td), evidence={}, variants={})
            self.assertTrue(r["gate"]["ok"])
            self.assertLessEqual(r["est_height_pt"], r["budget_pt"])     # never more than one page
            self.assertTrue(Path(r["report_path"]).exists())
            self.assertIsNotNone(r["ats_match"])
            text = docx_text(Path(r["path"]))
            self.assertIn("Example State University", text)              # demo data, never the owner's
            self.assertNotIn("Southern California", text)

    def test_overflow_is_trimmed_by_priority(self):
        long = [{"text": f"Delivered verified item number {i} with a longer explanation of the work done", "p": 100 - i}
                for i in range(60)]
        exp = next(r["id"] for r in DEMO["experience"])
        with tempfile.TemporaryDirectory() as td:
            out = render_docx({"experience": [{"id": exp, "bullets": long, "min": 1}], "projects": [], "skills": []},
                              DEMO, Path(td) / "r.docx", "Engineer", "")
            self.assertLessEqual(out["est_height_pt"], out["budget_pt"])
            self.assertGreater(out["fill"], 0.9)
            self.assertTrue(out["dropped_bullets"])
            kept = docx_text(Path(td) / "r.docx")
            self.assertIn("number 0 ", kept)                             # highest priority kept
            self.assertNotIn("number 59 ", kept)                         # lowest priority dropped first


class Summary(unittest.TestCase):
    def test_title_helper(self):
        from jarvis.resume.compose import display_title
        self.assertEqual(display_title("Forward Deployed Software Engineer, Internship"), "Forward Deployed Software Engineer Intern")
        self.assertEqual(display_title("Data Scientist, Product"), "Data Scientist (Product)")

    def test_summary_never_unverified(self):
        from jarvis.resume.compose import compose, summary_ok
        c = compose(JD, "Software Engineer Intern", DEMO, evidence={}, variants={})
        if c["summary"]:
            from jarvis.resume.builder import merged_evidence
            self.assertTrue(summary_ok(c["summary"], c["family"], DEMO, merged_evidence(DEMO, {}), c["title"]))


if __name__ == "__main__":
    unittest.main()


class RoleSpecific(unittest.TestCase):
    def test_layout_differs_by_role(self):
        from jarvis.resume.compose import compose
        swe = compose(JD, "Software Engineer Intern", DEMO, evidence={}, variants={})
        fde = compose(JD.replace("Software Engineer Intern", "Forward Deployed Engineer Intern"), "Forward Deployed Engineer Intern",
                      DEMO, evidence={}, variants={})
        self.assertEqual(swe["doc"]["section_order"][0], "projects")       # software roles lead with what was built
        self.assertEqual(fde["doc"]["section_order"][0], "experience")     # FDE leads with customer delivery
        lead = [b["p"] for e in swe["doc"]["leadership"] for b in e["bullets"]]
        core = [b["p"] for g in ("experience", "projects") for e in swe["doc"][g] for b in e["bullets"]]
        self.assertTrue(not lead or max(lead) < min(core))                 # leadership only fills leftover space

    def test_tailor_rejects_fabrication(self):
        import asyncio
        from jarvis.resume.builder import merged_evidence
        from jarvis.resume.compose import compose
        from jarvis.resume.tailor import build_request, tailor
        from jarvis.analysis.keywords import extract_job_keywords
        c = compose(JD, "Software Engineer Intern", DEMO, evidence={}, variants={})
        kws = extract_job_keywords(JD, "Software Engineer Intern")
        _, items = build_request(c["doc"], "Software Engineer Intern", JD, kws, DEMO, 16)

        async def fake(_):
            return json.dumps({"bullets": [{"n": 1, "text": "Led a team of 12 engineers building Kubernetes microservices for 1 million users."}]})
        before = items[0][3]["text"]
        res = asyncio.run(tailor(c["doc"], "Software Engineer Intern", JD, kws, DEMO, merged_evidence(DEMO, {}), fake))
        self.assertEqual(res["changed"], 0)
        self.assertEqual(res["rejected"], 1)
        g, ei, bi, _ = items[0]
        self.assertEqual(c["doc"][g][ei]["bullets"][bi]["text"], before)  # verified original kept
