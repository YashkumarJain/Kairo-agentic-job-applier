import json, os, re, sys, time, httpx
U = "https://jarvis-v2-663769790521.us-west1.run.app"
q = sys.argv[1]; ck = sys.argv[2] if len(sys.argv) > 2 else None; limit = float(sys.argv[3]) if len(sys.argv) > 3 else 160
c = httpx.Client(base_url=U, timeout=httpx.Timeout(300, read=limit), cookies=json.load(open(ck)) if ck and os.path.exists(ck) else None)
c.get("/api/me"); t0 = time.time(); ans = ""
if ck: json.dump(dict(c.cookies), open(ck, "w"))
try:
    with c.stream("POST", "/api/chat", json={"message": q}) as r:
        buf = ""
        for ch in r.iter_text():
            buf += ch
            while "\n\n" in buf:
                raw, buf = buf.split("\n\n", 1)
                e = re.search(r"^event: (.*)$", raw, re.M); d = re.search(r"^data: (.*)$", raw, re.M)
                e = e.group(1) if e else None; d = json.loads(d.group(1)) if d else None
                t = round(time.time() - t0, 1)
                if e == "token":
                    if not ans: print(t, "FIRST TOKEN", flush=True)
                    ans += d["text"]; continue
                if e == "trace" and d.get("type") == "timing": print(round(time.time() - t0, 1), "TIMING", json.dumps({k: v for k, v in d.items() if k not in ("type", "agent", "what")}), flush=True)
                elif e == "trace" and d.get("type") in ("mcp_tool_call", "llm_route", "agent_done"):
                    print(t, "trace", d.get("type"), d.get("agent"), d.get("tool") or d.get("provider_name"), d.get("elapsed_s"), {k: d.get(k) for k in ("read", "failed", "skipped", "not_read_in_time", "browser_start_s", "screen_s", "rounds") if d.get(k) is not None}, flush=True)
                elif e in ("board", "board_checking", "done", "error", "usage"):
                    print(t, e, json.dumps({k: v for k, v in (d or {}).items() if k not in ("calls",)})[:400], flush=True)
            if time.time() - t0 > limit: print(t, "STOPPED by script limit (stream still open)"); break
except Exception as ex:
    print(round(time.time() - t0, 1), "STREAM ERROR", type(ex).__name__, ex)
if ck: json.dump(dict(c.cookies), open(ck, "w"))
print("counts line:", [l for l in ans.splitlines() if "Counts" in l][:1]); print("answer head:", ans[:200].replace("\n", " | "))
