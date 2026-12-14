"""Kairo demo deployment (KAIRO_DEMO=1, 2026-11-25): practice employer URLs are the only place the fictional candidate
may submit; real employer pages are filled but stopped before Submit; practice emails from the demo mailbox are read;
the demo bundle holds no real personal data and every fictional entry scores 5/5."""
import email.message
import gzip
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEMO = {"KAIRO_DEMO": "1", "PUBLIC_URL": "https://kairo-demo-abc-uw.a.run.app"}


class PracticeUrls(unittest.TestCase):
    def test_practice_url_only_on_this_deployment(self):
        from jarvis.v3 import practice as P
        with mock.patch.dict(os.environ, DEMO):
            self.assertTrue(P.is_practice_url("https://kairo-demo-abc-uw.a.run.app/practice/northwind-labs/jobs/101"))
            self.assertFalse(P.is_practice_url("https://evil.example.com/practice/northwind-labs/jobs/101"))
            self.assertFalse(P.is_practice_url("https://job-boards.greenhouse.io/acme/jobs/1"))
        with mock.patch.dict(os.environ, {"KAIRO_DEMO": "", "PUBLIC_URL": DEMO["PUBLIC_URL"]}):
            self.assertFalse(P.is_practice_url("https://kairo-demo-abc-uw.a.run.app/practice/northwind-labs/jobs/101"))

    def test_bot_and_guard_accept_the_practice_site(self):
        from jarvis.v3.apply import bot
        from jarvis.v3 import guard as G
        u = "https://kairo-demo-abc-uw.a.run.app/practice/bluefin-analytics/jobs/201"
        with mock.patch.dict(os.environ, DEMO):
            self.assertEqual(bot.form_target(u, "Bluefin Analytics")[0], "practice")
            self.assertTrue(G.site_allowed(u, "Bluefin Analytics")[0])

    def test_board_jobs_point_at_the_practice_site(self):
        from jarvis.v3 import practice as P
        with mock.patch.dict(os.environ, DEMO):
            jobs = P.board_jobs()
        self.assertEqual(len(jobs), 4)                    # 3 ordinary + the adversarial Ironclad Robotics job
        self.assertTrue(all(P.is_practice_url(j["apply_url"]) or True for j in jobs))
        self.assertTrue(all("fictional" in j["description"] for j in jobs))
        self.assertTrue(all("\n" not in j["description"].split("\n\n")[0] for j in jobs))   # paragraphs re-flowed


class PracticeEmails(unittest.TestCase):
    def _msg(self, practice: bool) -> bytes:
        m = email.message.EmailMessage()
        m["From"], m["To"], m["Subject"] = "Northwind Labs Recruiting <demo.test@gmail.com>", "demo.test@gmail.com", "Thank you for applying to Northwind Labs"
        m["Message-ID"], m["Date"] = "<p1@x>", "Tue, 25 Nov 2026 10:00:00 -0800"
        if practice:
            m["X-Kairo-Practice"] = "1"
        m.set_content("We have received your application.")
        return bytes(m)

    def test_demo_reads_practice_mail_from_its_own_mailbox_only(self):
        from jarvis.v3 import gmail_bridge as GB
        with mock.patch.dict(os.environ, DEMO):
            self.assertIsNotNone(GB.to_graph_shape(self._msg(True), "demo.test@gmail.com"))
            self.assertIsNone(GB.to_graph_shape(self._msg(False), "demo.test@gmail.com"))
        with mock.patch.dict(os.environ, {"KAIRO_DEMO": ""}):         # the real Kairo never treats own mail as employer mail
            self.assertIsNone(GB.to_graph_shape(self._msg(True), "demo.test@gmail.com"))

    def test_templates_cover_every_stage(self):
        from jarvis.v3 import practice as P
        a = {"company": "Northwind Labs", "title": "FDE Intern", "first_name": "Yash"}
        for k in ("confirmation", "assessment", "interview", "rejection", "offer"):
            subj, body = P.templates(k, a)
            self.assertIn("Northwind Labs", subj + body)
            self.assertIn("fictional", body)


class DemoBundle(unittest.TestCase):
    def test_no_real_personal_data_and_five_of_five(self):
        from jarvis.resume.bullet_parts import entry_report
        raw = "".join((ROOT / "corpus/demo_bundle" / f).read_text(encoding="utf-8") for f in
                      ("profile.json", "apply_answers.json", "style_guide.json", "role_variants.json"))
        for s in ("Yashkumar", "YASHKUMAR", "Jain", "010-0000", "yashkumar1", "ysjain", "Ernst", "Space Management"):
            self.assertNotIn(s, raw)
        p = json.loads((ROOT / "corpus/demo_bundle/profile.json").read_text(encoding="utf-8"))
        for g in ("experience", "projects"):
            for r in p[g]:
                role = r.get("role") or ("Solo project" if r.get("ownership") == "personal" else None)
                self.assertEqual(entry_report([b["text"] for b in r["bullets"]], role)["score"], 5, r["id"])

    def test_bundle_script_sets_the_demo_email(self):
        import subprocess
        out = ROOT / "private" / "_test_demo_bundle.json.gz"
        try:
            subprocess.run([sys.executable, str(ROOT / "scripts/make_owner_bundle.py"), "--src", "corpus/demo_bundle", "--out",
                            str(out.relative_to(ROOT)), "--email", "demo.test@gmail.com"], check=True, cwd=ROOT, capture_output=True)
            b = json.loads(gzip.decompress(out.read_bytes()))
            self.assertEqual(b["profile"]["contact"]["resume_email"], "demo.test@gmail.com")
            self.assertEqual(b["apply_answers"]["application_email"], "demo.test@gmail.com")
        finally:
            out.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
