"""Body of the career-tools `search_jobs` tool, kept free of the MCP import so it can be run and evaluated directly.

search_jobs(roles=[], ...)  roles=[] means any role (e.g. "internships at Meta"). Results are latest-first."""
from __future__ import annotations

import copy
import json
import re
import time

_SEARCH_CACHE: dict[str, tuple[float, dict]] = {}
_LEADS_CACHE: dict[str, tuple[float, list]] = {}
_BOARD_CACHE: dict[tuple, tuple[float, list]] = {}
BOARD_TTL = 300


def _cached_fetch(entry: dict, search_text: str = "") -> list:
    """One employer board read is reused for 15 minutes, so the search agent's retries (other roles, wider dates)
    re-filter the same postings instead of reading every board again. Copies are returned because dedupe edits jobs."""
    import copy
    from jarvis.discovery.connectors import fetch_board
    key = (entry["ats"], entry["token"].lower(), search_text if entry["ats"] == "workday" else "")
    hit = _BOARD_CACHE.get(key)
    if not hit or time.time() - hit[0] > BOARD_TTL:
        hit = (time.time(), fetch_board(entry, search_text))         # SourceError propagates (board reported as failed)
        _BOARD_CACHE[key] = hit
    return [copy.copy(j) for j in hit[1]]


def _leads(employment_type: str) -> list:
    from jarvis.discovery import curated as cur
    names = {"internship": ["internships"], "full-time": ["new_grad"]}.get(employment_type, ["internships", "new_grad"])
    out = []
    for n in names:
        hit = _LEADS_CACHE.get(n)
        if hit and time.time() - hit[0] < 600:
            out += hit[1]
            continue
        try:
            leads = cur.parse_list(cur.fetch_list(n), n)
            _LEADS_CACHE[n] = (time.time(), leads)
            out += leads
        except Exception:  # noqa: BLE001 - the employer boards still answer
            pass
    return out


SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|director|head of|vp|vice president|distinguished|manager,? (?:engineering|software))\b", re.I)


HIGH_SCHOOL = re.compile(r"\bhigh[- ]school\b", re.I)


def _student_level(jobs: list, employment_type: str) -> tuple[list, int]:
    """Jarvis searches for a university student: full-time results are new-grad / early-career, so senior titles are
    dropped, and high-school programs are dropped everywhere."""
    keep = [j for j in jobs if not HIGH_SCHOOL.search(j.title or "") and
            (employment_type == "internship" or not SENIOR.search(j.title or ""))]
    return keep, len(jobs) - len(keep)


def _collapse_reposts(jobs: list) -> tuple[list, int]:
    """Employers often post one role several times (one requisition per team or hiring wave) under the same title and
    city; show it once (the newest copy, since jobs arrive latest-first)."""
    from jarvis.discovery.normalize import norm
    seen, out = set(), []
    for j in jobs:
        k = (norm(j.company), norm(j.title), norm(j.location or ""))
        if k not in seen:
            seen.add(k)
            out.append(j)
    return out, len(jobs) - len(out)


def search_jobs(roles: list[str] | None = None, employment_type: str = "internship", location: str = "United States",
                posted_within_days: int = 30, companies: list[str] | None = None, limit: int = 15) -> dict:
    from jarvis.discovery.search import SearchCriteria, run_search
    roles, companies = list(roles or []), list(companies or [])
    key = json.dumps([roles, employment_type, location, posted_within_days, sorted(companies)])
    hit = _SEARCH_CACHE.get(key)
    if hit and time.time() - hit[0] < 300:          # 5 minutes: retries reuse it, a new question gets fresh results
        res = hit[1]
    else:
        t0 = time.perf_counter()
        crit = SearchCriteria(roles=roles, employment_types=[] if employment_type == "any" else [employment_type],
                              locations=[location], posted_within_days=posted_within_days, companies=companies)
        leads = _leads(employment_type)
        t_leads = round(time.perf_counter() - t0, 2)
        r = run_search(crit, curated=[copy.copy(j) for j in leads], max_new_boards=60, fetch=_cached_fetch)
        jobs = sorted(r.jobs, key=lambda j: j.posted_at or "", reverse=True)          # latest first
        jobs, senior = _student_level(jobs, employment_type)
        jobs, reposts = _collapse_reposts(jobs)
        res = {"summary": r.summary(limit), "boards_checked": r.boards_checked, "postings_read": r.fetched,
               "elapsed_s": round(time.perf_counter() - t0, 1), "roles_used": roles or ["any role"],
               "timing": {"curated_lists_s": t_leads, **r.timing, "search_jobs_s": round(time.perf_counter() - t0, 2)},
               "dropped": {"senior_or_high_school_titles": senior, "same_title_reposts": reposts},
               "note": ("Company boards for these employers are not on a supported ATS; results come from the curated "
                        "public internship lists and link to the employer's own careers page.") if companies and not r.boards_checked and jobs else None,
               "jobs": [{"company": j.company, "title": j.title, "location": j.location, "posted": j.posted_at,
                         "apply_url": j.apply_url or j.source_url, "ats": j.source, "job_id": j.job_id,
                         "description": (j.description_text or "")[:4000]} for j in jobs[:150]],
               # neighbouring roles (e.g. Data Analyst for a Data Scientist search): suggestions, never counted
               "related": [{"company": j.company, "title": j.title, "location": j.location, "posted": j.posted_at,
                            "apply_url": j.apply_url or j.source_url, "ats": j.source, "job_id": j.job_id, "match": "related",
                            "description": (j.description_text or "")[:4000]} for j in _student_level(r.related, employment_type)[0][:20]],
               "invalid_dates": [{"company": j.company, "title": j.title, "posted": j.posted_at} for j in r.invalid_dates[:10]]}
        _SEARCH_CACHE[key] = (time.time(), res)
    return {**res, "jobs": res["jobs"][:limit], "related": res.get("related", [])[:limit], "cached": bool(hit and res is hit[1])}
