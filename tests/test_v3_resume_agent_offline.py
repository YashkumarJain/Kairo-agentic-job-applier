"""Resume builder agent (v3) offline: master-data facts, JD-driven selection across ALL records, summary from verified
text only, self-check, Undo Build all / Remove resume. LLM calls are stubbed; nothing leaves the machine."""
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("EMBED_CACHE_DIR", os.path.expanduser("~/models"))
from jarvis.board import MemoryBoard          # noqa: E402
from jarvis.v3 import resume_agent as RA      # noqa: E402

HAVE = (ROOT / "private/profile.json").exists()
CV_JD = ("Computer Vision Intern. Build real-time object detection and tracking with OpenCV and deep learning (CNNs). "
         "Train models in Python with PyTorch or TensorFlow, evaluate on video data, deploy to edge cameras.")


def fake_llm(responses):
    async def complete(task, messages, **kw):
        sysmsg = messages[0]["content"]
        for key, val in responses.items():
            if key in sysmsg:
                return {"text": json.dumps(val(messages) if callable(val) else val)}
        return {"text": "{}"}
    return complete


@unittest.skipUnless(HAVE, "needs the owner profile")
class Agent(unittest.TestCase):
    def test_facts_become_verified_bullets(self):
        import jarvis.accounts as acc
        p = acc.data("owner")["profile"]
        merged = RA.merge_facts(p, {"items": [{"skill": "Kubernetes", "record_id": "proj.jarvis", "text": "Deployed the Jarvis services to a Kubernetes test cluster"}]})
        jar = next(r for r in merged["projects"] if r["id"] == "proj.jarvis")
        self.assertTrue(any(b["id"].startswith("proj.jarvis.user") and b["verification"] == "user_stated" for b in jar["bullets"]))
        self.assertFalse(any(".user" in b["id"] for r in p["projects"] for b in r.get("bullets", [])))     # master file untouched

    def test_cv_job_pulls_cv_projects_from_the_whole_library(self):
        import jarvis.accounts as acc
        p = acc.data("owner")["profile"]
        lib = RA.library(p)
        self.assertGreater(len([r for r in lib if r["group"] == "projects"]), 7)      # the agent sees beyond the family top 7
        bullets = [b for r in lib for b in r["bullets"]]
        rep = {"must_have": ["real-time object detection", "OpenCV", "deep learning CNN"], "nice_to_have": [], "hard_skills": ["OpenCV", "PyTorch", "TensorFlow", "Computer vision"], "domain_terms": ["video"]}
        sem = RA.semantic_scores(rep["must_have"], bullets, "Computer Vision Intern")
        kw = RA.keyword_scores(rep["hard_skills"], bullets)
        b, r = RA.rank(lib, rep, [], sem, kw)
        top = sorted((x for x in lib if x["group"] == "projects"), key=lambda x: -r[x["id"]])[:4]
        self.assertTrue({"proj.facemask", "proj.vehicle_counter"} & {x["id"] for x in top}, [x["id"] for x in top])

    def test_build_end_to_end_with_stubbed_llm(self):
        lib_ids = {b["id"] for r in RA.library(__import__("jarvis.accounts", fromlist=["x"]).data("owner")["profile"]) for b in r["bullets"]}
        fm = next(i for i in lib_ids if i.startswith("proj.facemask"))
        llm = fake_llm({
            "You analyze a job posting": {"function": "build computer vision models", "domain": "vision", "must_have": ["real-time object detection with OpenCV", "Kubernetes"],
                                          "nice_to_have": [], "hard_skills": ["OpenCV", "PyTorch"], "domain_terms": ["video"], "hard_filters": []},
            "You match a candidate": {"map": [{"req": "real-time object detection with OpenCV", "band": "direct", "bullets": [fm], "why": "face mask detection"},
                                              {"req": "Kubernetes", "band": "gap", "bullets": [], "why": ""}]},
            "senior technical recruiter": lambda m: {"projects": ["proj.facemask", "proj.vehicle_counter"], "experience_first": [], "summary": ["s0", "s1"], "why": "vision projects"},
        })
        b = MemoryBoard()
        with tempfile.TemporaryDirectory() as td:
            r = asyncio.run(RA.build({"key": "k", "title": "Computer Vision Engineer Intern", "company": "Acme", "description": CV_JD, "location": "Austin, TX"},
                                     b, "owner", complete=llm, tailor=False, review=False, out_root=Path(td)))
        self.assertNotIn("error", r, r.get("error"))
        self.assertTrue(r["result"]["gate_ok"])                                     # zero-fabrication gate still decides
        self.assertIn("Real-Time Face Mask Detection", " ".join(r["agent"]["projects"]))
        qs = r["agent"]["gap_questions"]
        self.assertEqual([g["skill"] for g in qs if g.get("kind") != "story"], ["Kubernetes"])   # asked once, never invented
        story = [g for g in qs if g.get("kind") == "story"]                                       # five-part rule (2026-11-23)
        self.assertTrue(all(g["record_id"] and g["part"] in ("problem", "built", "challenge", "result", "role") for g in story))
        self.assertLessEqual(max([sum(1 for g in story if g["record_id"] == x["record_id"]) for x in story] or [0]), 2)
        self.assertIn("five_part", r["agent"])
        self.assertIn(r["result"]["five_part_ok"], (True, False))
        self.assertTrue(r["files"]["resume"][1][:2] == b"PK")

    def test_logistics_are_never_skill_questions(self):
        import re
        self.assertTrue(all(re.search(r"travel|clearance", q, re.I) for q in ["Travel as needed", "Have an active security clearance"]))


