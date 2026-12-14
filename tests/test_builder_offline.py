"""Builder <-> gate loop with scripted (fake) LLMs on the synthetic demo profile: fabricated bullets must never reach
the final document, the judge's own hallucinated quotes must be caught, and header facts must come from the profile."""
import asyncio
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis.resume import builder, entail  # noqa: E402
from jarvis.resume.verify import verify_bullet, record_index  # noqa: E402

DEMO = json.loads((ROOT / "corpus/demo_profile.json").read_text())
JD = """Software Engineer Intern
Requirements
- Python and SQL
- Experience with REST APIs and PostgreSQL
- Kubernetes
Nice to have
- LangChain or RAG experience
- Docker"""


def B(text, *sids):
    return {"text": text, "source_ids": list(sids)}


ROUND1 = {"summary": "Engineer with 5 years of Kubernetes experience.",
          "experience": [{"id": "exp.acme", "bullets": [
              B("Built Python and FastAPI services on PostgreSQL serving 12 internal dashboards for three business teams.", "exp.acme.b1"),
              B("Automated weekly data-quality checks with pandas and SQL, cutting manual review from 6 hours to 1 hour.", "exp.acme.b2"),
              B("Wrote 400 unit and integration tests with pytest and GitHub Actions CI.", "exp.acme.b3"),          # inflated
              B("Led a team of analysts to deploy REST APIs on Kubernetes.", "exp.acme.b4"),                       # role + tool
              {"text": "Documented REST APIs for two client integrations.", "source_ids": []}]}],              # no citation
          "projects": [{"id": "proj.rag", "bullets": [B("Built a RAG question-answering app over 300 lecture notes with LangChain and Chroma, citing source pages.", "proj.rag.b1"),
                                                  B("Built a RAG app over 300 lecture notes with LangChain, Chroma, and citations.", "proj.rag.b1")]},
                       {"id": "proj.ghost", "bullets": [B("Built a compiler in Rust.", "proj.ghost.b1")]}],                # unknown record
          "leadership": []}
ROUND2 = json.loads(json.dumps(ROUND1))
ROUND2["summary"] = ""
ROUND2["experience"][0]["bullets"][2] = B("Wrote 140 unit and integration tests with pytest and set up GitHub Actions CI for four repositories.", "exp.acme.b3")
ROUND2["experience"][0]["bullets"][4] = B("Documented REST APIs for two client integrations with product managers and analysts.", "exp.acme.b4")
# round 2 still keeps the Kubernetes bullet -> must be reverted to the source text by repair()


class ScriptedLLM:
    def __init__(self, *outs):
        self.outs, self.calls = list(outs), []

    async def __call__(self, messages):
        self.calls.append(messages)
        return json.dumps(self.outs.pop(0) if len(self.outs) > 1 else self.outs[0])


class QuotingJudge:
    """Marks a bullet supported by quoting the first 8 words of its source - except bullets mentioning 'citations',
    which it 'supports' with a quote that is NOT in the source (a judge hallucination that must be caught)."""
    async def __call__(self, messages):
        req = messages[1]["content"]
        res = []
        for blk in req.split("### id: ")[1:]:
            bid, rest = blk.split("\n", 1)
            src = rest.split("SOURCE:\n", 1)[1].split("\nCANDIDATE:\n")[0]
            cand = rest.split("\nCANDIDATE:\n", 1)[1]
            quote = "with page-level citations verified by reviewers" if "citations" in cand else " ".join(src.split()[:8])
            res.append({"id": bid.strip(), "claims": [{"claim": cand[:60], "verdict": "supported", "quote": quote}]})
        return json.dumps({"results": res})


def run(coro):
    return asyncio.run(coro)


