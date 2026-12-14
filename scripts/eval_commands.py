"""Command-understanding eval: real user phrasings (typos included) through the real supervisor planner.

    python scripts/eval_commands.py              # planner only (one model call per case)
    python scripts/eval_commands.py --live 6 [--live-skip 6]  # also run the job-search agent (live job boards + self-check loop)
                                                 # on the first 6 search cases and check that jobs come back
Reads API keys from .env (never printed). Writes data/eval_commands.json."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from jarvis import planner as P  # noqa: E402

S, K, A, R = ["job_search"], ["knowledge"], ["job_analysis"], ["resume"]
JD = ("\nJob description:\nSoftware Engineer Intern, Summer 2027 - Acme Robotics (Pittsburgh, PA)\nResponsibilities: build "
      "perception pipelines in Python and C++, write ROS2 nodes, ship tests. Qualifications: pursuing a BS/MS in CS, "
      "experience with PyTorch, Linux and Git. Must be authorized to work in the U.S. without sponsorship now or in the future. "
      "We offer housing and a 12-week program.")

# expect keys: agents (exact list) | first (first agent) | in_scope | roles ([] = must be empty; list of words = each must
# appear in some role) | companies (exact, case-insensitive) | etype | loc (substring) | days (lo, hi) | limit | batch
CASES = [
    ("Find the4 latest Internship at meta", {"agents": S, "roles": [], "companies": ["Meta"], "etype": "internship", "limit": 4, "days": (28, 31)}),
    ("internships at meta", {"agents": S, "roles": [], "companies": ["Meta"]}),
    ("any openings at gogle for interns?", {"first": "job_search", "roles": [], "companies": ["Google"], "etype": "internship"}),
    ("show me software engineering internships", {"agents": S, "roles": ["software"], "companies": []}),
    ("find me 5 ML internships in new york", {"agents": S, "roles": ["machine learning"], "loc": "new york", "limit": 5}),
    ("remote data science internships posted this week", {"agents": S, "roles": ["data"], "loc": "remote", "days": (5, 8)}),
    ("new grad SWE roles at Nvidia or AMD", {"agents": S, "roles": ["software"], "companies": ["NVIDIA", "AMD"], "etype": "full-time"}),
    ("full time machine lerning engineer jobs in california", {"agents": S, "roles": ["machine learning"], "etype": "full-time", "loc": "california"}),
    ("latest internships", {"agents": S, "roles": [], "days": (28, 31)}),
    ("any intern roles posted today?", {"agents": S, "roles": [], "days": (1, 2)}),
    ("Find 10 internships at Google", {"agents": S, "companies": ["Google"], "limit": 10, "batch": False}),
    ("forward deployed engineer internships", {"agents": S, "roles": ["forward deployed"]}),
    ("backend internships at stripe and airbnb", {"agents": S, "roles": ["backend"], "companies": ["Stripe", "Airbnb"]}),
    ("is apple hiring summer 2027 interns", {"first": "job_search", "roles": [], "companies": ["Apple"]}),
    ("quant internships at jane street", {"agents": S, "roles": ["quant"], "companies": ["Jane Street"]}),
    ("give me a few product manager internships", {"agents": S, "roles": ["product"], "limit": 5}),
    ("data engineer co-op in seattle", {"agents": S, "roles": ["data engineer"], "loc": "seattle", "etype": "internship"}),
    ("show internships and full-time roles at microsoft", {"agents": S, "companies": ["Microsoft"], "etype": "any"}),
    ("Find internships at OpenAI posted in the last 3 days", {"agents": S, "roles": [], "companies": ["OpenAI"], "days": (3, 3)}),
    ("search for AI research intern positions this month", {"agents": S, "roles": ["research"], "days": (28, 31)}),
    ("find internships at amazon and check if they sponsor visas", {"first": "job_search", "companies": ["Amazon"]}),
    ("Daily run: find 80 internships I am eligible for and build tailored resumes for the top 10.", {"agents": S, "batch": True}),
    ("prepare applications for 40 jobs with 5 resumes", {"agents": S, "batch": True}),
    ("Which companies in the knowledge base ask for PyTorch and mention visa sponsorship?", {"agents": K}),
    ("how does ATS keyword matching treat abbreviations like NLP?", {"agents": K}),
    ("Does Stripe sponsor visas for interns?", {"first": "knowledge"}),
    ("what is the latest news about tech internship hiring this week", {"agents": K}),
    ("what should a resume for an ML internship include", {"first": "knowledge"}),
    ("hi", {"agents": K, "in_scope": True}),
    ("what can you do?", {"agents": K, "in_scope": True}),
    ("how do i prepare for a software engineering interview", {"in_scope": True}),
    ("what does this posting require? https://jobs.lever.co/acme/123", {"agents": A}),
    ("analyze this " + JD, {"agents": A}),
    ("Am I eligible for this job? " + JD, {"agents": A}),
    ("whats the weather in LA tomorrow", {"in_scope": False}),
    ("write me a poem about rain", {"in_scope": False}),
    ("who won the world cup in 2022", {"in_scope": False}),
    ("solve x^2 - 5x + 6 = 0", {"in_scope": False}),
    ("recommend a good pizza place near USC", {"in_scope": False}),
    ("fix this python bug: print(1/0)", {"in_scope": False}),
    ("find intrnships at metta", {"agents": S, "companies": ["Meta"], "roles": []}),
    ("sofware enginer intership linkedin", {"agents": S, "roles": ["software"], "companies": ["LinkedIn"]}),
]
RESUME = ("\nResume:\nAlex Rivera - MS Computer Science, USC (GPA 3.8). Projects: built a retrieval-augmented chatbot in Python "
          "with FastAPI and PyTorch; trained a YOLO detector for robot grasping; wrote ROS2 nodes in C++ for a lab rover. "
          "Experience: software engineering intern at a fintech startup building REST APIs, CI on GitHub Actions, Docker.")
# HELD OUT: none of these phrasings or companies appear in the planner prompt's examples
HELD_OUT = [
    ("yo can u pull up whatever internships tesla has rn", {"agents": S, "roles": [], "companies": ["Tesla"]}),
    ("I want to work at Databricks next summer, anything open?", {"first": "job_search", "companies": ["Databricks"], "roles": []}),
    ("list 3 newest AI internships", {"agents": S, "roles": ["ai"], "limit": 3, "days": (28, 31)}),
    ("frontend dev internship austin tx", {"agents": S, "roles": ["front"], "loc": "austin"}),
    ("entry-level data analyst positions", {"agents": S, "roles": ["data analyst"], "etype": "full-time"}),
    ("SWE intern openings at Two Sigma or Citadel", {"agents": S, "roles": ["software"], "companies": ["Two Sigma", "Citadel"]}),
    ("cybersecurity internships posted in the past 2 weeks", {"agents": S, "roles": ["security"], "days": (14, 14)}),
    ("jobs at netflix", {"agents": S, "roles": [], "companies": ["Netflix"]}),
    ("Which postings in your database mention Kubernetes?", {"agents": K}),
    ("what's a typical salary for a SWE intern in the bay area", {"in_scope": True, "first": "knowledge"}),
    ("can international students on F-1 apply to Palantir internships", {"in_scope": True}),
    ("write a cover letter for a Google SWE internship", {"in_scope": True}),
    ("Score my resume against this job" + RESUME + JD, {"agents": ["job_analysis", "resume"]}),
    ("tell me a joke", {"in_scope": False}),
    ("translate hello into spanish", {"in_scope": False}),
    ("book me a flight to SF", {"in_scope": False}),
]


def check(plan: dict, exp: dict) -> list[str]:
    bad = []
    s = plan.get("search") or {}
    ag = plan.get("agents") or []
    if "in_scope" in exp and plan.get("in_scope", True) != exp["in_scope"]:
        bad.append(f"in_scope={plan.get('in_scope')}")
    if exp.get("in_scope") is False:
        return bad
    if not plan.get("in_scope", True):
        return ["marked out of scope"]
    if "agents" in exp and ag != exp["agents"]:
        bad.append(f"agents={ag}")
    if "first" in exp and (not ag or ag[0] != exp["first"]):
        bad.append(f"agents={ag}")
    if "job_search" not in ag:
        return bad
    if "roles" in exp:
        roles = " | ".join(s.get("roles") or []).lower()
        if exp["roles"] == [] and s.get("roles"):
            bad.append(f"roles={s.get('roles')}")
        alias = {"machine learning": ["ml", "ai", "artificial intelligence"], "ai": ["artificial intelligence", "machine learning", "ml"],
                 "software": ["swe"], "front": ["front-end"], "security": ["cyber"]}
        for w in exp["roles"]:
            if not any(x in roles for x in [w] + alias.get(w, [])):
                bad.append(f"roles={s.get('roles')}")
    if "companies" in exp and sorted(c.lower() for c in s.get("companies") or []) != sorted(c.lower() for c in exp["companies"]):
        bad.append(f"companies={s.get('companies')}")
    if "etype" in exp and s.get("employment_type") != exp["etype"]:
        bad.append(f"employment_type={s.get('employment_type')}")
    if "loc" in exp and exp["loc"] not in (s.get("location") or "").lower():
        bad.append(f"location={s.get('location')}")
    if "days" in exp and not exp["days"][0] <= s.get("posted_within_days", 0) <= exp["days"][1]:
        bad.append(f"posted_within_days={s.get('posted_within_days')}")
    if "limit" in exp and s.get("limit") != exp["limit"]:
        bad.append(f"limit={s.get('limit')}")
    if "batch" in exp and bool(s.get("batch")) != exp["batch"]:
        bad.append(f"batch={s.get('batch')}")
    return bad


async def live(query: str, search: dict) -> dict:
    from jarvis.discovery.jobsearch import search_jobs

    async def run(args):
        return await asyncio.to_thread(search_jobs, **args)
    t0 = time.perf_counter()
    r = await P.search_with_refine(query, search, run)
    return {"found": len(r["result"].get("jobs") or []), "attempts": [{k: a.get(k) for k in ("n", "args", "found", "decision", "why")}
                                                                       for a in r["attempts"]],
            "top": [f"{j['company']} | {j['title']} | {j.get('posted')}" for j in (r["result"].get("jobs") or [])[:4]],
            "elapsed_s": round(time.perf_counter() - t0, 1)}


async def main(n_live: int, only: str | None, skip: int = 0, reuse: bool = False):
    if reuse:      # live search only, on the plans saved by the last planner run
        rows = json.loads((ROOT / "data/eval_commands.json").read_text(encoding="utf-8"))["cases"]
        for r in [r for r in rows if r["plan"]["agents"] == ["job_search"] and not r["plan"]["search"]["batch"]][skip:skip + n_live]:
            out = await live(r["query"], r["plan"]["search"])
            with (ROOT / "data/eval_live.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M"), "query": r["query"], **out}) + "\n")
            print(f"LIVE {'OK  ' if out['found'] else 'NONE'} {r['query'][:55]}: {out['found']} jobs, "
                  f"{len(out['attempts'])} attempt(s), {out['elapsed_s']}s  {out['top'][:2]}", flush=True)
        return
    rows, passed = [], 0
    for q, exp, held in [(q, e, False) for q, e in CASES] + [(q, e, True) for q, e in HELD_OUT]:
        if only and only.lower() not in q.lower():
            continue
        t0 = time.perf_counter()
        p = await P.make_plan(q)
        bad = check(p["plan"], exp) + ([f"planner={p['planner']}"] if p["planner"] != "llm" else [])
        rt = p.get("route") or {}
        rows.append({"query": q[:90], "held_out": held, "ok": not bad, "problems": bad, "planner": p["planner"], "provider": rt.get("provider"),
                     "model": rt.get("model"), "is_fallback": rt.get("is_fallback"), "s": round(time.perf_counter() - t0, 2),
                     "plan": {"in_scope": p["plan"].get("in_scope"), "agents": p["plan"].get("agents"),
                              "search": {k: p["plan"]["search"].get(k) for k in ("roles", "companies", "employment_type", "location",
                                                                                 "posted_within_days", "limit", "batch")}}})
        passed += not bad
        print(("PASS " if not bad else "FAIL ") + ("[held-out] " if held else "") + q[:70].replace("\n", " ") + ("" if not bad else "  -> " + "; ".join(bad)), flush=True)
    total = len(rows)
    ho = [r for r in rows if r["held_out"]]
    print(f"\nheld-out phrasings: {sum(r['ok'] for r in ho)}/{len(ho)}   prompt-like phrasings: "
          f"{sum(r['ok'] for r in rows if not r['held_out'])}/{total - len(ho)}")
    print(f"planner: {passed}/{total} passed ({100 * passed / max(total, 1):.0f}%)  "
          f"providers: {sorted({r['provider'] or '-' for r in rows})}  fallbacks: {sum(1 for r in rows if r['is_fallback'])}")
    live_rows = []
    if n_live:
        for r in [r for r in rows if r["plan"]["agents"] == ["job_search"] and not r["plan"]["search"]["batch"]][skip:skip + n_live]:
            out = await live(r["query"], r["plan"]["search"])
            live_rows.append({"query": r["query"], **out})
            with (ROOT / "data/eval_live.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M"), "query": r["query"], **out}) + "\n")
            print(f"LIVE {'OK  ' if out['found'] else 'NONE'} {r['query'][:55]}: {out['found']} jobs, "
                  f"{len(out['attempts'])} attempt(s), {out['elapsed_s']}s  {out['top'][:2]}", flush=True)
        ok = sum(1 for r in live_rows if r["found"])
        print(f"live search: {ok}/{len(live_rows)} returned jobs")
    out = ROOT / "data/eval_commands.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M"), "passed": passed, "total": total, "held_out_passed": sum(r["ok"] for r in ho), "held_out_total": len(ho), "cases": rows,
                               "live": live_rows}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", type=int, default=0)
    ap.add_argument("--only")
    ap.add_argument("--reuse-plans", action="store_true", help="with --live: search with the plans saved by the last run")
    ap.add_argument("--live-skip", type=int, default=0, help="skip the first N search cases for --live (run in chunks)")
    a = ap.parse_args()
    asyncio.run(main(a.live, a.only, a.live_skip, a.reuse_plans))