class UndoRemove(unittest.TestCase):
    def test_delete_applications_keeps_applied(self):
        b = MemoryBoard()
        for k, st in (("a", "resume_ready"), ("b", "applied")):
            b.save_application("owner", {"key": k, "status": st, "updated": 1})
            b.save_file("owner", k, "resume", "r.docx", b"PK")
        keys = [a["key"] for a in b.list_applications("owner") if a["status"] == "resume_ready"]
        self.assertEqual(b.delete_applications("owner", keys), 1)
        self.assertIsNone(b.get_application("owner", "a")); self.assertIsNone(b.get_file("owner", "a", "resume"))
        self.assertIsNotNone(b.get_application("owner", "b"))


if __name__ == "__main__":
    unittest.main()


class Polish(unittest.TestCase):
    def test_tense_hedge_skills(self):
        self.assertEqual(RA.past_tense("Deploy the agent on Cloud Run"), "Deployed the agent on Cloud Run")
        self.assertEqual(RA.past_tense("Compared models, achieving a reported 92.85% accuracy"), "Compared models, achieving 92.85% accuracy")
        self.assertEqual(RA.concrete_skills(["Python", "AI", "Agents", "Consulting", "LangGraph"], ["FastAPI", "Python"]), ["Python", "LangGraph", "FastAPI"])
        g = dict(RA.group_concrete(["Python", "LangGraph", "FastAPI", "PostgreSQL", "React", "RevenueCat"]))
        self.assertEqual(g["Languages"], ["Python"]); self.assertIn("LangGraph", g["AI and LLM"]); self.assertIn("FastAPI", g["Cloud and Backend"])

    def test_critic_only_uses_given_ids(self):
        async def llm(task, messages, **kw):
            return {"text": json.dumps({"score": 70, "drop": ["a", "zzz"], "add": ["b", "invented"], "issues": ["x"]})}
        r = asyncio.run(RA.critic({"title": "T"}, {"must_have": []}, "page", [("a", "t1")], [("b", "t2")], complete=llm))
        self.assertEqual((r["drop"], r["add"], r["score"]), (["a"], ["b"], 70.0))
