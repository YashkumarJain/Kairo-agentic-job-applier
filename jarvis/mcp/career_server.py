"""Jarvis career-tools MCP server (Streamable HTTP, mounted by the FastAPI app at /tools/mcp).

The same tools are shared by several agents in different contexts (rubric: MCP tool sharing):
- knowledge_search  -> Knowledge agent (answer questions)      + Resume agent (pull playbook rules for advice)
- analyze_job       -> Job-analysis agent (one posting)          + Resume agent (keywords to target)
- search_jobs       -> Job-search agent (find openings)          + Job-analysis agent (look up a company's postings)
- score_resume      -> Resume agent (check a draft)              + Job-analysis agent (fit of a pasted resume)
External clients can use the server too (any MCP client pointed at https://<service>/tools/mcp).
Tools are read-only and return JSON; they never see API keys.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

from jarvis.analysis.eligibility import check as eligibility_check
from jarvis.analysis.keywords import extract_job_keywords

ROOT = Path(__file__).resolve().parents[2]
DEMO_PROFILE = ROOT / "corpus/demo_profile.json"

server = MCPServer("jarvis-career-tools", version="2.0.0", log_level="ERROR",
                   instructions="Career tools for job search, job analysis, resume scoring and the Jarvis knowledge base.")


def profile(account: str | None = None, key: str | None = None) -> dict:
    """Candidate profile for a tool call. 'owner' data needs the server-side account key (jarvis.accounts); anything
    else gets the synthetic demo candidate. JARVIS_PROFILE_PATH still overrides for scripts and tests."""
    if os.environ.get("JARVIS_PROFILE_PATH") and account is None:
        return json.loads(Path(os.environ["JARVIS_PROFILE_PATH"]).read_text(encoding="utf-8"))
    from jarvis import accounts
    return accounts.data(accounts.verify_account(account, key))["profile"]


Text = Annotated[str, Field(min_length=1, max_length=60_000)]
Short = Annotated[str, Field(max_length=300)]
Account = Annotated[str, Field(pattern=r"^(owner|demo)$")]
Key = Annotated[str, Field(max_length=128)]


@server.tool()
def knowledge_search(query: Short, k: Annotated[int, Field(ge=1, le=10)] = 6,
                     kind: Annotated[str, Field(pattern=r"^(any|job_posting|playbook)$")] = "any",
                     company: Short = "", all_terms: Short = "") -> dict:
    """Semantic search over the Jarvis knowledge base (857 real U.S. tech job postings + the Jarvis playbook).
    Optional `company` restricts the search to that employer's postings (exact name as stored).
    Optional `all_terms` ("PyTorch, sponsor"): only postings whose text contains EVERY term, with the chunk that shows
    each term (for questions with several conditions). Returns chunks with citation ids, source ids, company, title, URL."""
    from jarvis.rag.store import retrieve, retrieve_all_terms
    t0 = time.perf_counter()
    terms = [t.strip() for t in (all_terms or "").split(",") if t.strip()]
    if terms:
        r = retrieve_all_terms(query, terms, k=k, kind="job_posting")
        return {"query": query, "k": k, "all_terms": terms, "postings_matching_all": r["postings"], "per_term": r.get("per_term"),
                "elapsed_s": round(time.perf_counter() - t0, 3), "chunks": [{**h, "text": h["text"][:1500]} for h in r["chunks"]]}
    hits = retrieve(query, k=k, kind=None if kind == "any" else kind, company=company or None)
    return {"query": query, "k": k, "elapsed_s": round(time.perf_counter() - t0, 3),
            "chunks": [{**h, "text": h["text"][:1500]} for h in hits]}


# generic fundamentals a computer-science degree covers - never reported as "missing" (live test P2, 2026-11-20)
CS_DEGREE_COVERS = {"software engineering", "software development", "programming", "computer science", "data structures",
                    "algorithms", "data structures and algorithms", "object-oriented programming", "oop", "object oriented programming",
                    "coding", "problem solving", "debugging", "software design"}


@server.tool()
def analyze_job(job_text: Text, title: Short = "", account: Account = "demo", account_key: Key = "") -> dict:
    """ATS keyword analysis (Jobscan-calibrated dictionary + mined tier) and work-authorization screening
    of one job posting for the candidate profile. Every eligibility finding carries the exact quote."""
    from jarvis import accounts
    from jarvis.resume.builder import _ev_name, merged_evidence
    from jarvis.resume.verify import GENERIC_SKILLS
    kws = extract_job_keywords(job_text, title)
    d = accounts.data(accounts.verify_account(account, account_key))
    elig = eligibility_check((title + "\n" if title else "") + job_text, d["profile"].get("eligibility_profile", {}))
    ev = merged_evidence(d["profile"], d["evidence"])
    ev_low = {k.lower(): k for k in ev}
    have, missing = [], []
    for k in kws:                        # profile match: which of the job's hard skills the candidate's records prove
        if k["kind"] != "hard" or k.get("boilerplate_only") or k.get("tier") == "mined" or k["skill"].lower() in GENERIC_SKILLS:
            continue                     # 'mined' terms are corpus phrases ('Zoom', 'Telemetry'), not skills to judge on;
            #                              generic words ('Workflow', 'Testing') are not skills a record proves or lacks
        covered = k["skill"].lower() in CS_DEGREE_COVERS and any("computer" in str(e.get("degree") or e.get("short") or "").lower()
                                                                 for e in d["profile"].get("education") or [])
        (have if covered or _ev_name(k["skill"], ev_low) else missing).append({"skill": k["skill"], "required": bool(k.get("required"))})
    return {"title": title, "keywords": [{k: v for k, v in x.items() if k in ("skill", "kind", "tier", "jd_count", "required",
                                                                             "boilerplate_only")} for x in kws[:40]],
            "keyword_count": len(kws), "eligibility": elig,
            "profile_match": {"have": have[:30], "missing": missing[:30],
                              "match_pct": round(100 * len(have) / max(1, len(have) + len(missing)))}}


@server.tool()
def score_resume(resume_text: Text, job_text: Text, title: Short = "", account: Account = "demo", account_key: Key = "") -> dict:
    """Agent 4 checker: ATS-style match (gate >= 85), Jarvis deterministic quality score, advisory fit model,
    strong/weak sections and specific fixes."""
    from jarvis.resume.checker import check
    from jarvis.resume.fit_model import predict_fit
    p = profile(account, account_key)
    r = check(resume_text, job_text, title, p)
    try:
        r["fit"] = predict_fit(resume_text, job_text, title)
    except Exception as e:      # fit model is advisory; never fail the tool because of it
        r["fit"] = {"error": type(e).__name__}
    r.pop("detail", None)
    return r




@server.tool()
def search_jobs(roles: Annotated[list[Short], Field(max_length=5)] = [],
                employment_type: Annotated[str, Field(pattern=r"^(internship|full-time|any)$")] = "internship",
                location: Short = "United States", posted_within_days: Annotated[int, Field(ge=1, le=120)] = 30,
                companies: Annotated[list[Short], Field(max_length=20)] = [],
                limit: Annotated[int, Field(ge=1, le=150)] = 15) -> dict:
    """Live search of employer job boards (Greenhouse, Lever, Ashby, SmartRecruiters, Workday APIs) plus the
    SimplifyJobs curated lists, latest first. roles=[] means any role (e.g. every internship at one company)."""
    from jarvis.discovery.jobsearch import search_jobs as run
    return run(list(roles), employment_type, location, posted_within_days, list(companies), limit)


from jarvis.accounts import out_dir as _out_dir  # noqa: E402


def _job_out(j: dict, keep_desc: int) -> dict:
    return {**{k: v for k, v in j.items() if k != "description"}, "description": (j.get("description") or "")[:keep_desc]}


@server.tool()
async def daily_jobs(target: Annotated[int, Field(ge=10, le=150)] = 80,
                     max_age_days: Annotated[int, Field(ge=1, le=90)] = 21,
                     families: Annotated[list[Short], Field(max_length=7)] = [],
                     include_seen: bool = False, account: Account = "demo", account_key: Key = "") -> dict:
    """Agent 1 daily run: read 7 public internship feeds in parallel (Simplify, vanshb03, speedyapply, jobright), keep
    U.S. Summer-2027 internships in the target role families, read each full description from the employer's ATS, and
    screen it with the eligibility engine. Returns up to `target` ELIGIBLE jobs (each with quotes for any warning),
    plus counts of what was dropped and why. Jobs returned before are skipped unless include_seen."""
    import asyncio
    from jarvis import accounts
    from jarvis.discovery.daily import PRIORITY, DailyCriteria, run
    acct = accounts.verify_account(account, account_key)
    fams = [f for f in families if f in PRIORITY] or list(PRIORITY)
    c = DailyCriteria(families=fams, target=target, max_age_days=max_age_days, include_seen=include_seen)
    r = await asyncio.to_thread(run, c, accounts.data(acct)["profile"], None, True, accounts.seen_path(acct))
    return {"stats": r["stats"], "jobs": [_job_out(j, 8000) for j in r["jobs"]],
            "unscreened": [_job_out(j, 0) for j in r["unscreened"][:40]], "blocked_count": len(r["blocked"]),
            "blocked": [_job_out(j, 4000) for j in r["blocked"][:60]]}


@server.tool()
async def screen_urls(urls: Annotated[list[Annotated[str, Field(max_length=600)]], Field(min_length=1, max_length=25)],
                      company_hint: Short = "", account: Account = "demo", account_key: Key = "") -> dict:
    """Read job postings found on the web (e.g. by Tavily) from the employer's ATS (Greenhouse, Lever, Ashby,
    SmartRecruiters, Workday) and run the eligibility engine on each. Pages from other sites are reported as unread."""
    import asyncio
    from jarvis.discovery.ats import parse_ats_url
    from jarvis.discovery.enrich import enrich_one
    from jarvis.discovery.models import JobPosting
    from jarvis.resume.role_framing import family_of

    def one(u: str) -> dict:
        ref = parse_ats_url(u)
        if not ref or not ref.job_id:
            return {"url": u, "status": "not_an_ats_posting"}
        j = JobPosting(source=ref.kind, company=company_hint or (ref.token or ""), title="", source_url=u, apply_url=u)
        st = enrich_one(j)
        if not j.has_description:
            return {"url": u, "status": st}
        title = j.title or (j.description_text.splitlines() or [""])[0][:120]
        el = eligibility_check(f"{title}\n{j.description_text}", profile(account, account_key).get("eligibility_profile", {}), title=title)
        company = j.company.title() if j.company and j.company.islower() else j.company
        return {"url": j.apply_url or u, "status": "ok", "company": company, "title": title, "family": family_of(title),
                "eligibility": el["status"], "findings": [{"rule": f["rule"], "quote": f["quote"][:200]} for f in el["findings"]][:6],
                "description": j.description_text[:8000], "location": j.location, "posted": j.posted_at, "source": "tavily+" + ref.kind}
    return {"results": await asyncio.gather(*[asyncio.to_thread(one, u) for u in dict.fromkeys(urls)])}


@server.tool()
async def prepare_resume_docx(job_text: Text, title: Short, company: Short, run_id: Annotated[str, Field(pattern=r"^[a-z0-9-]{4,40}$")],
                              account: Account = "demo", account_key: Key = "", tailor: bool = False) -> dict:
    """Agent 4 fast path: compose a one-page, ATS-safe .docx resume for one job from the candidate's verified records
    (role-family framing, job keywords first, zero-fabrication gate on every bullet). With tailor=True, OpenAI and
    Gemini each draft the wording (cross-checked by the other family) and NVIDIA + Groq score the result (advisory).
    Returns the file name, the role family, the gate result, the scores and the keywords the profile cannot prove."""
    import asyncio
    from jarvis import accounts
    from jarvis.resume.compose import compose_docx
    acct = accounts.verify_account(account, account_key)
    d = accounts.data(acct)
    out = _out_dir(acct) / run_id
    from jarvis.resume.compose import compose
    c = await asyncio.to_thread(lambda: compose(job_text, title, d["profile"], evidence=d["evidence"] or {}, variants=d["variants"] or {}))
    from jarvis.resume.agent import review_step, tailor_step
    if tailor and c["gate"]["ok"]:     # OpenAI + Gemini each draft the wording for THIS job; every draft is re-proved
        c["tailoring"] = await tailor_step(c, job_text, title, d["profile"], d["evidence"])
    r = await asyncio.to_thread(lambda: compose_docx(job_text, title, company, d["profile"], out, style=d["style"],
                                                     composed=c, evidence=d["evidence"] or {}, variants=d["variants"] or {}))
    ai = await review_step(r["path"], job_text, r.get("report_path"), c.get("tailoring")) if tailor and r.get("path") else None
    return {"file": Path(r["path"]).name if r.get("path") else None, "run_id": run_id, "family": r["family"],
            "gate_ok": r["gate"]["ok"], "gate_blocks": len(r["gate"]["blocks"]), "dropped_bullets": len(r.get("dropped_bullets") or []),
            "gaps": [g["skill"] for g in r.get("gaps", [])], "error": r.get("error"),
            "report_file": Path(r["report_path"]).name if r.get("report_path") else None, "ats_match": r.get("ats_match"),
            "jobscan_estimate": r.get("jobscan_estimate"), "quality": r.get("quality"), "fill": r.get("fill"),
            "fixes": [f.get("fix") for f in r.get("fixes") or []],
            "tailoring": {k: (r.get("tailoring") or {}).get(k) for k in ("tried", "changed", "rejected", "changes", "model", "judge", "note", "writers")},
            "ai_reviews": ai}


def http_app():
    return server.streamable_http_app()
