"""Five-part resume rule (owner, 2026-11-23): every experience / project entry answers problem, built, challenge,
result and role; bullets read human; the builder prefers complete bullets; auto-apply holds a resume whose weakest entry
is below the target; proposed rewrites pass the zero-fabrication gate."""
import asyncio
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis.resume import bullet_parts as bp  # noqa: E402
from jarvis.resume.quality_score import five_part_report  # noqa: E402

COMPLETE = [
    "Co-built an internal document-routing application with Power Apps and Power Automate that replaced manual routing steps.",
    "With the project team, resolved a government-portal integration that was not technically possible; the client accepted the workflow.",
]
FEATURE_LIST = ["Co-developed a mobile finance application combining dashboards, budgeting and savings goals.",
                "Supported voice interaction and dashboard views for spending and cash flow."]


class Parts(unittest.TestCase):
    def test_complete_entry_scores_five(self):
        r = bp.entry_report(COMPLETE)
        self.assertEqual(r["score"], 5, r)
        self.assertEqual(r["missing"], [])

    def test_feature_list_misses_problem_and_result(self):
        r = bp.entry_report(FEATURE_LIST)
        self.assertIn("problem", r["missing"])
        self.assertIn("result", r["missing"])

    def test_record_role_line_counts(self):
        r = bp.entry_report(["Built a Python QR code scanner with OpenCV."], role="Solo project")
        self.assertTrue(r["parts"]["role"])

    def test_complete_bullets_rank_higher(self):
        self.assertGreater(bp.bullet_bonus(COMPLETE[0]), bp.bullet_bonus(FEATURE_LIST[1]))

    def test_questions_round_robin_two_per_entry(self):
        ents = [{"id": "proj.a", "name": "A", "bullets": FEATURE_LIST}, {"id": "proj.b", "name": "B", "bullets": ["Wrote code."]}]
        qs = bp.questions(ents, limit=8)
        self.assertEqual({q["record_id"] for q in qs[:2]}, {"proj.a", "proj.b"})
        self.assertTrue(all(sum(1 for q in qs if q["record_id"] == r) <= 2 for r in ("proj.a", "proj.b")))
        self.assertEqual(bp.questions(ents, asked={"problem:proj.a", "result:proj.a", "role:proj.a", "challenge:proj.a",
                                                   "problem:proj.b", "result:proj.b", "role:proj.b", "challenge:proj.b",
                                                   "built:proj.b"}), [])

    def test_ai_tone(self):
        self.assertEqual(bp.ai_tone("Reviewed space-utilization records in the facilities database."), [])
        self.assertEqual(bp.ai_tone("Spearheaded a robust pipeline leveraging seamless APIs."),
                         ["leveraging", "robust", "seamless", "spearheaded"])

    def test_report_ok_needs_every_entry_at_target(self):
        rep = five_part_report([{"id": "a", "name": "A", "bullets": COMPLETE}, {"id": "b", "name": "B", "bullets": FEATURE_LIST}])
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["entries"][0]["score"], 5)
        self.assertTrue(five_part_report([{"id": "a", "name": "A", "bullets": COMPLETE}])["ok"])


class AgentMerge(unittest.TestCase):
    def test_rules_decide_model_only_advises(self):
        """The gate is reproducible: the model can dispute a part (shown as advice) but cannot move the score."""
        from jarvis.v3.resume_agent import five_part
        ents = [{"id": "a", "name": "A", "bullets": FEATURE_LIST}, {"id": "b", "name": "B", "bullets": COMPLETE}]
        llm = {"a": {"problem": 1, "built": 1, "challenge": 1, "result": 1, "role": 1, "fix": ""},
               "b": {"problem": 0, "built": 1, "challenge": 1, "result": 1, "role": 1, "fix": "say what was slow"}}
        r = five_part(ents, llm)
        det = [bp.entry_report(FEATURE_LIST)["score"], bp.entry_report(COMPLETE)["score"]]
        self.assertEqual([e["score"] for e in r["entries"]], det)
        self.assertEqual(r["entries"][1]["disputed"], ["problem"])
        self.assertEqual(five_part(ents, llm)["min"], five_part(ents, None)["min"])

    def test_story_answer_declares_its_part(self):
        r = bp.entry_report(["Built a Python QR code scanner with OpenCV."], role="Solo project")
        self.assertIn("problem", r["missing"])
        r2 = bp.entry_report(["Built a Python QR code scanner with OpenCV.", "Library staff had to type ISBNs by hand."],
                             role="Solo project", declared=["problem"])
        self.assertNotIn("problem", r2["missing"])


class Gate(unittest.TestCase):
    def test_auto_apply_holds_a_weak_story(self):
        from jarvis.v3.apply import runner

        class B:
            def __init__(self):
                self.app = {"key": "k", "status": "resume_ready", "company": "X", "apply": {},
                            "five_part": {"min": 3, "avg": 4.0, "ok": False}}

            def get_application(self, bk, key):
                return self.app

            def update_application(self, bk, key, patch):
                self.app.update(patch)

            def doc_get(self, *a):
                return {}
        b = B()
        r = asyncio.run(runner.apply_one(b, "owner", "k", auto=True))
        self.assertEqual(r["state"], "needs_you")
        self.assertIn("story score 3/5", r["reason"])
        self.assertIn("Nothing was submitted", r["reason"])


PRIVATE = ROOT / "private/five_part_variants.proposed.json"


@unittest.skipUnless(PRIVATE.exists(), "private proposal not present")
class ProposedRewrites(unittest.TestCase):
    def test_every_proposed_rewrite_passes_the_gate_and_reads_human(self):
        from jarvis.resume.verify import verify_document
        p = json.loads((ROOT / "private/profile.json").read_text(encoding="utf-8"))
        ev = json.loads((ROOT / "private/skill_evidence.json").read_text(encoding="utf-8")).get("evidence")
        v = json.loads(PRIVATE.read_text(encoding="utf-8"))["_all"]
        group = {r["id"]: g for g in ("experience", "projects") for r in p[g]}
        for rid, bl in v.items():
            draft = {"experience": [], "projects": []}
            draft[group[rid]].append({"id": rid, "bullets": bl})
            res = verify_document(draft, p, ev)
            self.assertTrue(res["ok"], (rid, res["issues"][:2]))
            for b in bl:
                self.assertEqual(bp.ai_tone(b["text"]), [], b["text"])


if __name__ == "__main__":
    unittest.main()
