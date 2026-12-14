"""Offline: the truth check flags employers, titles and achievements that are not in the master data (GPT finding 19)."""
import json
import unittest
from pathlib import Path

from jarvis.resume.quality_score import identity_findings, profile_corpus, quality_score

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / "corpus" / "demo_profile.json").read_text(encoding="utf-8"))
CORPUS = profile_corpus(PROFILE)
REAL = """Alex Rivera | alex@example.com
EDUCATION
Master of Science in Computer Science, Example State University
EXPERIENCE
Software Engineer, Acme Analytics, Jul 2022 - Jul 2025
- Built Python and FastAPI services backed by PostgreSQL that served 12 internal dashboards for three business teams.
LEADERSHIP
Campus Hackathon - Organizing Volunteer\tAustin, TX | Feb 2021 - Mar 2021
SKILLS
Python, SQL"""


def kinds(text):
    return [f["kind"] for f in identity_findings(text, CORPUS, PROFILE)]


class TruthIdentity(unittest.TestCase):
    def test_real_master_data_is_clean(self):
        self.assertEqual(kinds(REAL), [])

    def test_fabricated_employer_and_title(self):
        k = kinds(REAL.replace("Software Engineer, Acme Analytics", "Senior Staff Engineer, Google (led 400 engineers)"))
        self.assertIn("unsupported_employer", k)

    def test_inflated_title_at_real_employer(self):
        self.assertIn("unsupported_title", kinds(REAL.replace("Software Engineer, Acme", "Principal Engineer, Acme")))

    def test_invented_award(self):
        self.assertIn("unsupported_achievement", kinds(REAL + "\n- Invented the Linux kernel and won the Turing Award in 2025."))

    def test_employers_named_in_bullet(self):
        self.assertIn("unsupported_employer", kinds(REAL.replace("for three business teams", "at OpenAI, Meta and Apple")))

    def test_caps_score(self):
        fake = REAL.replace("Software Engineer, Acme Analytics", "Director of Engineering, Google")
        q = quality_score(fake, "Software engineer intern. Python, SQL.", "Software Engineer Intern", PROFILE)
        self.assertLessEqual(q["score"], 60)
        self.assertIn("unsupported_identity_claim", [c[0] for c in q["caps"]])

    def test_without_profile_nothing_changes(self):
        self.assertEqual(identity_findings(REAL, CORPUS, None), [])


if __name__ == "__main__":
    unittest.main()
