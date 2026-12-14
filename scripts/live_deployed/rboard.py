"""python rboard.py <owner|demo>: search -> analyze -> build resume -> apply rules, on one client/sandbox"""
from h import *
import sys
ACCT = sys.argv[1]
def record(name, ok, detail):
    ok = bool(ok)                         # strict Boolean; diagnostics stay in "detail"
    rec = {"acct": ACCT, "test": name, "ok": ok, "detail": detail, "at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    open(os.path.join(HERE, "results.jsonl"), "a").write(json.dumps(rec, default=str) + "\n")
    print(("PASS " if ok else "FAIL ") + f"[{ACCT}] {name} :: " + json.dumps(detail, default=str)[:600])
c = owner() if ACCT == "owner" else demo(); c.get("/api/me")
o = chat(c, "Find the latest software engineer internships at Jane Street")
b = c.get("/api/board").json()
cand = [j for j in b["jobs"] if j["company"] == "Jane Street" and j.get("screening") != "rejected" and "requirements_not_read" not in (j.get("warnings") or [])]
record("search lands on this account's board", bool(cand), {"board": o["board"], "jane_street_eligible": [j["title"] for j in cand]})
if not cand: raise SystemExit
j = cand[0]; k = j["key"]
t = time.time(); r = c.post(f"/api/board/jobs/{k}/analyze?force=true"); a = r.json()
record("Analyze (JD analyzer)", r.status_code == 200 and a.get("screening") in ("analyzed", "rejected", "needs_review") and bool(a.get("keywords")),
       {"s": round(time.time() - t, 1), "screening": a.get("screening"), "match": a.get("match_pct"), "llm": a.get("llm"), "n_keywords": len(a.get("keywords") or [])})
t = time.time(); r = c.post(f"/api/board/jobs/{k}/resume"); d = r.json()
ws = (d.get("tailoring") or {}).get("writers", []); rv = (d.get("ai_reviews") or {}).get("reviews", [])
record("Build Resume (2 writers, 2 scorers) on the same account", r.status_code == 200 and d.get("status") == "resume_ready",
       {"http": r.status_code, "s": round(time.time() - t, 1), "detail": d.get("detail"), "ats": d.get("ats_match"), "quality": d.get("quality"),
        "writers": [(w["name"], w.get("chosen"), w.get("error")) for w in ws], "scorers": [(x.get("reviewer"), x.get("status"), x.get("score")) for x in rv]})
if r.status_code != 200: raise SystemExit
f = c.get(f"/api/board/files/{k}/resume"); rep = c.get(f"/api/board/files/{k}/report")
open(f"resume_{ACCT}.docx", "wb").write(f.content)
record("resume .docx + score report download", f.status_code == 200 and f.content[:2] == b"PK" and rep.status_code == 200, {"resume_bytes": len(f.content), "report": rep.status_code})
app = next(x for x in c.get("/api/board").json()["applications"] if x["key"] == k)
record("application keeps the real apply link", (app.get("apply_url") or "").startswith("https://"), {"apply_url": app.get("apply_url")})
r = c.post(f"/api/board/applications/{k}/apply-opened"); st = next(x for x in c.get("/api/board").json()["applications"] if x["key"] == k)["status"]
record("opening the apply link changes nothing", r.status_code == 200 and st == "resume_ready", {"status": st})
r = c.patch(f"/api/board/applications/{k}", json={"status": "applied"})
record("'applied' without confirmation refused", r.status_code == 422, {"http": r.status_code})
if ACCT == "demo":
    r = c.patch(f"/api/board/applications/{k}", json={"status": "incomplete", "confirmed": True})
    st = next(x for x in c.get("/api/board").json()["applications"] if x["key"] == k)["status"]
    record("confirmed status change works", r.status_code == 200 and st == "incomplete", {"status": st})
json.dump({"key": k, "title": j["title"]}, open(f"built_{ACCT}.json", "w"))