class BuilderLoop(unittest.TestCase):
    def setUp(self):
        self.llm = ScriptedLLM(ROUND1, ROUND2, ROUND2)
        self.out = run(builder.build(JD, "Software Engineer Intern", DEMO, self.llm, judge=QuotingJudge(), rounds=3))
        self.recs = record_index(DEMO)

    def all_bullets(self):
        return [(e["id"], b) for g in ("experience", "projects", "leadership") for e in self.out["draft"][g] for b in e["bullets"]]

    def test_final_document_has_zero_hard_issues(self):
        blocks = [i for i in self.out["report"]["issues"] if i["severity"] == "block"]
        self.assertEqual(blocks, [])
        for rid, b in self.all_bullets():
            self.assertEqual([i for i in verify_bullet(b["text"], self.recs[rid], DEMO, None, b["source_ids"])
                              if i["severity"] == "block"], [], b["text"])

    def test_fabrications_never_survive(self):
        text = " ".join(b["text"] for _, b in self.all_bullets()) + " " + self.out["draft"]["summary"]
        for bad in ("400", "Kubernetes", "Led a team", "compiler", "5 years"):
            self.assertNotIn(bad, text)
        self.assertNotIn("proj.ghost", [e["id"] for e in self.out["draft"]["projects"]])

    def test_feedback_loop_ran_and_reported_issues(self):
        self.assertGreaterEqual(len(self.llm.calls), 2)
        fb = self.llm.calls[1][-1]["content"]
        for kind in ("unsupported_number", "leadership_inflation", "missing_source_ids", "unknown_record"):
            self.assertIn(kind, fb)

    def test_judge_hallucinated_quote_is_caught(self):
        rag = [b for rid, b in self.all_bullets() if rid == "proj.rag"]
        self.assertEqual([b["text"] for b in rag], ["Built a RAG question-answering app over 300 lecture notes with LangChain and Chroma, citing source pages."])
        self.assertTrue(any("citations" in r["text"] and r["action"] == "dropped bullet" for r in self.out["repairs"]))

    def test_no_duplicate_sources(self):
        acme = [b["text"] for rid, b in self.all_bullets() if rid == "exp.acme"]
        self.assertEqual(len([t for t in acme if "REST APIs" in t]), 1, acme)

    def test_skills_and_gaps_are_deterministic(self):
        self.assertNotIn("Kubernetes", self.out["skills"])
        self.assertIn("Kubernetes", [g["skill"] for g in self.out["gaps"]])
        self.assertEqual(self.out["skills"][:6], ["REST APIs", "PostgreSQL", "Python", "SQL", "Docker", "LangChain"])
        self.assertIn("RAG", self.out["skills"])                       # 'retrieval-augmented question-answering app'
        self.assertIn("GitHub Actions", self.out["skills"])            # user's own spelling
        for junk in ("API", "REST", "Automation", "Dashboard", "Programming", "Mentorship"):
            self.assertNotIn(junk, self.out["skills"])

    def test_render_uses_profile_facts(self):
        txt = builder.render_text(self.out["draft"], DEMO)
        self.assertIn("ALEX RIVERA", txt)
        self.assertIn("Master of Science in Computer Science, Example State University | Jan 2026 - Expected Dec 2027", txt)
        self.assertIn("Software Engineer, Acme Analytics", txt)


class FailClosed(unittest.TestCase):
    def test_garbage_llm_gives_empty_but_safe_doc(self):
        async def junk(_):
            return "sorry, I cannot do that"
        out = run(builder.build(JD, "SWE Intern", DEMO, junk, judge=QuotingJudge(), rounds=2))
        self.assertEqual(sum(len(out["draft"][g]) for g in ("experience", "projects", "leadership")), 0)
        self.assertTrue(out["report"]["ok"])

    def test_judge_error_fails_closed(self):
        async def boom(_):
            raise TimeoutError
        r = run(entail.entail([{"id": "x", "bullet": "a", "source": "a b c"}], boom))
        self.assertFalse(r["x"]["ok"])

    def test_no_judge_reverts_review_level_bullets(self):
        para = {"summary": "", "experience": [{"id": "exp.acme", "bullets": [
            B("Partnered with product managers on requirement workshops, shaping integration roadmaps and stakeholder alignment.", "exp.acme.b4")]}],
                "projects": [], "leadership": []}
        out = run(builder.build(JD, "SWE Intern", DEMO, ScriptedLLM(para), judge=None, rounds=1))
        texts = [b["text"] for e in out["draft"]["experience"] for b in e["bullets"]]
        self.assertTrue(all(t.startswith("Partnered with product managers and analysts to gather requirements") for t in texts), texts)


if __name__ == "__main__":
    unittest.main()


class BuilderCheckerLoop(unittest.TestCase):
    def test_loop_reports_scores_and_never_passes_with_fabrication(self):
        async def reviewer(_):
            return json.dumps({"overall": 92})
        out = run(builder.build_and_check(JD, "Software Engineer Intern", DEMO, ScriptedLLM(ROUND2), judge=QuotingJudge(),
                                          reviewers=(reviewer, reviewer), max_rounds=3))
        self.assertTrue(out["history"])
        self.assertEqual(out["built"]["report"]["blocks"], [])
        self.assertIn("SOFTWARE ENGINEER INTERN", out["text"])
        self.assertRegex(out["text"], r"Jul 2022 - Jul 2025")
        if not out["check"]["passes"]:
            self.assertIn("Kubernetes", out["unreachable_reason"])          # the honest reason, not a fake keyword

    def test_missing_reviewer_is_not_a_pass(self):
        async def broken(_):
            raise RuntimeError("503")
        out = run(builder.build_and_check(JD, "Software Engineer Intern", DEMO, ScriptedLLM(ROUND2), judge=QuotingJudge(),
                                          reviewers=(broken,), max_rounds=1))
        self.assertFalse(out["check"]["passes"])
