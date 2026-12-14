"""Send queries to a running Jarvis server and summarize the SSE stream (routing, tools, errors, timing, answer).
Usage: python scripts/live_check.py BASE_URL [query index ...]   e.g. python scripts/live_check.py http://127.0.0.1:8080 0 1
Writes docs/live_checks/<timestamp>.json (no secrets: the stream never contains keys)."""
import json
import sys
import time
from pathlib import Path

import httpx

QUERIES = [
    "Which companies in the knowledge base hire Forward Deployed Engineers, and what skills do they ask for? Cite the postings.",
    "How does ATS keyword matching treat abbreviations like NLP, and why does the exact job title matter?",
    "What is the latest news this week about tech internship hiring?",
    "Find machine learning internships in the United States posted in the last 30 days.",
    "Find software engineering internships at Stripe and check if they block F-1 CPT students.",
    (Path(__file__).resolve().parents[1] / "corpus/demo_resume_query.txt").read_text(encoding="utf-8")
    if (Path(__file__).resolve().parents[1] / "corpus/demo_resume_query.txt").exists() else "Resume: (missing demo file)",
]


def run(base: str, q: str, thread: str | None = None) -> dict:
    t0, out = time.time(), {"query": q, "routes": [], "tools": [], "agents": [], "errors": [], "answer": ""}
    with httpx.Client(timeout=300) as c:
        with c.stream("POST", base + "/api/chat", json={"message": q, **({"thread_id": thread} if thread else {})}) as r:
            ev = None
            for line in r.iter_lines():
                if line.startswith("event: "):
                    ev = line[7:]
                elif line.startswith("data: "):
                    d = json.loads(line[6:])
                    if ev == "token":
                        out["answer"] += d["text"]
                    elif ev == "trace":
                        if d["type"] == "llm_route":
                            out["routes"].append(f"{d['agent']}->{d['provider']}:{d['model']}" + (" (fallback)" if d.get("fallback_from") else ""))
                        elif d["type"] == "mcp_tool_call":
                            out["tools"].append(f"{d['agent']}:{d['server']}.{d['tool']}={d['status']} {d.get('elapsed_s')}s")
                        elif d["type"] == "agent_route":
                            out["agents"].append(d["to"])
                        elif d["type"] == "error":
                            out["errors"].append(f"{d['where']}: {d['message']}")
                    elif ev == "usage":
                        out["timing"] = {k: d[k] for k in ("total_s", "ttft_s", "llm_s", "mcp_s", "usd")}
                    elif ev == "citations":
                        out["citations"] = [c["ref"] + ("*" if c["cited"] else "") + " " + str(c["source"])[:60] for c in d]
                    elif ev == "error":
                        out["errors"].append(f"{d.get('where')}: {d.get('message')}")
                    elif ev == "thread":
                        out["thread_id"] = d["thread_id"]
    out["wall_s"] = round(time.time() - t0, 2)
    return out


if __name__ == "__main__":
    base = sys.argv[1]
    idx = [int(x) for x in sys.argv[2:]] or range(len(QUERIES))
    results = []
    for i in idx:
        r = run(base, QUERIES[i])
        results.append(r)
        print(json.dumps({**r, "answer": r["answer"][:500]}, indent=1))
    d = Path(__file__).resolve().parents[1] / "docs/live_checks"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(json.dumps(results, indent=1))
