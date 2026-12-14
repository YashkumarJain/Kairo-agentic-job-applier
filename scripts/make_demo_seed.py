"""Builds the public demo's sample data: corpus/demo_board.json + corpus/demo_files/*.docx.

Everything here is FICTIONAL and labeled as demo data: invented companies ("... (Demo)"), invented postings and the
synthetic candidate Alex Rivera (corpus/demo_profile.json). Nothing is hand-scored: the screening column comes from
the real eligibility engine, the analysis from the real job-analysis tool (keyword / profile match; the summary uses
the deterministic template, labeled as such), and the resumes and their scores from the real builder and checker.
Run:  python scripts/make_demo_seed.py"""
from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis.analysis.eligibility import check  # noqa: E402
from jarvis.board import clean_job, job_key  # noqa: E402
from jarvis.resume.compose import compose_docx  # noqa: E402

PROFILE = json.loads((ROOT / "corpus/demo_profile.json").read_text(encoding="utf-8"))
LABEL = "DEMO DATA - fictional company and posting"

BASE = ("{co} is hiring a {title} for Summer 2027 (12 weeks, {loc}). You will {work}. Requirements: currently pursuing a "
        "Bachelor's, Master's or PhD in Computer Science or a related field; experience with {skills}. Nice to have: {nice}. "
        "{extra}")
JOBS = [  # (company, title, location, work, skills, nice, extra, family)
    ("Northwind Robotics (Demo)", "Software Engineer Intern", "Austin, TX",
     "build backend services and REST APIs in Python and FastAPI, write unit tests with pytest and ship features with Docker",
     "Python, SQL, REST APIs, Git", "PostgreSQL, CI/CD, GitHub Actions", "", "swe"),
    ("Blue Harbor AI (Demo)", "Machine Learning Engineer Intern", "San Francisco, CA",
     "train and evaluate PyTorch models, build retrieval-augmented generation pipelines with LangChain and measure precision and recall",
     "Python, PyTorch, machine learning, RAG", "LangGraph, LLM evaluation", "", "ai"),
    ("Cedar Data Co (Demo)", "Data Engineering Intern", "Remote (US)",
     "write ETL jobs in Python and SQL that load data into PostgreSQL, add data-quality checks and build dashboards",
     "Python, SQL, ETL, pandas", "Airflow, Flask", "", "data_eng"),
    ("Lumen Health Tech (Demo)", "Forward Deployed Engineer Intern", "Boston, MA",
     "work with customers to gather requirements, integrate our platform with their systems and deliver features end to end",
     "Python, APIs, stakeholder communication", "React, FastAPI", "", "fde"),
    ("Granite Fintech (Demo)", "Full-Stack Engineer Intern", "New York, NY",
     "build React and TypeScript features backed by Node.js and Express APIs with PostgreSQL",
     "TypeScript, React, Node.js, SQL", "JWT authentication, Jest", "", "fullstack"),
    ("Orbit Analytics (Demo)", "Data Science Intern", "Chicago, IL",
     "build forecasting models with scikit-learn and pandas and explain model errors to stakeholders",
     "Python, pandas, scikit-learn, statistics", "time series, A/B testing", "", "data_science"),
    ("Federal Systems Lab (Demo)", "Software Engineer Intern", "Arlington, VA",
     "develop internal tools in Python", "Python, Linux", "C++",
     "U.S. citizenship is required for this position due to government contract requirements.", "swe"),
    ("Pinecrest Software (Demo)", "Backend Engineer Intern", "Seattle, WA",
     "build Python microservices", "Python, Docker", "Kubernetes",
     "This position is open only to students currently enrolled in a Bachelor's degree program.", "swe"),
    ("Summit Cloud (Demo)", "Cloud Engineer Intern", "Denver, CO",
     "automate cloud infrastructure with Python", "Python, AWS", "Terraform",
     "We are unable to sponsor or take over sponsorship of an employment visa now or in the future.", "swe"),
]
ANALYZE = {0, 1, 2, 5}         # demo jobs shown as already analyzed
APPLICATIONS = {0: ("applied", "Submitted on the company site (demo)."), 1: ("resume_ready", ""),
                2: ("incomplete", "Started the online form, profile questions left (demo)."),
                5: ("rejected", "Employer email: position filled (demo).")}


