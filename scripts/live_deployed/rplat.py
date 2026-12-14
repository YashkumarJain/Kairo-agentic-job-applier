from h import *
import asyncio, re
ACCT = "platform"
def record(name, ok, detail):
    ok = bool(ok)                         # strict Boolean; diagnostics stay in "detail"
    rec = {"acct": ACCT, "test": name, "ok": ok, "detail": detail, "at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    open(os.path.join(HERE, "results.jsonl"), "a").write(json.dumps(rec, default=str) + "\n")
    print(("PASS " if ok else "FAIL ") + f"{name} :: " + json.dumps(detail, default=str)[:500])
o = owner()
th = o.get("/api/threads/a5324ced4df5459b")
j = th.json() if th.status_code == 200 else {}
record("thread from the previous revision survives redeploy (Firestore)", th.status_code == 200 and len(j.get("turns", [])) >= 2, {"http": th.status_code, "turns": len(j.get("turns", []))})
# token streaming: many token events spread over time
d = demo(); d.get("/api/me")
t0 = time.time(); times = []
with d.stream("POST", "/api/chat", json={"message": "Explain how Jarvis screens postings for CPT and OPT sponsorship, in detail."}) as r:
    ctype = r.headers.get("content-type")
    for line in r.iter_lines():
        if line.startswith("event: token"): times.append(round(time.time() - t0, 2))
record("SSE token streaming (text/event-stream, incremental)", "text/event-stream" in ctype and len(times) > 20 and times[-1] - times[0] > 0.5,
       {"content_type": ctype, "token_events": len(times), "first": times[:1], "last": times[-1:]})
# trace + routing + citation structure on one RAG turn
x = chat(d, "Which companies in the postings ask for PyTorch?")
kinds = sorted({e.get("type") for e in x["trace"]})
lr = [e for e in x["trace"] if e.get("type") == "llm_route"]
record("trace shows agent routes, LLM routes with provider+model+why, MCP calls, RAG retrieval", {"agent_route", "llm_route", "mcp_tool_call", "rag_retrieval"} <= set(kinds) and all(e.get("why") and e.get("model") and e.get("provider_name") for e in lr),
       {"event_types": kinds, "llm_routes": [(e["agent"], e["provider_name"], e["model"], e["why"][:70]) for e in lr]})
cs = x["citations"]
record("citations carry source chunk ids + titles/urls", cs and all(c.get("source") and c.get("ref") for c in cs), {"sample": [{k: c.get(k) for k in ("ref", "source", "company", "title", "kind")} for c in cs[:3]]})
# MCP from an external client + tool sharing evidence
from mcp.client.client import Client
async def m():
    async with Client(U + "/tools/mcp") as cl:
        lt = await cl.list_tools(); names = [t.name for t in getattr(lt, "tools", lt)]
        res = await cl.call_tool("knowledge_search", {"query": "CPT OPT sponsorship"})
        return names, "".join(getattr(c, "text", "") for c in res.content)
names, txt = asyncio.run(m())
record("MCP server reachable by an external client (tools listed + called)", "knowledge_search" in names and len(txt) > 200, {"tools": names})
rows = [json.loads(l) for l in open(os.path.join(HERE, "results.jsonl"))]
use = {}
for r in rows:
    for t in (r["detail"].get("tools") or []) if isinstance(r["detail"], dict) else []:
        tool = t.split(":")[0]
        use.setdefault(tool, set())
for r in rows:
    det = r["detail"] if isinstance(r["detail"], dict) else {}
    for t in det.get("tools") or []:
        pass
record("secrets not exposed in static files", not any(re.search(r"sk-|nvapi-|gsk_|tvly-|AIza", d.get(f"/static/{f}").text) for f in ("app.js", "board.js", "index.html")), {})
r = d.get("/api/board/files/" + "0" * 16 + "/resume"); record("demo cannot read arbitrary files", r.status_code == 404, {"http": r.status_code})
