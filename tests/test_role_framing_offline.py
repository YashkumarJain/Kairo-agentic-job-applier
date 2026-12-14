"""Role framing: title -> family rules, learned weights, plan rules, and (when the private profile is present) that every
hand-written role variant passes the zero-fabrication gate and no client name can reach a resume."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis.resume.role_framing import (FAMILIES, _skill_line_ok, bullet_usable, family_of, load_weights, plan,  # noqa: E402
                                        skills_line)

PRIVATE = ROOT / "private/profile.json"



def _client_name(profile: dict) -> str:
    """The hospital client's name comes from the private profile's forbidden claims, so it is never written in the repo."""
    for f in profile.get("forbidden_claims", []):
        m = re.fullmatch(r"\\b([A-Z][a-z]+ [A-Z][a-z]+)\\b", f["pattern"])
        if m:
            return m.group(1)
    return "__no_client__"


class FamilyRules(unittest.TestCase):
    def test_titles(self):
        cases = {"Forward Deployed Engineer Intern": "fde", "Deployment Strategist Intern": "fde", "Solutions Engineer": "fde",
                 "AI Engineer Intern": "ai", "Machine Learning Engineer Intern": "ai", "Applied AI Engineer": "ai",
                 "Data Engineer Intern": "data_eng", "Analytics Engineer": "data_eng",
                 "Data Scientist Intern": "data_science", "Applied Scientist Intern": "data_science",
                 "Quantitative Researcher Intern": "quant", "Quantitative Developer Intern": "quant",
                 "Full Stack Software Engineer Intern": "fullstack", "Frontend Engineer": "fullstack",
                 "Software Engineer Intern": "swe", "Backend Engineer": "swe", "SDE Intern": "swe"}
        for t, f in cases.items():
            self.assertEqual(family_of(t), f, t)

    def test_out_of_scope_titles(self):
        for t in ["Research Scientist Intern - Quantum", "Cooling Customer Engineer", "Senior Software Engineer",
                  "Engineering Manager", "Database Administrator - AI/ML", "Cashier"]:
            if t == "Research Scientist Intern - Quantum":
                self.assertNotEqual(family_of(t), "quant", t)
            else:
                self.assertIsNone(family_of(t), t)


class Weights(unittest.TestCase):
    def test_learned_weights_present_and_sensible(self):
        w = load_weights()
        self.assertTrue(set(FAMILIES) <= set(w))
        top = lambda f, n=25: list(w[f]["skills"])[:n]  # noqa: E731
        self.assertIn("React", top("fullstack"))
        self.assertIn("SQL", top("data_eng"))
        self.assertIn("Statistics", top("quant"))
        self.assertIn("Large language models", top("ai"))
        self.assertIn("Customer-facing", top("fde"))


class PlanRules(unittest.TestCase):
    def test_caveat_and_superseded_bullets_never_used(self):
        self.assertFalse(bullet_usable({"id": "x.b1", "text": "Estimated 60%; this is an approximate observation, not a campus-wide measured rate."}))
        self.assertFalse(bullet_usable({"id": "x.wip.b1", "text": "Began exploring AI review."}))
        self.assertFalse(bullet_usable({"id": "x.c1", "text": "Delivered the app end to end.", "resume_ok": False}))
        self.assertTrue(bullet_usable({"id": "x.b2", "text": "Authored 15+ requirement documents."}))

    def test_skills_line_has_no_soft_or_generic_terms(self):
        for s in ["Collaboration", "Workflow", "Research", "Communication", "Leadership"]:
            self.assertFalse(_skill_line_ok(s), s)
        self.assertTrue(_skill_line_ok("Python"))
        self.assertTrue(_skill_line_ok("Stakeholder management", "fde"))
        self.assertFalse(_skill_line_ok("Stakeholder management", "swe"))
        self.assertIn("Large language models (LLMs)", skills_line(["Large language models"]))

    def test_plan_on_synthetic_demo_profile(self):
        demo = json.loads((ROOT / "corpus/demo_profile.json").read_text(encoding="utf-8"))
        for fam in FAMILIES:
            p = plan(fam, demo, {"Python": [{"id": "x"}], "SQL": [{"id": "x"}], "React": [{"id": "x"}]})
            self.assertEqual(p["family"], fam)
            self.assertTrue(all(_skill_line_ok(s, fam) for s in p["surface_skills"]))


@unittest.skipUnless(PRIVATE.exists(), "private profile not present (expected outside the user's machine)")
class PrivateVariants(unittest.TestCase):
    def setUp(self):
        self.p = json.loads(PRIVATE.read_text(encoding="utf-8"))
        self.ev = json.loads((ROOT / "private/skill_evidence.json").read_text(encoding="utf-8")).get("evidence")
        self.v = json.loads((ROOT / "private/role_variants.json").read_text(encoding="utf-8"))["variants"]

    def test_every_variant_passes_the_gate(self):
        from jarvis.resume.verify import verify_document
        group = {r["id"]: g for g in ("experience", "projects") for r in self.p[g]}
        for fam, by in self.v.items():
            draft = {"experience": [], "projects": []}
            for rid, bl in by.items():
                draft[group[rid]].append({"id": rid, "bullets": bl})
            res = verify_document(draft, self.p, self.ev)
            self.assertTrue(res["ok"], (fam, res["issues"][:3]))

    def test_client_name_is_blocked(self):
        from jarvis.resume.verify import verify_bullet
        ey = next(r for r in self.p["experience"] if r["id"] == "exp.ey")
        iss = verify_bullet(f"Worked on the HMIS implementation for {_client_name(self.p)} hospital across every module.", ey, self.p, self.ev, ["exp.ey.d1"])
        self.assertIn("forbidden_claim", {i["kind"] for i in iss})
        for b in ey["bullets"]:
            self.assertNotIn(_client_name(self.p), b["text"])


if __name__ == "__main__":
    unittest.main()
