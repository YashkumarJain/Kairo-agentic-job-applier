"""Live before/after check of the resume agent on real postings, with the real models (keys from .env, never printed).

    python scripts/resume_dual_check.py --company Palantir --role "forward deployed" [--account owner|demo] [--n 1]

For each posting found by the job search it builds
  BEFORE: the deterministic composer only (selection + order, verified wording), and
  AFTER : OpenAI + Gemini drafts, cross-family fact-check, best draft per bullet, then NVIDIA + Groq advisory scores,
and prints both score sets. Files (resume + score report for each) go to private/applications/dual_check/ (owner) or
the system temp folder (demo); private/ is never uploaded or committed."""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from jarvis import accounts  # noqa: E402
from jarvis.discovery.jobsearch import search_jobs  # noqa: E402
from jarvis.resume.agent import review_step, tailor_step  # noqa: E402
from jarvis.resume.compose import compose, compose_docx  # noqa: E402


async def one(job: dict, d: dict, out: Path) -> dict:
    jt, title, company = job["description"], job["title"], job["company"]
    c = compose(jt, title, d["profile"], evidence=d["evidence"] or {}, variants=d["variants"] or {})
    if not c["gate"]["ok"]:
        return {"job": f"{company} | {title}", "error": "gate failed"}
    before = compose_docx(jt, title, company + "_BEFORE", d["profile"], out, style=d["style"], composed=copy.deepcopy(c),
                          evidence=d["evidence"] or {}, variants=d["variants"] or {})
    t0 = time.perf_counter()
    c["tailoring"] = await tailor_step(c, jt, title, d["profile"], d["evidence"])
    t_tailor = time.perf_counter() - t0
    after = compose_docx(jt, title, company + "_AFTER", d["profile"], out, style=d["style"], composed=c,
                         evidence=d["evidence"] or {}, variants=d["variants"] or {})
    t1 = time.perf_counter()
    ai = await review_step(after["path"], jt, after.get("report_path"), c["tailoring"])
    t = c["tailoring"]
    return {"job": f"{company} | {title}", "posted": job.get("posted"),
            "before": {k: before.get(k) for k in ("ats_match", "jobscan_estimate", "quality")} | {"fill": round(before.get("fill", 0), 3)},
            "after": {k: after.get(k) for k in ("ats_match", "jobscan_estimate", "quality")} | {"fill": round(after.get("fill", 0), 3)},
            "writers": t.get("writers"), "changed": t.get("changed"), "tried": t.get("tried"), "rejected": t.get("rejected"),
            "rejection_reasons": sorted({w for r in t.get("rejections") or [] for w in r["why"]}), "note": t.get("note"),
            "examples": [{"by": ch["by"], "before": ch["before"], "after": ch["after"]} for ch in (t.get("changes") or [])[:3]],
            "ai_reviews": ai, "seconds": {"tailor": round(t_tailor, 1), "review": round(time.perf_counter() - t1, 1)},
            "files": [Path(before["path"]).name, Path(after["path"]).name, Path(after["report_path"]).name]}


async def main(a):
    acct = a.account
    d = accounts.data(acct)
    out = (ROOT / "private/applications/dual_check") if acct == "owner" else Path(tempfile.gettempdir()) / "jarvis_dual_check"
    out.mkdir(parents=True, exist_ok=True)
    res = search_jobs([a.role] if a.role else [], "internship", "United States", 120, [a.company] if a.company else [], 10)
    jobs = [j for j in res["jobs"] if len(j.get("description") or "") > 800][: a.n]
    if not jobs:
        print("no posting with a full description found for", a.company, a.role)
        return
    for j in jobs:
        r = await one(j, d, out)
        print(json.dumps(r, indent=1, default=str)[:6000], flush=True)
        with (out / "dual_check.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"when": time.strftime("%Y-%m-%d %H:%M"), "account": acct, **{k: v for k, v in r.items() if k != "examples"}},
                               default=str) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", default="")
    ap.add_argument("--role", default="")
    ap.add_argument("--account", default="demo", choices=["demo", "owner"])
    ap.add_argument("--n", type=int, default=1)
    asyncio.run(main(ap.parse_args()))
