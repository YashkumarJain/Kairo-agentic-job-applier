"""Regression tests for the 2026-10-27 live test of the deployed app: a follow-up reuses the earlier posting, current-events
questions use Tavily's news index, and independent resume scorers appear as routing decisions. No network."""
import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis.graph as G  # noqa: E402
from jarvis.llm import router  # noqa: E402
from tests.test_planner_offline import _ORIG, fake_complete, fake_stream  # noqa: E402

JD = ("Software Engineer Intern\nMinimum Qualifications\nCurrently enrolled in a Bachelors or Masters program in computer "
      "science\nExperience with Python, C++ and distributed systems\nResponsibilities\nBuild production code. " * 3)


def tearDownModule():
    router.complete, router.stream, G.mcp_call = _ORIG


class FollowUp(unittest.TestCase):
    def test_follow_up_reuses_the_url_from_the_earlier_turn(self):
        seen = []

        async def mcp(server, tool, args, agent, trace, timeout=60):
            seen.append((tool, args))
            trace.append({"type": "mcp_tool_call", "agent": agent, "server": server, "tool": tool, "status": "ok"})
            if tool == "tavily_extract":
                return {"results": [{"raw_content": JD}]}
            if tool == "analyze_job":
                return {"eligibility": {"status": "eligible", "findings": []}, "keywords": [{"skill": "python"}]}
            return {}
        router.complete, router.stream, G.mcp_call = fake_complete({"plan": {"in_scope": True, "agents": ["job_analysis"]}}), fake_stream, mcp
        hist = [{"role": "user", "content": "Analyze this job: https://www.metacareers.com/jobs/1952991802037374"},
                {"role": "assistant", "content": "Eligible, 81% match."}]

        async def go():
            final = {}
            async for mode, chunk in G.run_stream({"query": "Does it sponsor visas?", "history": hist}):
                if mode == "final":
                    final = chunk
            return final
        final = asyncio.run(go())
        self.assertEqual(final["results"]["job_analysis"]["status"], "ok")
        self.assertIn(("tavily_extract", {"urls": ["https://www.metacareers.com/jobs/1952991802037374"]}), seen)
        self.assertTrue(any(e.get("type") == "context" for e in final["trace"]))


class News(unittest.TestCase):
    def test_current_events_use_the_news_index(self):
        self.assertEqual(G.news_args("latest news this week about NVIDIA layoffs"), {"topic": "news", "time_range": "week"})
        self.assertEqual(G.news_args("Is Google hiring today?"), {"topic": "news", "time_range": "day"})
        self.assertEqual(G.news_args("what does the playbook say about CPT"), {})


class Escalation(unittest.TestCase):
    def test_refusal_from_the_fast_planner_is_rechecked_by_openai(self):
        from jarvis import planner as P
        calls = []

        async def complete(task, messages, **kw):
            calls.append(task)
            route = {"task": task, "provider": "groq" if task == "supervise" else "openai", "provider_name": "x", "model": "m",
                     "why": "w", "fallback_from": [], "prompt_chars": 1, "is_fallback": False, "primary": "x"}
            text = '{"in_scope": false, "agents": [], "reason": "x"}' if task == "supervise" else \
                '{"in_scope": true, "agents": ["knowledge"], "reason": "interview prep is in scope"}'
            return {"text": text, "route": route, "usage": None, "error": None}
        router.complete = complete
        p = asyncio.run(P.make_plan("how do i prepare for a software engineering interview"))
        self.assertEqual(calls, ["supervise", "plan_check"])    # a fallback (non-OpenAI) planner refused -> re-check
        self.assertTrue(p["plan"]["in_scope"])
        self.assertEqual([r["provider"] for r in p["routes"]], ["groq", "openai"])

    def test_routes_supervisor_openai_quick_steps_groq(self):
        self.assertEqual([p for p, _ in router.choose("supervise", 500)["candidates"]][:2], ["openai", "groq"])
        self.assertEqual([p for p, _ in router.choose("plan", 500)["candidates"]][:2], ["groq", "openai"])

    def test_follow_up_about_an_analyzed_posting_runs_job_analysis(self):
        from jarvis import planner as P

        async def complete(task, messages, **kw):
            route = {"task": task, "provider": "openai", "provider_name": "OpenAI", "model": "m", "why": "w",
                     "fallback_from": [], "prompt_chars": 1, "is_fallback": False, "primary": "openai"}
            return {"text": '{"in_scope": true, "agents": ["knowledge"], "reason": "x"}', "route": route, "usage": None, "error": None}
        router.complete = complete
        hist = [{"role": "user", "content": "Analyze this job: https://www.metacareers.com/jobs/1952991802037374"},
                {"role": "assistant", "content": "Eligible."}]
        p = asyncio.run(P.make_plan("is that role remote?", hist))
        self.assertIn("job_analysis", p["plan"]["agents"])
        p = asyncio.run(P.make_plan("what skills do data engineers need?", hist))      # not a reference back
        self.assertNotIn("job_analysis", p["plan"]["agents"])


if __name__ == "__main__":
    unittest.main()
