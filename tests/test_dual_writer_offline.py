"""Resume agent with two writers (OpenAI + Gemini, cross-family fact-check) and two advisory scorers (NVIDIA + Groq).
Fake models only, synthetic demo profile, no network."""
import asyncio
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis.analysis.keywords import extract_job_keywords  # noqa: E402
from jarvis.resume.builder import merged_evidence  # noqa: E402
from jarvis.resume.compose import compose  # noqa: E402
from jarvis.resume.reviewers import add_to_report, review  # noqa: E402
from jarvis.resume.tailor import build_request, tailor_dual  # noqa: E402

DEMO = json.loads((ROOT / "corpus/demo_profile.json").read_text(encoding="utf-8"))
JD = ("Software Engineer Intern, Summer 2027. Build backend services and REST APIs in Python with PostgreSQL. "
      "Write unit tests, work with Docker and Git, and collaborate with product teams. Experience with React is a plus. ") * 3
TITLE = "Software Engineer Intern"
# bullet 1: "Deployed the assistant as a Docker container behind a FastAPI endpoint that streams answers to a React chat page."
FEWER_KW = "Streamed answers to a React chat page from a FastAPI endpoint, deploying the assistant as a container."
MORE_KW = "Deployed the assistant behind a FastAPI endpoint as a Docker container, streaming answers to a React chat page."
# bullet 2: "Built a React and TypeScript web app with a Node.js and Express API for splitting shared expenses among roommates."
B2 = "Built a web app in React and TypeScript with a Node.js and Express API that splits shared expenses among roommates."


def writer(drafts, provider, fail=False):
    async def llm(_messages):
        if fail:
            raise RuntimeError("503 high demand")
        return json.dumps({"bullets": [{"n": n, "text": t} for n, t in drafts.items()]})
    llm.last_route = {"provider": provider, "provider_name": provider.title(), "model": provider + "-model", "is_fallback": False}
    return llm


def judge(name, calls, ok=True):
    """Supports every claim with a verbatim quote from the SOURCE (or rejects all). Records who was asked."""
    async def j(messages):
        calls.append(name)
        req = messages[-1]["content"]
        out = []
        for block in req.split("### id: ")[1:]:
            bid, rest = block.split("\n", 1)
            src = re.search(r"SOURCE:\n(.*?)\nCANDIDATE:", rest, re.S).group(1)
            out.append({"id": bid.strip(), "claims": [{"claim": "all", "verdict": "supported" if ok else "not_supported",
                                                       "quote": src[:40]}]})
        return json.dumps({"results": out})
    j.provider = name
    return j


def setup():
    c = compose(JD, TITLE, DEMO, evidence={}, variants={})
    kws = extract_job_keywords(JD, TITLE)
    _, items = build_request(c["doc"], TITLE, JD, kws, DEMO, 16)
    assert items[0][3]["text"].startswith("Deployed the assistant") and items[1][3]["text"].startswith("Built a React")
    return c, kws, items


def run(c, kws, writers):
    return asyncio.run(tailor_dual(c["doc"], TITLE, JD, kws, DEMO, merged_evidence(DEMO, {}), writers))