def analysis_for(text: str, title: str, company: str) -> dict:
    from jarvis.mcp.career_server import analyze_job
    r = analyze_job(text, title, account="demo", account_key="")
    pm = r["profile_match"]
    have = [h["skill"] for h in pm["have"]]
    miss = [m["skill"] for m in pm["missing"]]
    return {"summary": f"{title} at {company}. Key skills: {', '.join((have + miss)[:6])}. (Demo: deterministic template summary.)",
            "good": [f"Records show {', '.join(have[:6])}"] if have else [],
            "lacking": [f"Not shown in records: {', '.join(miss[:6])}"] if miss else [],
            "advice": "Demo data - sample analysis of a fictional posting.",
            "eligibility": {"status": r["eligibility"]["status"], "findings": [
                {"rule": f["rule"], "severity": f.get("severity"), "quote": f.get("quote", "")[:240]} for f in r["eligibility"]["findings"]
                if f["rule"] != "profile_incomplete"]},
            "keywords": [{"skill": k["skill"], "required": bool(k.get("required"))} for k in r["keywords"]
                         if k.get("kind") == "hard" and not k.get("boilerplate_only")][:20],
            "have": pm["have"], "missing": pm["missing"], "match_pct": pm["match_pct"], "llm": None, "at": time.time(), "demo": True}


def main():
    out_files = ROOT / "corpus/demo_files"
    out_files.mkdir(parents=True, exist_ok=True)
    now = time.time()
    jobs, apps, files = [], [], {}
    for i, (co, title, loc, work, skills, nice, extra, fam) in enumerate(JOBS):
        text = BASE.format(co=co, title=title, loc=loc, work=work, skills=skills, nice=nice, extra=extra)
        el = check(f"{title}\n{text}", PROFILE["eligibility_profile"], title=title)
        findings = [{"rule": f["rule"], "severity": f["severity"], "quote": f["quote"][:240]} for f in el["findings"]
                    if f["rule"] != "profile_incomplete"]
        raw = {"company": co, "title": title, "family": fam, "location": loc, "posted": "2026-10-20",
               "apply_url": "", "source": "demo", "eligibility": el["status"], "findings": findings,
               "warnings": [f["rule"] for f in findings if f["severity"] == "warn"], "description": f"[{LABEL}]\n{text}", "demo": True}
        screening = "rejected" if el["status"] == "blocked" else "pending"
        rec = clean_job(raw, "demo-seed", now - i * 60, screening)
        if screening == "pending" and i in ANALYZE:
            rec["analysis"] = analysis_for(text, title, co)
            rec["screening"] = "rejected" if rec["analysis"]["eligibility"]["status"] == "blocked" else "analyzed"
        if i in APPLICATIONS and rec["screening"] != "rejected":
            r = compose_docx(text, title, co, PROFILE, out_files, evidence={}, variants={})
            status, note = APPLICATIONS[i]
            key = rec["key"]
            hist = [{"status": "resume_ready", "at": now - 3600}] + ([{"status": status, "at": now - 1800}] if status != "resume_ready" else [])
            apps.append({"key": key, "company": co, "title": title, "apply_url": "", "family": r["family"], "location": loc,
                         "created": now - 3600, "updated": now - 1800, "status": status, "history": hist, "notes": note,
                         "applied_at": now - 1800 if status == "applied" else None,
                         "rejection_note": note if status == "rejected" else None,
                         "ats_match": r.get("ats_match"), "jobscan_estimate": r.get("jobscan_estimate"), "quality": r.get("quality"),
                         "gate_ok": r["gate"]["ok"], "fill": r.get("fill"), "gaps": [g["skill"] for g in r.get("gaps", [])][:12],
                         "fixes": [f.get("fix") for f in (r.get("fixes") or [])][:5],
                         "tailoring": {"note": "Demo: selection and order tailored; wording kept as written."},
                         "resume_name": Path(r["path"]).name, "report_name": Path(r["report_path"]).name, "versions": 1, "demo": True})
            rec["application"] = {"status": status, "ats_match": r.get("ats_match")}
            files[key] = {"resume": Path(r["path"]).name, "report": Path(r["report_path"]).name}
        jobs.append(rec)
    conversation = [
        {"role": "user", "text": "Which of my demo applications needs attention?"},
        {"role": "assistant", "text": "Sample conversation (demo data, not a live answer): the Cedar Data Co (Demo) application "
                                      "is marked Incomplete - the profile questions were left unfinished. Northwind Robotics (Demo) "
                                      "is Applied, and Blue Harbor AI (Demo) has a resume ready but nothing submitted."}]
    seed = {"label": LABEL, "built": time.strftime("%Y-%m-%d"), "jobs": jobs, "applications": apps, "files": files,
            "conversation": conversation}
    (ROOT / "corpus/demo_board.json").write_text(json.dumps(seed, indent=1, ensure_ascii=False), encoding="utf-8")
    print({s: sum(1 for j in jobs if j["screening"] == s) for s in ("pending", "analyzed", "rejected")},
          {a["status"]: a["ats_match"] for a in apps})


if __name__ == "__main__":
    main()
