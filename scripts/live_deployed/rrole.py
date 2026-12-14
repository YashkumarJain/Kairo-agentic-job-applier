"""python rrole.py <tag> "<search query>" [title words]: demo search -> analyze -> build resume -> download (no apply)"""
from h import *
import sys, json
tag, q = sys.argv[1], sys.argv[2]; want = (sys.argv[3] if len(sys.argv) > 3 else "").lower().split()
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "docs/eval/demo_resumes")
c = demo(); c.get("/api/me"); t = time.time()
o = chat(c, q); t_search = round(time.time() - t, 1)
b = c.get("/api/board").json()
cand = [j for j in b["jobs"] if j.get("screening") in ("pending", None) and "requirements_not_read" not in (j.get("warnings") or [])
        and all(w in j["title"].lower() for w in want)]
print("search", t_search, "s | board", o["board"], "| candidates:", [j["title"] + " @ " + j["company"] for j in cand[:5]])
if not cand: raise SystemExit("no eligible pending job")
j = cand[0]; k = j["key"]
t = time.time(); r = c.post(f"/api/board/jobs/{k}/analyze"); a = r.json(); t_an = round(time.time() - t, 1)
print("analyze", r.status_code, t_an, "s |", a.get("screening"), a.get("match_pct"), "| keywords:", [x.get("skill") for x in (a.get("keywords") or [])][:10])
if a.get("screening") != "analyzed": raise SystemExit("not analyzed: " + str(a.get("screening")))
t = time.time(); r = c.post(f"/api/board/jobs/{k}/resume"); d = r.json(); t_res = round(time.time() - t, 1)
print("build", r.status_code, t_res, "s |", d.get("status"), "| ATS", d.get("ats_match"), "| quality", d.get("quality"), "| gates", d.get("gates"))
print("writers:", [(w["name"], w.get("chosen"), w.get("error")) for w in (d.get("tailoring") or {}).get("writers", [])],
      "| scorers:", [(x.get("reviewer"), x.get("status"), x.get("score")) for x in (d.get("ai_reviews") or {}).get("reviews", [])])
f = c.get(f"/api/board/files/{k}/resume"); rep = c.get(f"/api/board/files/{k}/report")
name = re.sub(r"[^A-Za-z0-9]+", "_", f"{tag}_{j['company']}_{j['title']}")[:80]
open(f"{OUT}/{name}.docx", "wb").write(f.content); open(f"{OUT}/{name}_score_report.docx", "wb").write(rep.content)
pdf = c.get(f"/api/board/files/{k}/pdf")
if pdf.status_code == 200 and pdf.content[:4] == b"%PDF": open(f"{OUT}/{name}.pdf", "wb").write(pdf.content)
app = next((x for x in c.get("/api/board").json()["applications"] if x["key"] == k), {})
rec = {"tag": tag, "query": q, "job": j["title"], "company": j["company"], "apply_url": j.get("apply_url"), "search_s": t_search,
       "analyze_s": t_an, "build_s": t_res, "ats": d.get("ats_match"), "quality": d.get("quality"), "status": d.get("status"),
       "app_status": app.get("status"), "files": [name + ".docx"], "pdf": pdf.status_code}
open(f"{OUT}/runs.jsonl", "a").write(json.dumps(rec) + "\n")
print("saved", name, "| docx bytes", len(f.content), "| report", rep.status_code, "| pdf", pdf.status_code, "| application status", app.get("status"))