class DualWriter(unittest.TestCase):
    def test_cross_family_judges_and_best_draft_wins(self):
        c, kws, items = setup()
        calls = []
        ws = [{"name": "OpenAI", "llm": writer({1: FEWER_KW, 2: B2}, "openai"),
               "judge": lambda p: judge("gemini" if p != "gemini" else "openai", calls)},
              {"name": "Gemini", "llm": writer({1: MORE_KW, 2: B2}, "gemini"), "judge": lambda p: judge("openai", calls)}]
        res = run(c, kws, ws)
        self.assertEqual(sorted(calls), ["gemini", "openai"])               # each family checked the OTHER one's drafts
        by = {ch["before"][:12]: ch["by"] for ch in res["changes"]}
        self.assertEqual(by["Deployed the"], "Gemini")                        # more of the posting's keywords (Docker)
        self.assertEqual(by["Built a Reac"], "OpenAI")                        # tie -> OpenAI
        g, ei, bi, _ = items[0]
        self.assertEqual(c["doc"][g][ei]["bullets"][bi]["text"], MORE_KW)
        self.assertEqual(c["doc"][g][ei]["bullets"][bi]["tailored_by"], "Gemini")
        self.assertEqual({w["name"]: w["chosen"] for w in res["writers"]}, {"OpenAI": 1, "Gemini": 1})
        first = next(ch for ch in res["changes"] if ch["by"] == "Gemini")
        self.assertEqual(first["other_draft"], FEWER_KW)                      # the losing draft is kept for the report

    def test_a_writer_that_is_down_is_reported_and_the_other_still_tailors(self):
        c, kws, _ = setup()
        calls = []
        ws = [{"name": "OpenAI", "llm": writer({1: FEWER_KW}, "openai"), "judge": lambda p: judge("gemini", calls)},
              {"name": "Gemini", "llm": writer({}, "gemini", fail=True), "judge": lambda p: judge("openai", calls)}]
        res = run(c, kws, ws)
        self.assertEqual([ch["by"] for ch in res["changes"]], ["OpenAI"])
        gem = next(w for w in res["writers"] if w["name"] == "Gemini")
        self.assertIn("503", gem["error"])
        self.assertEqual(calls, ["gemini"])

    def test_no_independent_judge_or_failed_check_keeps_the_original(self):
        c, kws, items = setup()
        before = items[0][3]["text"]
        ws = [{"name": "OpenAI", "llm": writer({1: MORE_KW}, "openai"), "judge": lambda p: None},
              {"name": "Gemini", "llm": writer({1: MORE_KW}, "gemini"), "judge": lambda p: judge("openai", [], ok=False)}]
        res = run(c, kws, ws)
        self.assertEqual(res["changed"], 0)
        whys = sorted(w for r in res["rejections"] for w in r["why"])
        self.assertEqual(whys, ["entailment_failed", "no_independent_judge"])
        g, ei, bi, _ = items[0]
        self.assertEqual(c["doc"][g][ei]["bullets"][bi]["text"], before)

    def test_a_fallback_that_answered_for_openai_is_not_judged_by_its_own_family(self):
        from jarvis.resume import llm_adapters as LA
        os.environ.update({"OPENAI_API_KEY": "sk-test", "GOOGLE_API_KEY": "g-test"})
        try:
            ws = LA.writers()
            self.assertEqual([w["name"] for w in ws], ["OpenAI", "Gemini"])
            self.assertTrue(ws[0]["judge"]("openai").provider.startswith("gemini"))  # Gemini (then DeepSeek) judges OpenAI drafts
            self.assertTrue(ws[0]["judge"]("gemini").provider.startswith("openai"))     # Gemini answered as fallback -> OpenAI judges
            self.assertTrue(ws[1]["judge"]("gemini").provider.startswith("openai"))
            self.assertEqual([s["name"] for s in LA.scorers()], ["NVIDIA", "Groq"])
        finally:
            os.environ.pop("OPENAI_API_KEY"), os.environ.pop("GOOGLE_API_KEY")


class TeamWording(unittest.TestCase):
    def test_team_credit_cannot_become_solo_credit(self):
        from jarvis.resume.tailor import TEAM, _screen
        self.assertTrue(TEAM.search("With the project team, wrote functional documents"))
        self.assertTrue(TEAM.search("Co-developed a routing app"))
        self.assertFalse(TEAM.search("Served 12 dashboards for three business teams"))
        doc = {"experience": [{"id": "x", "bullets": [{"text": "With the project team, wrote functional documents for each requirement and its risks."}]}]}
        items = [("experience", 0, 0, doc["experience"][0]["bullets"][0])]
        raw = json.dumps({"bullets": [{"n": 1, "text": "Prepared functional documents explaining each requirement and assessing its risks."}]})
        passed, rejected = _screen(raw, items, doc, {"x": {}}, DEMO, {})
        self.assertEqual(passed, [])
        self.assertEqual(rejected[0]["why"], ["team_wording_dropped"])


