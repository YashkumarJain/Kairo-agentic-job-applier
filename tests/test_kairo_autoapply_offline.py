"""Kairo auto-apply (2026-11-09) offline tests: autopilot answers stay inside your records, one-time answers,
emailed security codes, the extension routes, and company careers-site search. No network, no LLM."""
import asyncio
import io
import json
import sys
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis.v3.apply import answers as A      # noqa: E402
from jarvis.v3 import official as O           # noqa: E402
from jarvis.v3.gmail_bridge import extract_code  # noqa: E402

PROFILE = json.loads((ROOT / "private/profile.json").read_text()) if (ROOT / "private/profile.json").exists() else json.loads((ROOT / "corpus/demo_profile.json").read_text())
STD = {"work_authorized_us": True, "sponsorship_internship": False, "sponsorship_future": True, "start_date": "2027-05-15",
       "one_time": {"relatives": "No", "background_check": "Yes", "previously_applied": "computed"}}


def fake_llm(answers):
    async def complete(task, messages, **kw):
        return {"text": json.dumps({"answers": answers}), "route": {}}
    return complete


class Autopilot(unittest.TestCase):
    def ctx(self, **kw):
        return A.Ctx(profile=PROFILE, std=STD, job={"company": "Acme", "title": "SWE Intern", "description": "Python"}, autopilot=True, **kw)

    def test_confident_answers_used_unsure_and_sensitive_stay(self):
        pend = [{"id": "q1", "label": "Which office would you prefer?", "kind": "select", "options": ["New York", "Remote"], "required": True},
                {"id": "q2", "label": "Years of Python experience", "kind": "text", "options": [], "required": True},
                {"id": "q3", "label": "Favorite team ritual", "kind": "text", "options": [], "required": True},
                {"id": "q4", "label": "Do you have a disability?", "kind": "select", "options": ["Yes", "No"], "required": True}]
        got = {"q1": {"answer": "Remote", "confidence": "high"}, "q2": {"answer": "987654", "confidence": "high"},
               "q3": {"answer": "x", "confidence": "low"}, "q4": {"answer": "No", "confidence": "high"}}
        r = asyncio.run(A.autopilot_answers(pend, [], self.ctx(), complete=fake_llm(got)))
        ids = {a["id"]: a for a in r["answers"]}
        self.assertEqual(ids["q1"]["option"], "Remote")
        self.assertNotIn("q2", ids)                                  # a number not in your records is never sent
        self.assertNotIn("q3", ids)                                  # low confidence stops
        self.assertNotIn("q4", ids)                                  # sensitive questions are never answered by the model
        self.assertEqual({p["id"] for p in r["still"]}, {"q2", "q3", "q4"})

    def test_option_must_exist(self):
        pend = [{"id": "q1", "label": "Preferred team", "kind": "radio", "options": ["Infra", "Data"], "required": True}]
        r = asyncio.run(A.autopilot_answers(pend, [], self.ctx(), complete=fake_llm({"q1": {"answer": "Mobile", "confidence": "high"}})))
        self.assertEqual(r["answers"], [])

    def test_one_time_answers(self):
        c = self.ctx()
        r = A.rule({"label": "Do you have any relatives employed by Acme?", "kind": "radio", "options": ["Yes", "No"], "required": True}, c)
        self.assertEqual(r[0], "answer"); self.assertEqual(r[1]["option"], "No")
        r = A.rule({"label": "Are you willing to undergo a background check?", "kind": "select", "options": ["Yes", "No"], "required": True}, c)
        self.assertEqual(r[1]["option"], "Yes")
        r = A.rule({"label": "Have you previously applied to Acme?", "kind": "radio", "options": ["Yes", "No"], "required": True}, c)
        self.assertEqual(r[1]["option"], "No")
        c.job["_applied_before"] = True
        r = A.rule({"label": "Have you previously applied to Acme?", "kind": "radio", "options": ["Yes", "No"], "required": True}, c)
        self.assertEqual(r[1]["option"], "Yes")


class Codes(unittest.TestCase):
    def test_extract(self):
        self.assertEqual(extract_code("Security code for your application", "Copy and paste this code into the security code field on your application: nTw8Kp2Q"), "nTw8Kp2Q")
        self.assertEqual(extract_code("Your verification code", "Your code is 482913."), "482913")
        self.assertEqual(extract_code("Security code for your application to Acme",
                                      "Copy and paste this code into the security code field on your application: nTwqKpzQ"), "nTwqKpzQ")
        self.assertIsNone(extract_code("Thanks for applying", "We received your application and will be in touch."))


class CompanySite(unittest.TestCase):
    def test_only_own_domain_intern_postings(self):
        res = [{"url": "https://careers.blackrock.com/job/new-york/2027-summer-internship-program-amers/45831/1", "title": "2027 Summer Internship Program - AMERS | BlackRock"},
               {"url": "https://careers.blackrock.com/early-careers/", "title": "Early careers"},                       # a listing page
               {"url": "https://jobright.ai/jobs/info/abc", "title": "BlackRock 2027 Summer Intern"},                  # third party
               {"url": "https://careers.blackrock.com/job/ny/vice-president/45831/2", "title": "Vice President"}]       # not an internship
        out = O.company_web_jobs("BlackRock", "internship", search=lambda q: res, year=2027)
        self.assertEqual([j["title"] for j in out], ["2027 Summer Internship Program - AMERS"])
        self.assertTrue(out[0]["apply_url"].startswith("https://careers.blackrock.com/"))


