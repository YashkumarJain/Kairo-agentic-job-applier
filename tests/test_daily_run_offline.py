"""Daily run (Agent 1 v3) and .docx resumes: feed parsers on fixtures, pre-filters, and ATS-safe layout. No network."""
import json
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis.discovery.daily import DailyCriteria, prefilter  # noqa: E402
from jarvis.discovery.feeds import parse_jobright_minisite, parse_listings_json, parse_markdown_tables  # noqa: E402
from jarvis.discovery.models import JobPosting  # noqa: E402

TODAY = date(2026, 10, 23)



def _client_name(profile: dict) -> str:
    """The hospital client's name comes from the private profile's forbidden claims, so it is never written in the repo."""
    for f in profile.get("forbidden_claims", []):
        m = re.fullmatch(r"\\b([A-Z][a-z]+ [A-Z][a-z]+)\\b", f["pattern"])
        if m:
            return m.group(1)
    return "__no_client__"


class Feeds(unittest.TestCase):
    def test_simplify_json(self):
        raw = [{"active": True, "is_visible": True, "url": "https://jobs.lever.co/x/123e4567-e89b-12d3-a456-426614174000",
                "title": "Software Engineer Intern", "company_name": "X", "locations": ["Austin, TX"], "terms": ["Summer 2027"],
                "date_posted": 1792627200, "sponsorship": "Does Not Offer Sponsorship", "category": "Software"},
               {"active": False, "url": "https://a.b/c", "title": "t", "company_name": "c"}]
        jobs = parse_listings_json(raw, "simplify")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].sponsorship_note, "Does Not Offer Sponsorship")
        self.assertIn("Summer 2027", jobs[0].department)

    def test_markdown_table(self):
        md = ("| Company | Position | Location | Salary | Posting | Age |\n|---|---|---|---|---|---|\n"
              '| <a href="https://x.com"><strong>Acme</strong></a> | AI Engineer Intern | Boston, MA | $50/hr | '
              '<a href="https://jobs.ashbyhq.com/acme/123e4567-e89b-12d3-a456-426614174000"><img src="https://i.imgur.com/a.png"/></a> | 3d |\n')
        jobs = parse_markdown_tables(md, "speedyapply_ai")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].company, "Acme")
        self.assertTrue(jobs[0].apply_url.startswith("https://jobs.ashbyhq.com"))
        self.assertIsNotNone(jobs[0].posted_at)

    def test_jobright_page(self):
        data = {"props": {"pageProps": {"initialJobs": [{"id": "abc", "title": "Software Engineering Intern (Summer 2027)",
                "company": "Rivian", "location": "Palo Alto, CA; Irvine, CA", "postedDate": 1792708921000,
                "applyUrl": "https://jobright.ai/jobs/info/abc?utm_source=1", "h1bSponsored": "Not Sure", "qualifications": "1. BS or MS"}]}}}
        page = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
        jobs = parse_jobright_minisite(page, "swe")
        self.assertEqual(jobs[0].locations, ["Palo Alto, CA", "Irvine, CA"])
        self.assertEqual(jobs[0].source_url, "https://jobright.ai/jobs/info/abc")


def job(title, loc="Austin, TX", note=None, posted="2026-10-20", dept="Software; Summer 2027"):
    return JobPosting(source="simplify", company="X", title=title, source_url="https://a.b/1", location=loc, locations=[loc],
                      employment_type="internship", posted_at=posted, sponsorship_note=note, department=dept)


class Prefilter(unittest.TestCase):
    def test_rules(self):
        c = DailyCriteria()
        cases = {"Software Engineer Intern": None, "Forward Deployed Engineer Intern": None, "Mechanical Engineering Intern": "role_not_targeted",
                 "Software Engineer Intern - PhD": "degree_title", "Software Engineer Intern - Fall 2027": "off_term",
                 "Undergraduate Software Engineer Intern": "degree_title", "Software Engineer Intern (Summer 2026)": "past_term"}
        for t, want in cases.items():
            self.assertEqual(prefilter(job(t), c, TODAY), want, t)
        self.assertEqual(prefilter(job("Software Engineer Intern", loc="London, UK"), c, TODAY), "not_us")
        self.assertEqual(prefilter(job("Software Engineer Intern", note="U.S. Citizenship is Required"), c, TODAY), "list_flag_citizenship")
        self.assertEqual(prefilter(job("Software Engineer Intern", posted="2026-08-01"), c, TODAY), "too_old")


@unittest.skipUnless((ROOT / "private/profile.json").exists(), "private profile not present")
class DocxResume(unittest.TestCase):
    def test_one_page_ats_safe_and_gated(self):
        from jarvis.resume.compose import compose_docx
        from jarvis.resume.docx_render import ats_safety, docx_text
        p = json.loads((ROOT / "private/profile.json").read_text(encoding="utf-8"))
        jd = ("We are hiring an AI Engineer Intern for Summer 2027. Build LLM agents with Python, RAG, LangGraph and FastAPI. "
              "Deploy on Google Cloud. Evaluate models. Currently pursuing a Master's degree in Computer Science. " * 3)
        with tempfile.TemporaryDirectory() as td:
            r = compose_docx(jd, "AI Engineer Intern", "Acme", p, Path(td))
            self.assertTrue(r["gate"]["ok"], r["gate"])
            safety = ats_safety(Path(r["path"]))
            self.assertEqual((safety["drawings"], safety["tables"], safety["text_boxes"]), (0, 0, 0))
            if safety["pages"] is not None:
                self.assertEqual(safety["pages"], 1)
            text = docx_text(Path(r["path"]))
            self.assertIn("AI ENGINEER INTERN", text)
            self.assertIn("PROFESSIONAL EXPERIENCE", text)
            self.assertIn("Master of Science in Computer Science", text)
            self.assertNotIn(_client_name(p), text)


if __name__ == "__main__":
    unittest.main()
