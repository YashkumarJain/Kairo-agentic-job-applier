"""Offline: a resume may show only the profile's contact.resume_email; any other address is flagged by the checker
(user rule 2026-11-04: the owner's resumes use owner@example.com only; Outlook was dropped)."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis.resume.contact import foreign_emails, resume_email  # noqa: E402
from jarvis.resume.quality_score import profile_corpus, truth_findings  # noqa: E402

DEMO = json.loads((ROOT / "corpus" / "demo_profile.json").read_text(encoding="utf-8"))
OWNER = ROOT / "private" / "profile.json"


class ResumeEmail(unittest.TestCase):
    def test_only_resume_email_allowed(self):
        mine = resume_email(DEMO)
        self.assertEqual(foreign_emails(f"Alex Rivera | {mine.upper()}", DEMO), [])
        self.assertEqual(foreign_emails(f"{mine} | old@school.edu", DEMO), ["old@school.edu"])

    def test_checker_flags_other_email(self):
        text = "Alex Rivera | old@school.edu\nEXPERIENCE\n- Built Python and FastAPI services."
        kinds = [f["kind"] for f in truth_findings(text, profile_corpus(DEMO), [], DEMO)]
        self.assertIn("forbidden_claim", kinds)

    @unittest.skipUnless(OWNER.exists(), "private profile not present (expected outside the user's machine)")
    def test_owner_profile_uses_gmail_only(self):
        p = json.loads(OWNER.read_text(encoding="utf-8"))
        self.assertEqual(resume_email(p), "owner@example.com")          # Kairo, 2026-11-04: Outlook dropped
        self.assertNotIn("outlook.com", json.dumps(p.get("contact", {})))
        self.assertNotIn("usc.edu", json.dumps(p.get("contact", {})))


if __name__ == "__main__":
    unittest.main()