class ExtensionZip(unittest.TestCase):
    @unittest.skipUnless((ROOT / "private/profile.json").exists(), "owner profile not present")
    def test_zip_has_apply_all(self):
        import os
        import subprocess
        code = ("from fastapi.testclient import TestClient\nimport main, io, zipfile, json\n"
                "with TestClient(main.app) as c:\n r = c.get('/fill/kairo-fill-extension.zip'); z = zipfile.ZipFile(io.BytesIO(r.content))\n"
                " bg = z.read('kairo-fill/background.js').decode(); m = json.loads(z.read('kairo-fill/manifest.json'))\n"
                " s = c.get('/api/apply/settings').json(); q = c.get('/api/fill/queue').json(); st = c.get('/api/apply/apply-all').json()\n"
                " print('OUT', json.dumps({'names': sorted(z.namelist()), 'origin': '__ORIGIN__' not in bg, 'popup': m['action']['default_popup'],"
                " 'auto': s['auto_submit'], 'queue': q['jobs'], 'mode': st.get('mode')}))\n")
        env = {**os.environ, "JARVIS_V3": "1", "JARVIS_OWNER_ONLY": "1", "JARVIS_BOARD_BACKEND": "memory", "JARVIS_WARM_BROWSER": "0",
               "JARVIS_DEV_NO_AUTH": "1", "OPENAI_API_KEY": "", "GROQ_API_KEY": "", "TAVILY_API_KEY": "", "GMAIL_APP_PASSWORD": ""}
        env.pop("JARVIS_SESSION_SECRET", None)
        p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=150)
        line = next((l for l in p.stdout.splitlines() if l.startswith("OUT ")), None)
        self.assertIsNotNone(line, p.stderr[-2000:])
        r = json.loads(line[4:])
        self.assertEqual(r["names"], sorted(f"kairo-fill/{n}" for n in ["manifest.json", "background.js", "popup.html", "popup.js", "core.js", "fill.js", "README.txt", "icon.png"]))
        self.assertTrue(r["origin"]); self.assertEqual(r["popup"], "popup.html")
        self.assertTrue(r["auto"]); self.assertEqual(r["queue"], []); self.assertEqual(r["mode"], "submit")


if __name__ == "__main__":
    unittest.main()


class TwentyFourHourAutoApply(unittest.TestCase):
    @unittest.skipUnless((ROOT / "private/profile.json").exists(), "owner profile not present")
    def test_daily_run_queues_the_fresh_job_first(self):
        import os
        import subprocess
        code = r'''
import asyncio, json, time
import main
from jarvis.v3 import jobqueue as Q
b = main.BOARD
now = time.time()
b._col("owner", "jobs")["f1"] = {"key": "f1", "company": "Acme", "title": "Software Engineer Intern", "location": "Austin, TX",
    "screening": "analyzed", "analysis": {"match_pct": 80}, "fresh": True, "fresh_until": now + 3600, "apply_url": "https://job-boards.greenhouse.io/acme/jobs/1"}
b.save_application("owner", {"key": "f1", "company": "Acme", "title": "Software Engineer Intern", "status": "resume_ready", "resume_name": "r.docx", "apply": {}})
Q.ensure_worker = lambda *a, **k: True
Q.enqueue(b, "owner", "submit", [{"key": "old1"}, {"key": "old2"}])
asyncio.run(Q.HANDLERS["daily"](b, "owner", {"key": "f1", "label": "Acme"}))
q = Q.get(b, "owner", "submit")
print("OUT", json.dumps([[i["key"], i.get("data")] for i in q["items"]]))
'''
        env = {**os.environ, "JARVIS_V3": "1", "JARVIS_OWNER_ONLY": "1", "JARVIS_BOARD_BACKEND": "memory", "JARVIS_WARM_BROWSER": "0",
               "JARVIS_DEV_NO_AUTH": "1", "OPENAI_API_KEY": "", "GROQ_API_KEY": "", "TAVILY_API_KEY": "", "GMAIL_APP_PASSWORD": ""}
        env.pop("JARVIS_SESSION_SECRET", None)
        p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=150)
        line = next((l for l in p.stdout.splitlines() if l.startswith("OUT ")), None)
        self.assertIsNotNone(line, p.stderr[-2000:])
        self.assertEqual(json.loads(line[4:]), [["f1", {"fresh": True}], ["old1", None], ["old2", None]])


class CompanySiteShape(unittest.TestCase):
    def test_company_site_jobs_have_the_job_search_shape(self):
        res = [{"url": "https://careers.palantir.com/jobs/123-forward-deployed-engineer-intern", "title": "Forward Deployed Engineer Intern | Palantir"}]
        out = O.company_web_jobs("Palantir", "internship", search=lambda q: res, year=2027)
        self.assertTrue(out)
        for k in ("job_id", "company", "title", "apply_url", "description", "warnings", "description_source"):
            self.assertIn(k, out[0])
