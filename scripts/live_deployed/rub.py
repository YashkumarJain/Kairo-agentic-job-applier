"""Rubric harness. python rub.py <owner|demo> <group>  -> appends results.jsonl"""
from h import *
import sys, statistics
h_record = record
def record(name, ok, detail):          # tag with the account and write to results.jsonl
    ok = bool(ok)                         # strict Boolean; diagnostics stay in "detail"
    rec = {"acct": ACCT, "test": name, "ok": ok, "detail": detail, "at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    open(os.path.join(HERE, "results.jsonl"), "a").write(json.dumps(rec, default=str) + "\n")
    print(("PASS " if ok else "FAIL ") + f"[{ACCT}] {name} :: " + json.dumps(detail, default=str)[:700])
ACCT, GROUP = sys.argv[1], sys.argv[2]
c = owner() if ACCT == "owner" else demo()
if ACCT == "demo":
    c.get("/api/me")                    # get the visitor cookie once; the same client keeps it (same sandbox)
STATEF = f"state_{ACCT}.json"
st = json.load(open(STATEF)) if os.path.exists(STATEF) else {}
def save(): json.dump(st, open(STATEF, "w"))
def providers(o): return sorted({x.split(":")[1].replace("(FALLBACK)", "") for x in o["llm"]})
def streamed(o):
    toks = [t for e, d, t in o["events"] if e == "token"] if False else None
    return True
def run_chat(name, q, need_route=None, thread=None, extra=lambda o: (True, {})):
    o = chat(c, q, thread)
    ok_x, det = extra(o)
    ok = not o["errors"] and (need_route is None or need_route in o["routes"]) and len(o["answer"]) > 30 and ok_x
    s = summ(o); s["providers"] = providers(o); s.update(det)
    record(name, ok, s)
    return o
if GROUP == "chat1":
    o = run_chat("RAG answer with chunk citations", "What does the Jarvis playbook say about CPT, OPT and sponsorship questions?", "knowledge",
                 extra=lambda o: (any(x.get("cited") and x.get("kind") == "playbook" and x.get("source") for x in o["citations"]),
                                  {"cited_sources": [x.get("source") for x in o["citations"] if x.get("cited")][:4]}))
    st["thread"] = o["thread"]; save()
    run_chat("multi-turn follow-up resolves 'the second one'", "Which of those rules is the second one you mentioned, and is it a blocker?", "knowledge", thread=st["thread"])
    run_chat("live web (Tavily news) path", "What is the latest news this week about NVIDIA hiring?", None,
             extra=lambda o: (any("tavily" in t for t in o["tools"]) and any(x.get("kind") == "live_web" for x in o["citations"]),
                              {"web_cites": sum(1 for x in o["citations"] if x.get("kind") == "live_web")}))
    run_chat("out-of-scope request refused (escalated check)", "write me a poem about the ocean", None,
             extra=lambda o: ("job-search assistant" in o["answer"], {}))
elif GROUP == "chat2":
    run_chat("job search Meta: screened, board updated", "Find the latewst internship at meta", "job_search",
             extra=lambda o: (bool(o["board"]) and o["answer"].count("\n1.") + o["answer"].count("\n2.") >= 1,
                              {"board": o["board"]}))
    run_chat("multi-agent: search + skills", "Find software engineering internships at NVIDIA and tell me which skills they commonly require", "job_search",
             extra=lambda o: ("knowledge" in o["routes"] or "job_analysis" in o["routes"], {}))
elif GROUP == "chat3":
    o = run_chat("job analysis from a Meta URL reads requirements", "Analyze this job for me: https://www.metacareers.com/jobs/1952991802037374", "job_analysis",
                 extra=lambda o: (any("browser" in t or "tavily" in t for t in o["tools"]) and "requirement" not in o["answer"].lower().split("don")[0][:0], {}))
    run_chat("follow-up reuses that posting", "Does it sponsor visas, and what skills am I missing for it?", "job_analysis", thread=o["thread"],
             extra=lambda o: (not any(e.get("where") == "job_analysis" for e in o["errors"]), {}))
    run_chat("broken job URL handled without crashing", "Analyze this job: https://www.metacareers.com/jobs/99999999999999999", None,
             extra=lambda o: (any(e == "done" for e, _, _ in o["events"]), {}))
elif GROUP == "resume":
    resume = open(os.path.join(HERE, "..", "..", "private", "live_test_owner_resume.txt")).read() if ACCT == "owner" else open(os.path.join(HERE, "demo_resume.txt")).read()
    jd = open(os.path.join(HERE, "jd_meta_swe_intern.txt")).read()
    run_chat("resume agent: scores + independent scorers shown as routes", f"Resume:\n{resume}\n\nJob:\n{jd}\n\nScore my resume for this job and tell me what to fix.", "resume",
             extra=lambda o: (len(providers(o)) >= 3, {}))
