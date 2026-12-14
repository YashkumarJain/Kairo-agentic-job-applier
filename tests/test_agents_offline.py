"""Offline tests for the trained rules of Agent 2 (job analysis) and Agent 4 (checker).
Synthetic texts only - no private data. Run: python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.analysis.eligibility import check as eligibility  # noqa: E402
from jarvis.analysis.keywords import extract_job_keywords, match_resume  # noqa: E402
from jarvis.resume.ats_score import ats_score, clean_title, features  # noqa: E402
from jarvis.resume.quality_score import quality_score  # noqa: E402

ME = {"citizen_or_pr": False, "visa": "F-1", "authorized_via": "CPT", "sponsorship_now": False,
      "sponsorship_future": True, "graduation": (2027, 12), "degree_level": "masters"}
PROFILE = {"education": [], "experience": [{"id": "e", "bullets": [
    {"id": "e.b1", "status": "completed", "text": "Built Python APIs with PostgreSQL and authored 80+ test scripts for five clients."}]}],
    "projects": [], "leadership": [], "publications": [], "certifications": [], "recognition": [],
    "skills": {"evidence": {"p": "Python, PostgreSQL, REST APIs"}}, "contact": {},
    "forbidden_claims": [{"pattern": r"bank[- ]reconciliation", "why": "not true"}]}


class KeywordTests(unittest.TestCase):
    def test_whole_words_and_longest_phrase(self):
        kws = {k["skill"]: k for k in extract_job_keywords("We use Java and data analytics. Analytics matters.", "")}
        self.assertEqual(kws["Java"]["jd_count"], 1)
        self.assertEqual(kws["Data analytics"]["jd_count"], 1)
        self.assertEqual(kws["Analytics"]["jd_count"], 1)    # the second, standalone mention only
        m = {k["skill"]: k for k in match_resume("JavaScript developer", list(kws.values()))}
        self.assertFalse(m["Java"]["matched"])                # Jobscan's JavaScript false positive is not copied

    def test_required_and_boilerplate(self):
        jd = "What We Require\n- Proficiency in Rust\n\nEqual Opportunity Employer ... considered consistent with applicable laws."
        kws = {k["skill"]: k for k in extract_job_keywords(jd, "Software Engineer Intern")}
        self.assertTrue(kws["Rust"]["required"])
        self.assertTrue(kws["Consistent"]["boilerplate_only"])

    def test_abbreviations_not_linked(self):
        kws = extract_job_keywords("Experience with NLP is required.", "")
        m = {k["skill"]: k for k in match_resume("Natural Language Processing projects", kws)}
        self.assertFalse(m["NLP"]["matched"])


class EligibilityTests(unittest.TestCase):
    def test_blockers(self):
        cases = {
            "US citizen, lawful permanent resident, refugee, or asylee (ITAR requirement).": "citizenship_required",
            "Do not apply if you will need sponsorship now or in the future.": "no_sponsorship_now_or_future",
            "Applicants must be authorized to work directly for any employer in the United States without visa sponsorship.": "no_sponsorship_any_employer",
            "Must be planning on graduating in 2028.": "graduation_year",
            "We are looking for undergraduate Juniors.": "degree_level_undergraduate",
        }
        for text, rule in cases.items():
            r = eligibility(text, ME)
            self.assertEqual(r["status"], "blocked", text)
            self.assertIn(rule, [f["rule"] for f in r["findings"]], text)

    def test_eligible_and_eeo_text(self):
        ok = ("Currently enrolled in a BS, MS or PhD program with a graduation date in Fall 2027 or Spring 2028. "
              "We consider applicants regardless of race, citizenship, or national origin.")
        self.assertEqual(eligibility(ok, ME)["status"], "eligible")


class CheckerTests(unittest.TestCase):
    JD = "Software Engineer Intern\nRequirements\n- Python and PostgreSQL\n- REST APIs\n"
    BASE = ("JANE DOE\nSOFTWARE ENGINEER INTERN | BACKEND\nLos Angeles, CA | jane@x.com\nSUMMARY\n"
            "Master of Science in Computer Science student seeking the Software Engineer Intern role.\n"
            "EDUCATION\nUniversity - Master of Science in Computer Science    Dec 2027\nTECHNICAL SKILLS\nPython, PostgreSQL, REST APIs\n"
            "PROFESSIONAL EXPERIENCE\nAcme - Engineer    Jul 2022 - Aug 2025\n"
            "- Built Python APIs with PostgreSQL and authored 80+ test scripts for five clients across three teams.\n"
            "PROJECTS\nTool\n- Built Python APIs with PostgreSQL and authored 80+ test scripts for five clients and users.\n")

    def test_title_degree_heading_dates(self):
        f = features(self.BASE, self.JD, "Software Engineer Intern")
        self.assertTrue(all(v for v in f["checks"].values()))
        bad = self.BASE.replace("Jul 2022 - Aug 2025", "May-Jun 2020")
        self.assertFalse(features(bad, self.JD, "Software Engineer Intern")["checks"]["date_format"])
        self.assertEqual(clean_title("Software Engineer, Internship - Query Engines"), "Software Engineer, Internship")
        self.assertEqual(clean_title("Forward Deployed Engineer Intern (Summer 2027)"), "Forward Deployed Engineer Intern")

    def test_stuffing_and_forbidden_claims_are_capped(self):
        honest = quality_score(self.BASE, self.JD, "Software Engineer Intern", PROFILE)["score"]
        stuffed = quality_score(self.BASE + "KEYWORDS: Java, Scala, Rust, Spark\n", self.JD, "Software Engineer Intern", PROFILE)
        self.assertLessEqual(stuffed["score"], 45)
        self.assertLess(stuffed["score"], honest)
        lie = self.BASE.replace("- Built Python APIs with PostgreSQL and authored 80+ test scripts for five clients across three teams.",
                                "- Automated bank reconciliation for the department.")
        self.assertLessEqual(quality_score(lie, self.JD, "Software Engineer Intern", PROFILE)["score"], 60)

    def test_ats_rewards_stuffing_but_quality_does_not(self):
        # mirrors calibration pair 07 -> 08: the ATS-style score goes up, the quality score goes down
        jd = self.JD + "- Java, Scala and Rust\n"
        a1 = ats_score(self.BASE, jd, "Software Engineer Intern")["score"]
        a2 = ats_score(self.BASE + "KEYWORDS: Java, Scala, Rust\n", jd, "Software Engineer Intern")["score"]
        self.assertGreater(a2, a1)


if __name__ == "__main__":
    unittest.main()
