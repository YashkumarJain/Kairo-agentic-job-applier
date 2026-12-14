"""Offline tests for the v2 discovery foundation (no network, standard library only).

Run from the jarvis-v2 folder:  python -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.discovery.ats import canonical_apply_url, parse_ats_url  # noqa: E402
from jarvis.discovery.connectors import (SourceError, parse_ashby, parse_greenhouse, parse_lever,  # noqa: E402
                                         parse_smartrecruiters_detail, parse_smartrecruiters_list,
                                         parse_workday_list, workday_posted_date)
from jarvis.discovery.models import JobPosting  # noqa: E402
from jarvis.discovery.normalize import dedupe, employment_type, work_arrangement  # noqa: E402
from jarvis.discovery.search import (SearchCriteria, add_boards_from_urls, evaluate, location_status,  # noqa: E402
                                     role_match, run_search)

LONG = "<p>" + "Build backend services in Python and Go. " * 10 + "</p>"

GREENHOUSE = {"jobs": [
    {"id": 7001, "title": "Software Engineering Intern (Summer 2027)", "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/7001",
     "location": {"name": "San Francisco, CA"}, "updated_at": "2026-10-15T10:00:00-04:00", "first_published": "2026-10-01T09:00:00-04:00",
     "requisition_id": "REQ-1", "content": "&lt;p&gt;Build backend services in Python.&lt;/p&gt;" * 12, "departments": [{"name": "Engineering"}],
     "offices": [{"name": "San Francisco, CA"}], "company_name": "Acme"},
    {"id": 7002, "title": "Senior Account Executive", "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/7002",
     "location": {"name": "London, UK"}, "updated_at": "2026-10-15T10:00:00Z", "content": "", "company_name": "Acme"},
    {"title": "missing id"}]}

LEVER = [{"id": "11111111-2222-3333-4444-555555555555", "text": "Machine Learning Engineer Intern", "hostedUrl":
          "https://jobs.lever.co/beta/11111111-2222-3333-4444-555555555555", "categories": {"location": "Remote - US",
          "commitment": "Intern", "team": "AI", "allLocations": ["Remote - US"]}, "workplaceType": "remote",
          "createdAt": 1791000000000, "descriptionPlain": "Train models. " * 30,
          "lists": [{"text": "Requirements", "content": "<li>PyTorch</li><li>Python</li>"}],
          "salaryRange": {"min": 45, "max": 55, "currency": "USD", "interval": "per-hour-wage"}}]

ASHBY = {"jobs": [{"id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "title": "AI Engineer, Internship", "employmentType": "Intern",
                   "location": "New York, NY", "secondaryLocations": [{"location": "Remote (US)"}], "workplaceType": "Hybrid",
                   "publishedAt": "2026-10-10T00:00:00.000+00:00", "jobUrl": "https://jobs.ashbyhq.com/gamma/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                   "applyUrl": "https://jobs.ashbyhq.com/gamma/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/application",
                   "descriptionPlain": "LLM agents. " * 40, "isListed": True},
                  {"id": "x", "title": "Hidden", "isListed": False}]}

SR_LIST = {"totalFound": 1, "content": [{"id": "744000012345678", "name": "Technology Consulting Intern", "refNumber": "R-99",
            "releasedDate": "2026-10-12T08:00:00.000Z", "location": {"city": "Los Angeles", "region": "CA", "country": "us", "remote": False},
            "typeOfEmployment": {"label": "Internship"}, "company": {"name": "Delta Corp"}}]}

WORKDAY = {"total": 2, "jobPostings": [
    {"title": "Software Engineer Intern", "externalPath": "/job/US-CA-Santa-Clara/Software-Engineer-Intern_JR100", "locationsText": "US, CA, Santa Clara",
     "postedOn": "Posted 3 Days Ago", "bulletFields": ["JR100"]},
    {"title": "Data Scientist", "externalPath": "/job/US-TX/Data-Scientist_JR101", "locationsText": "US, TX, Austin",
     "postedOn": "Posted 30+ Days Ago", "bulletFields": ["JR101"]}]}


class AtsUrlTests(unittest.TestCase):
    def test_greenhouse_variants(self):
        self.assertEqual(parse_ats_url("https://boards.greenhouse.io/figma/jobs/6143238004?gh_jid=6143238004").job_id, "6143238004")
        ref = parse_ats_url("https://job-boards.greenhouse.io/cloudflare/jobs/7695702")
        self.assertEqual((ref.kind, ref.token, ref.job_id), ("greenhouse", "cloudflare", "7695702"))
        emb = parse_ats_url("https://boards.greenhouse.io/embed/job_app?for=stripe&token=123456")
        self.assertEqual((emb.token, emb.job_id), ("stripe", "123456"))
        company_site = parse_ats_url("https://careers.datadoghq.com/detail/8257324/?gh_jid=8257324")
        self.assertEqual((company_site.token, company_site.job_id), (None, "8257324"))

    def test_lever_ashby_sr_workday(self):
        lv = parse_ats_url("https://jobs.lever.co/palantir/11111111-2222-3333-4444-555555555555/apply")
        self.assertEqual((lv.kind, lv.token, lv.job_id), ("lever", "palantir", "11111111-2222-3333-4444-555555555555"))
        self.assertEqual(parse_ats_url("https://jobs.ashbyhq.com/openai").kind, "ashby")
        sr = parse_ats_url("https://jobs.smartrecruiters.com/Visa/744000012345678-software-engineer")
        self.assertEqual((sr.token, sr.job_id), ("Visa", "744000012345678"))
        wd = parse_ats_url("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/US-CA-Santa-Clara/Intern_JR1999")
        self.assertEqual((wd.kind, wd.workday_site, wd.job_id), ("workday", "NVIDIAExternalCareerSite", "JR1999"))

    def test_non_ats_and_garbage(self):
        for url in ("https://www.linkedin.com/jobs/view/123", "https://blog.example.com/top-10-internships", "not a url", ""):
            self.assertIsNone(parse_ats_url(url))

    def test_canonical_apply_url(self):
        ref = parse_ats_url("https://boards.greenhouse.io/figma/jobs/61?gh_jid=61")
        self.assertEqual(canonical_apply_url(ref), "https://job-boards.greenhouse.io/figma/jobs/61")


class ParserTests(unittest.TestCase):
    def test_greenhouse(self):
        jobs = parse_greenhouse(GREENHOUSE, "acme")
        self.assertEqual(len(jobs), 2)  # malformed entry skipped
        j = jobs[0]
        self.assertEqual((j.company, j.employment_type, j.posted_at, j.updated_at), ("Acme", "internship", "2026-10-01", "2026-10-15"))
        self.assertIn("Build backend services", j.description_text)
        self.assertNotIn("<p>", j.description_text)
        self.assertIsNone(jobs[1].posted_at)  # updated_at is never used as a posting date

    def test_lever(self):
        j = parse_lever(LEVER, "beta", "Beta")[0]
        self.assertEqual((j.work_arrangement, j.employment_type), ("remote", "internship"))
        self.assertIn("PyTorch", j.description_text)
        self.assertIn("45-55", j.salary)
        self.assertRegex(j.posted_at, r"^\d{4}-\d{2}-\d{2}$")

    def test_ashby(self):
        jobs = parse_ashby(ASHBY, "gamma", "Gamma")
        self.assertEqual(len(jobs), 1)  # unlisted job dropped
        self.assertEqual((jobs[0].work_arrangement, jobs[0].employment_type, jobs[0].posted_at), ("hybrid", "internship", "2026-10-10"))
        self.assertEqual(jobs[0].locations, ["New York, NY", "Remote (US)"])

    def test_smartrecruiters(self):
        j = parse_smartrecruiters_list(SR_LIST, "DeltaCorp")[0]
        self.assertEqual((j.company, j.requisition_id, j.employment_type, j.posted_at), ("Delta Corp", "R-99", "internship", "2026-10-12"))
        detail = {"jobAd": {"sections": {"jobDescription": {"title": "Job Description", "text": "<p>Analyse systems</p>"}}}}
        self.assertIn("Analyse systems", parse_smartrecruiters_detail(detail))

    def test_workday(self):
        jobs = parse_workday_list(WORKDAY, "acme.wd5.myworkdayjobs.com", "acme", "External", "Acme")
        self.assertEqual(jobs[0].requisition_id, "JR100")
        self.assertIsNone(jobs[1].posted_at)  # "30+ days" is only a lower bound
        self.assertEqual(workday_posted_date("Posted 3 Days Ago", date(2026, 10, 18)), "2026-10-15")
        self.assertEqual(workday_posted_date("Posted Today", date(2026, 10, 18)), "2026-10-18")

    def test_parsers_tolerate_garbage(self):
        for parser, args in ((parse_greenhouse, ("t",)), (parse_ashby, ("t",)), (parse_smartrecruiters_list, ("t",))):
            self.assertEqual(parser(None, *args), [])
            self.assertEqual(parser({"jobs": "x", "content": "x"}, *args), [])
        self.assertEqual(parse_lever({"not": "a list"}, "t"), [])


class NormalizeTests(unittest.TestCase):
    def test_employment_type(self):
        self.assertEqual(employment_type("Software Engineer Co-op"), "co-op")
        self.assertEqual(employment_type("Summer Analyst 2027"), "internship")
        self.assertEqual(employment_type("Software Engineer", "Full-time"), "full-time")
        self.assertIsNone(employment_type("Software Engineer"))  # unknown stays unknown

    def test_work_arrangement_explicit_only(self):
        self.assertEqual(work_arrangement("Remote - US"), "remote")
        self.assertEqual(work_arrangement("New York (Hybrid)"), "hybrid")
        self.assertIsNone(work_arrangement("New York, NY"))

    def test_dedupe_prefers_official_copy(self):
        official = JobPosting(source="greenhouse", company="Acme", title="Software Engineering Intern", source_url="https://job-boards.greenhouse.io/acme/jobs/1",
                              apply_url="https://job-boards.greenhouse.io/acme/jobs/1", location="San Francisco, CA", description_text="x" * 300)
        copy = JobPosting(source="web", company="ACME", title="Software Engineer Intern - Summer 2027", source_url="https://aggregator.example/acme-1",
                          location="San Francisco, CA")
        same_url = JobPosting(source="simplify", company="Acme", title="SWE Intern", source_url="https://job-boards.greenhouse.io/acme/jobs/1?utm=x")
        other = JobPosting(source="greenhouse", company="Acme", title="Data Engineer Intern", source_url="https://job-boards.greenhouse.io/acme/jobs/2", location="San Francisco, CA")
        unique, dupes = dedupe([copy, official, same_url, other])
        self.assertEqual(dupes, 2)
        self.assertEqual(len(unique), 2)
        self.assertEqual(unique[0].source, "greenhouse")


class SearchTests(unittest.TestCase):
    def test_role_match_synonyms(self):
        self.assertTrue(role_match("Backend Engineer Intern", ["software engineer"]))
        self.assertTrue(role_match("Applied AI Intern", ["machine learning"]))
        self.assertFalse(role_match("Senior Account Executive", ["software engineer"]))
        self.assertFalse(role_match("Data Engineer Intern", ["data science"]))

    def test_location(self):
        j = JobPosting(source="greenhouse", company="A", title="t", source_url="u", location="San Francisco, CA", locations=["San Francisco, CA"])
        self.assertEqual(location_status(j, ["United States"]), "matched")
        self.assertEqual(location_status(j, ["California"]), "matched")
        self.assertEqual(location_status(j, ["New York"]), "not_matched")
        london = JobPosting(source="greenhouse", company="A", title="t", source_url="u", location="London, UK")
        self.assertEqual(location_status(london, ["United States"]), "not_matched")
        uk = JobPosting(source="greenhouse", company="A", title="t", source_url="u", location="Cambridge, UK", locations=["Cambridge, UK"])
        self.assertEqual(location_status(uk, ["United States"]), "not_matched")
        ma = JobPosting(source="greenhouse", company="A", title="t", source_url="u", location="Cambridge, MA", locations=["Cambridge, MA"])
        self.assertEqual(location_status(ma, ["United States"]), "matched")
        self.assertEqual(location_status(JobPosting(source="web", company="A", title="t", source_url="u"), ["United States"]), "unknown")

    def test_unknown_date_is_not_a_match(self):
        j = JobPosting(source="greenhouse", company="A", title="Software Engineer Intern", source_url="u", location="Austin, TX", employment_type="internship")
        verdict = evaluate(j, SearchCriteria(roles=["software engineer"], posted_within_days=14))
        self.assertEqual(verdict["posted"], "unknown")

    def test_run_search_end_to_end_with_failures(self):
        boards = [{"company": "Acme", "ats": "greenhouse", "token": "acme"},
                  {"company": "Beta", "ats": "lever", "token": "beta"},
                  {"company": "Broken", "ats": "ashby", "token": "broken"}]

        def fake_fetch(board, _text):
            if board["token"] == "broken":
                raise SourceError("board_not_found")
            return parse_greenhouse(GREENHOUSE, "acme") if board["ats"] == "greenhouse" else parse_lever(LEVER, "beta", "Beta")

        result = run_search(SearchCriteria(roles=["software engineer", "machine learning"]), boards, fetch=fake_fetch)
        self.assertEqual(result.boards_checked, 3)
        self.assertEqual([f["reason"] for f in result.boards_failed], ["board_not_found"])
        self.assertEqual(result.fetched, 3)
        titles = {j.title for j in result.jobs} | {j.title for j in result.unknown}
        self.assertIn("Software Engineering Intern (Summer 2027)", titles)
        self.assertNotIn("Senior Account Executive", titles)
        self.assertIn("Below the target", result.summary(60))

    def test_registry_learns_new_boards(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            path.write_text(json.dumps({"boards": [{"company": "Figma", "ats": "greenhouse", "token": "figma"}]}))
            added = add_boards_from_urls(["https://boards.greenhouse.io/figma/jobs/1", "https://jobs.lever.co/newco/11111111-2222-3333-4444-555555555555",
                                          "https://www.linkedin.com/jobs/view/1"], path)
            self.assertEqual(added, 1)
            self.assertEqual(json.loads(path.read_text())["boards"][-1]["token"], "newco")


class LiveFindingsRegressionTests(unittest.TestCase):
    """Bugs found in the first live run (2026-10-18), fixed and pinned here."""

    def test_query_id_urls_are_not_merged(self):
        from jarvis.discovery.normalize import canonical_url
        a = JobPosting(source="greenhouse", company="Databricks", title="Engineer A", source_url="https://databricks.com/careers/job?gh_jid=1", location="SF")
        b = JobPosting(source="greenhouse", company="Databricks", title="Engineer B", source_url="https://databricks.com/careers/job?gh_jid=2", location="SF")
        self.assertEqual(len(dedupe([a, b])[0]), 2)
        self.assertEqual(canonical_url("https://x.io/j?gh_jid=5&utm_source=li"), "https://x.io/j?gh_jid=5")

    def test_ats_identity_merges_host_and_path_variants(self):
        lead = JobPosting(source="simplify", company="Skydio", title="Software Engineer Intern",
                          source_url="https://jobs.ashbyhq.com/skydio/79fdda46-4ff5-42c7-b208-55f2084cdb8c/application?embed=true", sponsorship_note="Offers Sponsorship")
        board = JobPosting(source="ashby", company="Skydio", title="Software Engineer Intern", description_text="d" * 300,
                           source_url="https://jobs.ashbyhq.com/skydio/79fdda46-4ff5-42c7-b208-55f2084cdb8c")
        unique, dupes = dedupe([lead, board])
        self.assertEqual((len(unique), dupes, unique[0].source, unique[0].sponsorship_note), (1, 1, "ashby", "Offers Sponsorship"))

    def test_internship_search_rejects_titles_without_intern(self):
        senior = JobPosting(source="greenhouse", company="Discord", title="Senior Software Engineer", source_url="u", location="San Francisco, CA")
        self.assertEqual(evaluate(senior, SearchCriteria(roles=["software engineer"]))["employment_type"], "not_matched")

    def test_curated_list_parsing(self):
        from jarvis.discovery.curated import parse_list
        raw = [{"company_name": "HeyGen", "title": "Software Engineer Intern", "active": True, "is_visible": True, "date_posted": 1792372994,
                "url": "https://job-boards.greenhouse.io/heygen/jobs/4540716007", "locations": ["SF", "Toronto, ON, Canada"], "sponsorship": "Other"},
               {"company_name": "Old", "title": "Intern", "active": False, "url": "https://x"},
               {"company_name": "Gov", "title": "SWE Intern", "active": True, "url": "https://g.example/1", "sponsorship": "U.S. Citizenship is Required"}]
        jobs = parse_list(raw, "internships")
        self.assertEqual(len(jobs), 2)
        self.assertIsNone(jobs[0].sponsorship_note)          # "Other" means not stated
        self.assertEqual(jobs[1].sponsorship_note, "U.S. Citizenship is Required")
        self.assertEqual(jobs[0].verification, "listed_by_aggregator")


class PlaceholderRequisitionTest(unittest.TestCase):
    def test_placeholder_req_ids_do_not_merge_jobs(self):
        from jarvis.discovery.models import JobPosting
        from jarvis.discovery.normalize import dedupe
        jobs = [JobPosting("greenhouse", "Stripe", f"Role {i}", f"https://stripe.com/jobs/search?gh_jid=81725{i:02d}",
                           apply_url=f"https://job-boards.greenhouse.io/stripe/jobs/81725{i:02d}", requisition_id="See Opening ID",
                           location=f"City {i}") for i in range(5)]
        unique, dupes = dedupe(jobs)
        self.assertEqual((len(unique), dupes), (5, 0))


class SameTitleAndClosedLeadTests(unittest.TestCase):
    """Jane Street: intern and full-time roles share a title and city; a curated lead missing from the board is closed."""
    def test_two_board_ids_with_one_title_stay_two_jobs_and_curated_type_is_kept(self):
        from jarvis.discovery.normalize import dedupe
        from jarvis.discovery.models import JobPosting
        ft = JobPosting(source="greenhouse", company="Jane Street", title="Quantitative Researcher", location="New York, NY",
                        source_url="https://job-boards.greenhouse.io/janestreet/jobs/100", posted_at="2026-06-02")
        intern = JobPosting(source="greenhouse", company="Jane Street", title="Quantitative Researcher", location="New York, NY",
                            source_url="https://job-boards.greenhouse.io/janestreet/jobs/200", posted_at="2026-07-06")
        lead = JobPosting(source="simplify", company="Jane Street", title="Quantitative Researcher Intern", location="NYC",
                          source_url="https://job-boards.greenhouse.io/janestreet/jobs/200", employment_type="internship")
        jobs, _ = dedupe([ft, intern, lead])
        self.assertEqual(len(jobs), 2)
        got = {j.source_url.rsplit("/", 1)[-1]: j.employment_type for j in jobs}
        self.assertEqual(got, {"100": None, "200": "internship"})

    def test_lead_missing_from_a_fully_read_board_is_closed(self):
        from jarvis.discovery.models import JobPosting
        from jarvis.discovery.search import SearchCriteria, run_search
        live = JobPosting(source="greenhouse", company="Acme", title="Software Engineer Intern", location="Austin, TX",
                          source_url="https://job-boards.greenhouse.io/acme/jobs/1", employment_type="internship")
        gone = JobPosting(source="simplify", company="Acme", title="Data Intern", location="Austin, TX", employment_type="internship",
                          source_url="https://job-boards.greenhouse.io/acme/jobs/9")
        board = {"company": "Acme", "ats": "greenhouse", "token": "acme"}
        r = run_search(SearchCriteria(roles=[], companies=["Acme"]), boards=[board], fetch=lambda b, s: [live], curated=[gone])
        self.assertEqual([j.title for j in r.jobs], ["Software Engineer Intern"])
        self.assertEqual(r.rejected.get("closed_on_employer_board"), 1)




class GenericRoleWords(unittest.TestCase):
    def test_internship_is_not_a_role(self):
        from jarvis.discovery.search import role_match
        self.assertTrue(role_match("Research Scientist Intern - Robotics", ["internship"]))
        self.assertTrue(role_match("Software Engineer Intern", ["latest internships"]))
        self.assertTrue(role_match("Software Engineer Intern", ["software engineer intern"]))
        self.assertFalse(role_match("Research Scientist Intern", ["software engineer intern"]))


class PageReaderAnyCompany(unittest.TestCase):
    """The page reader is not company-specific: any posting without a description is read from its own page."""
    def test_any_employer_page_qualifies(self):
        from jarvis.discovery.page_reader import needs_browser
        for u in ("https://www.metacareers.com/jobs/1", "https://www.google.com/about/careers/applications/jobs/results/7",
                  "https://apply.careers.microsoft.com/careers/job/1", "https://jobs.apple.com/en-us/details/2",
                  "https://amazon.jobs/en/jobs/1/x", "https://nvidia.wd5.myworkdayjobs.com/x/job/y", "https://careers.acme.dev/j/9"):
            self.assertTrue(needs_browser(u), u)
        self.assertFalse(needs_browser("https://www.linkedin.com/jobs/view/1"))
        self.assertFalse(needs_browser(None))

    def test_jobs_with_a_description_are_not_reread(self):
        import asyncio
        from jarvis.discovery.page_reader import read_descriptions
        jobs = [{"apply_url": "https://careers.acme.dev/j/9", "description": "Already read from the ATS API."}]
        self.assertEqual(asyncio.run(read_descriptions(jobs))["read"], 0)


if __name__ == "__main__":
    unittest.main()