class Tense(unittest.TestCase):
    def test_tense_is_kept(self):
        from jarvis.resume.tailor import _tense
        self.assertEqual(_tense("Handed finalized specifications to developers"), "past")
        self.assertEqual(_tense("With the project team, wrote functional documents"), "past")
        self.assertEqual(_tense("Built Python services"), "past")
        self.assertEqual(_tense("Audit floor plans in the facilities database"), "present")
        self.assertEqual(_tense("Test each developer build"), "present")


class Scorers(unittest.TestCase):
    def scorer(self, name, reply=None, exc=None):
        async def llm(_messages):
            if exc:
                raise exc
            return reply
        return {"name": name, "model": name.lower() + "-m", "llm": llm}

    def test_side_by_side_never_averaged_and_disagreement_flagged(self):
        ai = asyncio.run(review("resume", JD, [self.scorer("NVIDIA", '{"score": 85, "reason": "clear", "fix": "x"}'),
                                               self.scorer("Groq", '{"score": 60, "reason": "vague", "fix": "y"}')]))
        self.assertEqual([r["score"] for r in ai["reviews"]], [85, 60])
        self.assertTrue(ai["disagreement"])
        self.assertEqual(ai["spread"], 25)
        self.assertNotIn("mean", json.dumps(ai))

    def test_unavailable_is_reported_not_substituted(self):
        ai = asyncio.run(review("resume", JD, [self.scorer("NVIDIA", exc=RuntimeError("Error code: 429 - rate limit")),
                                               self.scorer("Groq", '{"score": 77, "reason": "ok"}')]))
        self.assertEqual(ai["reviews"][0], {"reviewer": "NVIDIA", "model": "nvidia-m", "status": "unavailable", "why": "rate limit reached"})
        self.assertEqual(len(ai["reviews"]), 2)
        self.assertIsNone(ai["spread"])
        self.assertFalse(ai["disagreement"])

    def test_report_gets_writers_and_reviews(self):
        from docx import Document
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.docx"
            Document().save(str(p))
            ai = {"reviews": [{"reviewer": "NVIDIA", "model": "m", "status": "ok", "score": 81, "reason": "Strong evidence.", "fix": ""},
                              {"reviewer": "Groq", "model": "q", "status": "unavailable", "why": "timed out"}], "disagreement": False}
            add_to_report(p, ai, {"writers": [{"name": "OpenAI", "chosen": 5, "passed_checks": 7, "proposed": 12, "model": "gpt", "error": None},
                                              {"name": "Gemini", "chosen": 3, "passed_checks": 6, "proposed": 12, "model": "gem", "error": None}]})
            text = "\n".join(x.text for x in Document(str(p)).paragraphs)
        self.assertIn("OpenAI: 5 bullets used", text)
        self.assertIn("NVIDIA (m): 81 / 100", text)
        self.assertIn("Groq (q): unavailable - timed out. No other model was substituted.", text)


class OpenAIDirect(unittest.TestCase):
    def test_openai_direct_call_uses_completion_tokens_and_no_temperature(self):
        from jarvis.llm import router
        from jarvis.resume.llm_adapters import direct_llm
        seen = {}

        class C:
            class chat:
                class completions:
                    @staticmethod
                    async def create(**kw):
                        seen.update(kw)
                        return type("R", (), {"choices": [type("Ch", (), {"message": type("M", (), {"content": "{}"})()})()]})()
        orig = router._client
        router._client = lambda p: C
        os.environ["OPENAI_API_KEY"] = "sk-test"
        try:
            asyncio.run(direct_llm("openai", "gpt-6-luna", max_tokens=100)("hi"))
        finally:
            router._client = orig
            os.environ.pop("OPENAI_API_KEY")
        self.assertNotIn("max_tokens", seen)
        self.assertNotIn("temperature", seen)
        self.assertEqual(seen["max_completion_tokens"], 2100)
        self.assertEqual(seen["reasoning_effort"], "low")


if __name__ == "__main__":
    unittest.main()
