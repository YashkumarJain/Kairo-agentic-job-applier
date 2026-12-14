"""End-to-end check of the Assistant chat graph with the real models (supervisor -> job_search self-check loop ->
writer), without the web server. The career-tools search runs in-process (same function the MCP tool wraps);
other tools are not called by these prompts. Keys come from .env and are never printed.

    python scripts/e2e_chat_check.py
"""
from __future__ import annotations

import asyncio
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass


async def call(server, tool, args, agent, trace, timeout=60):
    """Stand-in for jarvis.mcp.clients.call: runs career-tools.search_jobs in-process and records the call."""
    t0 = time.perf_counter()
    if (server, tool) != ("career-tools", "search_jobs"):
        raise RuntimeError(f"{server}.{tool} not available in this check")
    from jarvis.discovery.jobsearch import search_jobs
    out = await asyncio.to_thread(search_jobs, **args)
    trace.append({"type": "mcp_tool_call", "agent": agent, "server": server, "tool": tool, "status": "ok",
                  "elapsed_s": round(time.perf_counter() - t0, 2)})
    return out


stub = types.ModuleType("jarvis.mcp.clients")
stub.call = call
sys.modules["jarvis.mcp.clients"] = stub

import jarvis.graph as G  # noqa: E402

PROMPTS = ["Find the latest internship at meta except for PHD students", "software engineering internships at nvidia",
           "find me ML internships at microsoft or google"]


async def one(q: str):
    t0 = time.perf_counter()
    final = {}
    async for mode, chunk in G.run_stream({"query": q, "history": [], "account": "owner", "account_key": __import__("jarvis.accounts", fromlist=["x"]).account_key("owner")}):
        if mode == "final":
            final = chunk
    tr = final.get("trace", [])
    routes = [f"{e['agent']}:{e['provider']}/{e['model']}{' FALLBACK' if e.get('is_fallback') else ''}" for e in tr if e.get("type") == "llm_route"]
    att = [f"#{e['n']} roles={e['args']['roles']} days={e['args']['posted_within_days']} -> {e['found']} ({e.get('decision')})"
           for e in tr if e.get("type") == "search_attempt"]
    ans = final.get("results", {}).get("writer", {}).get("answer", "")
    print(f"\n=== {q}  ({time.perf_counter() - t0:.1f}s, planner={final.get('planner')})")
    print("agents:", [a for a in final.get("visited", [])], "| models:", routes)
    for a in att:
        print("  search", a)
    print("errors:", final.get("errors") or "none")
    print("answer:", ans[:900].replace("\n", " "))


async def main():
    for q in PROMPTS:
        await one(q)


if __name__ == "__main__":
    asyncio.run(main())
