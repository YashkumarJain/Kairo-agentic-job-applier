"""Offline tests for the A2 orchestration: routing decisions, supervisor plans, failure isolation, SSE shape.
LLM providers and MCP servers are replaced by fakes; no network, no keys."""
import asyncio
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis.graph as G  # noqa: E402
from jarvis.llm import router  # noqa: E402


def fake_stream_factory(plan_json):
    async def stream(task, messages, agents_used=1, **kw):
        text = plan_json if task in ("plan", "supervise") else f"answer via {task} [S1]"
        yield {"type": "route", "task": task, "provider": "fake", "provider_name": "Fake", "model": "m", "why": "test",
               "fallback_from": [], "prompt_chars": 1}
        for part in (text[: len(text) // 2], text[len(text) // 2:]):
            yield {"type": "token", "text": part}
        yield {"type": "usage", "provider": "fake", "model": "m", "tokens_in": 10, "tokens_out": 5, "ttft_s": 0.1, "total_s": 0.2, "usd": 0}
    return stream


CHUNK = {"chunk_id": "posting:x#c0", "score": 0.8, "text": "Acme | ML Intern | NY\nPyTorch required.", "title": "ML Intern",
         "company": "Acme", "url": "https://x", "kind": "job_posting", "source": "posting:x"}


async def fake_mcp(server, tool, args, agent, trace, timeout=60):
    trace.append({"type": "mcp_tool_call", "agent": agent, "server": server, "tool": tool, "status": "ok", "elapsed_s": 0})
    if tool == "knowledge_search":
        return {"chunks": [CHUNK]}
    if tool == "search_jobs":
        raise RuntimeError("job boards unreachable")      # simulate a worker failure
    if tool == "analyze_job":
        return {"keywords": [{"skill": "PyTorch"}], "eligibility": {"status": "eligible", "findings": []}}
    if tool == "tavily_search":
        return {"results": [{"title": "news", "url": "https://n", "content": "hiring news"}]}
    return {}


def run(query, plan_json):
    router.stream = fake_stream_factory(plan_json)
    G.mcp_call = fake_mcp

    async def go():
        tokens, final = [], {}
        async for mode, chunk in G.run_stream({"query": query, "history": []}):
            if mode == "event" and chunk.get("kind") == "token":
                tokens.append(chunk["text"])
            elif mode == "final":
                final = chunk
        return "".join(tokens), final
    return asyncio.run(go())


class RouterTests(unittest.TestCase):
    def test_openai_is_default_and_fallbacks_keep_their_order(self):
        os.environ.pop("LLM_FALLBACK", None)
        c = lambda *a, **k: router.choose(*a, **k)["candidates"]  # noqa: E731
        self.assertEqual(c("plan", 500)[0][0], "groq")                    # quick structured steps: Groq (cost + latency)
        self.assertEqual(c("plan", 500)[1][0], "openai")                  # first fallback: strongest planner (58/58)
        self.assertEqual(c("grounded", 9000)[0][0], "openai")             # the answer the user reads: OpenAI (capability)
        self.assertEqual(c("live", 900)[0][0], "openai")                  # job-analysis brief: OpenAI
        self.assertEqual(c("grounded", 9000)[1][0], "groq")
        self.assertEqual(c("grounded", 300_000)[1][0], "gemini")          # very long -> 1M context fallback first
        self.assertEqual(c("review", 900)[0][0], "gemini")                # independent reviewer stays Gemini
        self.assertEqual(c("reason", 9000, agents_used=2)[1][0], "nvidia")
        short = router.choose("reason", 800, agents_used=1)
        self.assertEqual(short["candidates"][1][0], "groq")              # downgraded fallback for cost
        self.assertIn("fallback", router.choose("grounded", 1)["why"])
        self.assertIn("cost", router.choose("plan", 1)["why"])

    def test_fallback_off_means_openai_only(self):
        os.environ["LLM_FALLBACK"] = "off"
        try:
            self.assertEqual([p for p, _ in router.choose("reason", 9000, agents_used=2)["candidates"]], ["openai"])
            self.assertEqual(router.choose("review", 900)["candidates"][0][0], "gemini")
        finally:
            os.environ.pop("LLM_FALLBACK", None)

    def test_openai_model_is_configurable(self):
        os.environ["OPENAI_MODEL"] = "gpt-6-sol"
        try:
            self.assertEqual(router.choose("grounded", 10)["candidates"][0], ("openai", "gpt-6-sol"))
        finally:
            os.environ.pop("OPENAI_MODEL", None)


class GraphTests(unittest.TestCase):
    def setUp(self):
        self._stream, self._mcp = router.stream, G.mcp_call

    def tearDown(self):
        router.stream, G.mcp_call = self._stream, self._mcp

    def test_rag_path_with_citations(self):
        text, final = run("What do ML intern postings require?",
                          '{"agents": ["knowledge"], "reason": "kb question", "needs_live": false, "search": {}}')
        self.assertEqual(final["visited"], ["knowledge"])
        self.assertTrue(final["citations"] and final["citations"][0]["ref"] == "S1")
        self.assertIn("grounded", text)                                  # writer routed to the grounded task
        types = {e["type"] for e in final["trace"]}
        self.assertTrue({"agent_route", "llm_route", "mcp_tool_call", "rag_retrieval"} <= types)

    def test_worker_failure_does_not_crash(self):
        text, final = run("find ML internships and analyze the top one",
                          '{"agents": ["job_search", "job_analysis"], "reason": "search then analyze", "needs_live": false,'
                          ' "search": {"roles": ["ml engineer"]}}')
        self.assertEqual(final["visited"], ["job_search", "job_analysis"])
        self.assertEqual(len(final["errors"]), 2)                        # search failed; analysis had no posting
        self.assertTrue(text)                                            # writer still answered

    def test_bad_planner_output_falls_back_to_rules(self):
        _, final = run("How does ATS keyword matching work?", "not json at all")
        self.assertEqual(final["planner"], "rules")
        self.assertEqual(final["visited"], ["knowledge"])

    def test_inputs_parsing(self):
        jd = "Job:\n" + "We need Python and SQL. Responsibilities include building APIs. " * 10
        rs = "Resume:\n" + "Built Python APIs with PostgreSQL for five clients. " * 10
        p = G.parse_inputs(rs + "\n" + jd)
        self.assertIn("resume_text", p)
        self.assertIn("job_text", p)
        self.assertEqual(G.rule_plan("x", p)["agents"], ["job_analysis", "resume"])


if __name__ == "__main__":
    unittest.main()
