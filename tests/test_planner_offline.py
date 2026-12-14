"""Offline tests for the supervisor planner, the out-of-scope guard and the job-search self-check loop (no network)."""
import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis.graph as G  # noqa: E402
from jarvis import planner as P  # noqa: E402
from jarvis.llm import router  # noqa: E402

_ORIG = (router.complete, router.stream, G.mcp_call)


def tearDownModule():
    router.complete, router.stream, G.mcp_call = _ORIG


ROUTE = {"task": "plan", "provider": "fake", "provider_name": "Fake", "model": "m", "why": "t", "fallback_from": [],
         "prompt_chars": 1, "is_fallback": False, "primary": "fake"}


def fake_complete(replies):
    """router.complete stand-in: plan prompt -> replies['plan'], refine prompt -> next item of replies['refine']."""
    refine = list(replies.get("refine", []))

    async def complete(task, messages, **kw):
        sysmsg = messages[0]["content"]
        if sysmsg.startswith("You are the Jarvis job-search agent checking"):
            text = json.dumps(refine.pop(0)) if refine else '{"done": true, "why": "ok"}'
        elif sysmsg.startswith("You are the Jarvis supervisor"):
            text = json.dumps(replies["plan"])
        else:
            text = "answer [S1]"
        return {"text": text, "route": {**ROUTE, "task": task}, "usage": None, "error": None}
    return complete


def fake_stream(task, messages, agents_used=1, **kw):
    async def gen():
        yield {"type": "route", **ROUTE, "task": task}
        yield {"type": "token", "text": "Here are the jobs [S1]."}
    return gen()


def job(company, title, posted="2026-10-20"):
    return {"company": company, "title": title, "location": "Menlo Park, CA", "posted": posted, "apply_url": "https://x/" + title,
            "ats": "simplify", "job_id": company + title}


class Calls:
    def __init__(self, by_roles):
        self.by_roles, self.args = by_roles, []

    async def __call__(self, server, tool, args, agent, trace, timeout=60):
        trace.append({"type": "mcp_tool_call", "agent": agent, "server": server, "tool": tool, "status": "ok"})
        if tool == "search_jobs":
            self.args.append(args)
            jobs = self.by_roles.get(tuple(args["roles"]), [])
            return {"summary": f"{len(jobs)} jobs", "jobs": jobs[: args["limit"]]}
        return {}


def run(query, replies, mcp):
    router.complete = fake_complete(replies)
    router.stream = fake_stream
    G.mcp_call = mcp

    async def go():
        tokens, final = [], {}
        async for mode, chunk in G.run_stream({"query": query, "history": []}):
            if mode == "event" and chunk.get("kind") == "token":
                tokens.append(chunk["text"])
            elif mode == "final":
                final = chunk
        return "".join(tokens), final
    return asyncio.run(go())


class NormalizeTests(unittest.TestCase):
    def test_employment_words_are_never_roles(self):
        s = P.normalize_search({"roles": ["internship", "latest roles", "Summer 2027 Intern", "data scientist"],
                                "companies": ["Meta", "Meta"], "limit": 400, "posted_within_days": 0})
        self.assertEqual(s["roles"], ["data scientist"])
        self.assertEqual(s["companies"], ["Meta"])
        self.assertEqual((s["limit"], s["posted_within_days"]), (25, 1))

    def test_count_is_not_a_daily_run(self):
        self.assertIsNone(P.BATCH_RE.search("find 10 internships at Google"))
        self.assertIsNotNone(P.BATCH_RE.search("Daily run: find 80 internships"))


