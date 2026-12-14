"""Live test harness for the deployed Jarvis. python h.py <test> ... ; results appended to results.jsonl"""
import json, os, re, sys, time
import httpx
U = os.environ.get("U", "https://jarvis-v2-663769790521.us-west1.run.app")
HERE = os.path.dirname(os.path.abspath(__file__))
_E = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".env")
ENV = dict(l.split("=", 1) for l in open(_E).read().splitlines() if "=" in l and not l.startswith("#")) if os.path.exists(_E) else {}

def owner():
    c = httpx.Client(base_url=U, timeout=300)
    r = c.post("/api/login", json={"username": "yash", "password": ENV["JARVIS_OWNER_PASSWORD"].strip().strip('"')})
    assert r.status_code == 200, r.text
    return c

def demo():
    return httpx.Client(base_url=U, timeout=300)

def chat(c, msg, thread=None):
    t0 = time.time(); ev = []; ans = ""
    body = {"message": msg}
    if thread: body["thread_id"] = thread
    with c.stream("POST", "/api/chat", json=body) as r:
        buf = ""
        for chunk in r.iter_text():
            buf += chunk
            while "\n\n" in buf:
                raw, buf = buf.split("\n\n", 1)
                m = re.search(r"^event: (.*)$", raw, re.M); d = re.search(r"^data: (.*)$", raw, re.M)
                e = m.group(1) if m else None; data = json.loads(d.group(1)) if d else None
                if e == "token": ans += data["text"]
                else: ev.append((e, data, round(time.time() - t0, 2)))
    out = {"answer": ans, "events": ev, "wall_s": round(time.time() - t0, 1)}
    out["thread"] = next((d["thread_id"] for e, d, _ in ev if e == "thread"), None)
    out["trace"] = [d for e, d, _ in ev if e == "trace"]
    out["routes"] = [d.get("to") for d in out["trace"] if d.get("type") == "agent_route"]
    out["tools"] = [f'{d.get("server")}.{d.get("tool")}:{d.get("status")}' for d in out["trace"] if d.get("type") == "mcp_tool_call"]
    out["llm"] = [f'{d.get("agent")}:{d.get("provider_name")}{"(FALLBACK)" if d.get("is_fallback") else ""}' for d in out["trace"] if d.get("type") == "llm_route"]
    out["errors"] = [d for e, d, _ in ev if e == "error"] + [d for d in out["trace"] if d.get("type") == "error"]
    out["citations"] = next((d for e, d, _ in ev if e == "citations"), [])
    out["usage"] = next((d for e, d, _ in ev if e == "usage"), {})
    out["board"] = [d for e, d, _ in ev if e == "board"]
    out["first_token_s"] = next((t for e, d, t in ev if e == "token"), None) if False else out["usage"].get("ttft_s")
    return out

def record(name, ok, detail):
    rec = {"test": name, "ok": ok, "detail": detail, "at": time.strftime("%H:%M:%S")}
    open(os.path.join(HERE, "results.jsonl"), "a").write(json.dumps(rec, default=str) + "\n")
    print(("PASS " if ok else "FAIL ") + name + " :: " + json.dumps(detail, default=str)[:1500])

def summ(o):
    return {"routes": o["routes"], "tools": o["tools"], "llm": o["llm"], "errors": o["errors"], "total_s": o["usage"].get("total_s"),
            "ttft_s": o["usage"].get("ttft_s"), "n_cites": len(o["citations"]), "cited": sum(1 for c in o["citations"] if c.get("cited")),
            "board": o["board"], "answer": o["answer"][:900]}
