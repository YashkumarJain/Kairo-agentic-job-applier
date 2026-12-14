"""Step 1 of the RAG evaluation (contexts = every chunk the writer saw: corpus chunks AND live-web results, since a
sentence sourced from a web result is faithful too): run every test question through the full Jarvis graph (supervisor -> agents ->
writer, real providers, in-process MCP) and save answer, retrieved contexts, routing and latency.
Resumable: questions already in docs/eval/rag_runs.json are skipped. Usage: python scripts/rag_eval_generate.py [SECONDS]"""
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
from jarvis.graph import run_stream  # noqa: E402

TEST = json.loads((ROOT / "docs/eval/rag_testset.json").read_text())["items"]
OUT = ROOT / "docs/eval/rag_runs.json"


async def one(item):
    t0, first, answer, final = time.perf_counter(), None, [], {}
    async for kind, ev in run_stream({"query": item["question"], "history": []}):
        if kind == "event" and ev.get("kind") == "token":
            first = first or time.perf_counter() - t0
            answer.append(ev["text"])
        elif kind == "final":
            final = ev
    total = time.perf_counter() - t0
    tr = final.get("trace", [])
    rag = [e for e in tr if e.get("type") == "mcp_tool_call" and e.get("tool") == "knowledge_search"]
    usage = [u for u in final.get("usage", []) if u]
    return {**item, "answer": "".join(answer),
            "contexts": [c["text"] for c in final.get("citations", []) if c.get("kind") in ("job_posting", "playbook", "live_web")],
            "context_ids": [c["source"] for c in final.get("citations", []) if c.get("kind") in ("job_posting", "playbook", "live_web")],
            "agents": final.get("visited", []), "errors": final.get("errors", []),
            "routes": [f"{e['agent']}:{e['provider']}:{e['model']}" for e in tr if e.get("type") == "llm_route"],
            "latency": {"total_s": round(total, 3), "ttft_s": round(first, 3) if first else None,
                        "retrieval_s": round(sum(e.get("elapsed_s", 0) for e in rag), 3),
                        "llm_s": round(sum(u.get("total_s", 0) for u in usage), 3)},
            "usage": usage, "usd": round(sum(u.get("usd", 0) for u in usage), 6)}


async def main(budget):
    done = json.loads(OUT.read_text()) if OUT.exists() else []
    have = {d["id"] for d in done}
    t0 = time.time()
    for item in TEST:
        if item["id"] in have:
            continue
        if time.time() - t0 > budget:
            break
        r = await one(item)
        done.append(r)
        OUT.write_text(json.dumps(done, indent=1))
        print(item["id"], r["agents"], r["latency"], r["errors"][:1], flush=True)
    print(f"{len(done)}/{len(TEST)} done")


if __name__ == "__main__":
    asyncio.run(main(float(sys.argv[1]) if len(sys.argv) > 1 else 150))