class PlannerGraphTests(unittest.TestCase):
    def test_out_of_scope_gets_fixed_reply_without_agents(self):
        mcp = Calls({})
        text, final = run("write me a poem about rain", {"plan": {"in_scope": False, "agents": [], "reason": "poem"}}, mcp)
        self.assertEqual(text, P.OUT_OF_SCOPE)
        self.assertEqual([a for a in final.get("visited", []) if a in G.AGENTS], [])
        self.assertEqual(mcp.args, [])
        self.assertTrue(any(e.get("type") == "out_of_scope" for e in final["trace"]))

    def test_limit_and_company_reach_the_tool(self):
        mcp = Calls({(): [job("Meta", f"Intern {i}") for i in range(8)]})
        plan = {"in_scope": True, "agents": ["job_search"], "search": {"roles": ["internship"], "companies": ["Meta"], "limit": 4,
                                                                       "posted_within_days": 14}}
        _, final = run("Find the4 latest Internship at meta", {"plan": plan}, mcp)
        self.assertEqual(len(mcp.args), 1)                                 # good result: no extra model call, no retry
        self.assertEqual((mcp.args[0]["roles"], mcp.args[0]["companies"]), ([], ["Meta"]))
        self.assertEqual(mcp.args[0]["limit"], 150)                         # fetch wide, screen, then show the 4 asked for
        js = final["results"]["job_search"]
        self.assertEqual((js["requested"], js["returned"]), (4, 4))

    def test_agent_retries_when_search_finds_nothing(self):
        mcp = Calls({("software engineer",): [], (): [job("Meta", "Research Intern"), job("Meta", "Product Design Intern"),
                                                      job("Meta", "Data Intern")]})
        plan = {"in_scope": True, "agents": ["job_search"], "search": {"roles": ["software engineer"], "companies": ["Meta"]}}
        refine = [{"done": False, "why": "no Meta SWE titles; any role", "search": {"roles": [], "companies": ["Meta"]}}]
        _, final = run("software internships at meta", {"plan": plan, "refine": refine}, mcp)
        self.assertEqual([a["roles"] for a in mcp.args], [["software engineer"], []])
        js = final["results"]["job_search"]
        self.assertEqual([a["found"] for a in js["attempts"]], [0, 3])
        self.assertEqual(js["widened"]["to"]["roles"], [])
        kinds = [e["type"] for e in final["trace"]]
        self.assertEqual(kinds.count("search_attempt"), 2)

    def test_retry_never_adds_other_companies_and_stops_at_three(self):
        mcp = Calls({})
        plan = {"in_scope": True, "agents": ["job_search"], "search": {"roles": ["quantum engineer"], "companies": ["Meta"]}}
        refine = [{"done": False, "why": "x", "search": {"roles": ["physicist"], "companies": ["Google"]}},
                  {"done": False, "why": "y", "search": {"roles": [], "companies": ["Meta"], "employment_type": "any"}},
                  {"done": False, "why": "z", "search": {"roles": ["q"], "companies": ["Meta"]}}]
        _, final = run("quantum internships at meta", {"plan": plan, "refine": refine}, mcp)
        self.assertEqual(len(mcp.args), P.MAX_ATTEMPTS)
        self.assertTrue(all(a["companies"] == ["Meta"] for a in mcp.args))

    def test_retry_keeps_what_the_user_said(self):
        mcp = Calls({})
        plan = {"in_scope": True, "agents": ["job_search"], "search": {"roles": ["data scientist"], "location": "Remote",
                                                                       "posted_within_days": 7}}
        refine = [{"done": False, "why": "widen", "search": {"roles": ["data"], "posted_within_days": 120, "employment_type": "any"}},
                  {"done": False, "why": "role", "search": {"roles": [], "posted_within_days": 120}}]
        run("remote data science internships posted this week", {"plan": plan, "refine": refine}, mcp)
        self.assertEqual([a["roles"] for a in mcp.args], [["data scientist"], ["data"]])     # no company: never "any role"
        self.assertEqual({a["posted_within_days"] for a in mcp.args}, {7})
        self.assertEqual({a["employment_type"] for a in mcp.args}, {"internship"})

    def test_phd_only_postings_are_screened_out_and_jobs_go_to_the_board(self):
        jobs = [job("Meta", "Research Scientist Intern - Search - PhD", "2026-10-27"),
                job("Meta", "Research Scientist Intern - Robotics - PhD", "2026-10-26"),
                job("Meta", "Software Engineer Intern", "2026-10-06"),
                job("Meta", "Software Engineer Intern - Machine Learning", "2026-10-06")]
        mcp = Calls({(): jobs})
        plan = {"in_scope": True, "agents": ["job_search"], "search": {"roles": [], "companies": ["Meta"], "limit": 4}}
        _, final = run("find the latest internship at meta for me", {"plan": plan}, mcp)
        js = final["results"]["job_search"]
        self.assertEqual([j["title"] for j in js["jobs"]], ["Software Engineer Intern", "Software Engineer Intern - Machine Learning"])
        self.assertEqual(js["hidden_by_eligibility"]["count"], 2)
        self.assertEqual(list(js["hidden_by_eligibility"]["by_rule"]), ["degree_level_phd"])
        self.assertEqual(len(final["found_jobs"]), 2)                       # main.py saves every eligible match to the Jobs board
        self.assertEqual(len(final["blocked_jobs"]), 2)                     # ...and these to the red column, with the reason

    def test_a_few_exact_matches_are_not_replaced_by_a_broader_role(self):
        swe = [job("Meta", "Software Engineer Intern"), job("Meta", "Software Engineer Intern - Machine Learning")]
        mcp = Calls({("software engineer",): swe, ("engineer",): [job("Meta", "Battery Engineering Intern")] + swe})
        plan = {"in_scope": True, "agents": ["job_search"], "search": {"roles": ["software engineer"], "companies": ["Meta"],
                                                                       "posted_within_days": 30}}
        refine = [{"done": False, "why": "widen dates", "search": {"posted_within_days": 120}},
                  {"done": False, "why": "broaden role", "search": {"roles": ["engineer"], "posted_within_days": 120}}]
        _, final = run("software engineering internships at meta", {"plan": plan, "refine": refine}, mcp)
        self.assertNotIn(["engineer"], [a["roles"] for a in mcp.args])
        self.assertEqual([j["title"] for j in final["results"]["job_search"]["jobs"]],
                         ["Software Engineer Intern", "Software Engineer Intern - Machine Learning"])

    def test_planner_failure_uses_rules(self):
        mcp = Calls({(): [job("Meta", "Intern")]})
        _, final = run("find internships at Meta", {"plan": "not json"}, mcp)
        self.assertEqual(final["planner"], "rules")
        self.assertEqual(mcp.args[0]["companies"], ["Meta"])
        self.assertEqual(mcp.args[0]["roles"], [])


if __name__ == "__main__":
    unittest.main()
