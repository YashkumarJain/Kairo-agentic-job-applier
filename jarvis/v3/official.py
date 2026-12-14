"""The employer's own application page for every job (Kairo, 2026-11-05).

Some job lists (jobright, Simplify, LinkedIn, Indeed, ...) give a link to THEIR page, which asks you to sign in there. Kairo
replaces it with the employer's own posting - the company's career page or its applicant-tracking system (Greenhouse,
Lever, Ashby, Workday, SmartRecruiters, iCIMS, ...) - and checks that page before using it:

  1. the link is already the employer's own page -> kept
  2. the company's job board (the same search Find jobs uses) has a posting with the same title -> that posting
  3. a web search limited to applicant-tracking sites and careers pages -> the best title match, then checked
     (it must open, still be accepting applications, and name the company and the role)
  4. nothing found -> the job keeps no third-party link: `needs_link` is set and the card says so (paste the link once)"""
from __future__ import annotations

import os
import re
from urllib.parse import urlparse

from jarvis.v3.intake import NOT_OFFICIAL, _overlap, check_link, find_official, official

ATS_DOMAINS = ["greenhouse.io", "lever.co", "ashbyhq.com", "myworkdayjobs.com", "smartrecruiters.com", "icims.com",
               "jobvite.com", "workable.com", "bamboohr.com", "recruitee.com", "breezy.hr", "taleo.net", "successfactors.com",
               "oraclecloud.com", "eightfold.ai", "rippling.com", "dover.com", "gem.com", "teamtailor.com", "personio.de"]


def is_third_party(url: str | None) -> bool:
    return not official(url)


def web_candidates(company: str, title: str, search=None) -> list[dict]:
    if search:
        return search(company, title)
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        return []
    try:
        import httpx
        r = httpx.post("https://api.tavily.com/search", timeout=20, json={
            "api_key": key, "query": f'{company} "{title}" apply', "max_results": 8, "search_depth": "basic",
            "exclude_domains": list(NOT_OFFICIAL) + ["glassdoor.com", "builtin.com", "builtinsf.com", "builtinnyc.com",
                                                     "wellfound.com", "ycombinator.com", "intern-list.com", "levels.fyi"]})
        return (r.json() or {}).get("results") or [] if r.status_code < 400 else []
    except Exception:  # noqa: BLE001
        return []


def _co_in(company: str, text: str) -> bool:
    w = re.findall(r"[a-z0-9]+", (company or "").lower())
    return bool(w) and w[0] in (text or "").lower()


def resolve(job: dict, search_fn=None, web=None, check=None) -> dict:
    """{'url', 'how', 'ok'} - the employer's own posting for this job, or ok=False with the reason."""
    check = check or check_link
    url, company, title = job.get("apply_url") or job.get("url"), job.get("company") or "", job.get("title") or ""
    if url and not is_third_party(url):
        return {"url": url, "how": "already the employer's page", "ok": True}
    hit = find_official(company, title, search_fn)                          # the company's own job board
    if hit and hit.get("apply_url") and not is_third_party(hit["apply_url"]):
        return {"url": hit["apply_url"], "how": "found on the employer's job board", "ok": True,
                "description": hit.get("description") or "", "title": hit.get("title")}
    best, score = None, 0.0
    for r in web_candidates(company, title, web):                           # web search: ATS / careers pages only
        u = r.get("url") or ""
        if is_third_party(u):
            continue
        host = urlparse(u).netloc.lower()
        ats = any(host == d or host.endswith("." + d) for d in ATS_DOMAINS)
        careers = re.search(r"career|jobs|job/|/job|apply|position|opening", u, re.I)
        if not (ats or careers):
            continue
        if not (_co_in(company, host + " " + u) or _co_in(company, r.get("title", "") + " " + r.get("content", "")[:400])):
            continue
        s = _overlap(title, r.get("title") or "") + (0.2 if ats else 0)
        if s > score:
            best, score = u, s
    if best and score >= 0.4:
        c = check(best, company, title)
        if c["ok"]:
            return {"url": c.get("url") or best, "how": "found by web search and checked: " + c["why"], "ok": True}
        return {"url": None, "how": f"the employer page found failed the check ({c['why']})", "ok": False}
    return {"url": None, "how": "the employer's own posting could not be found automatically", "ok": False}


def fix_jobs(jobs: list[dict], search_fn=None, web=None, check=None, workers: int = 8) -> dict:
    """Replace third-party links in place (threads). Returns counts."""
    from concurrent.futures import ThreadPoolExecutor
    todo = [j for j in jobs if is_third_party(j.get("apply_url") or j.get("url"))]
    out = {"checked": len(todo), "fixed": 0, "unresolved": 0}

    def one(j):
        r = resolve(j, search_fn, web, check)
        if r["ok"]:
            j["third_party_url"] = j.get("apply_url")
            j["apply_url"] = r["url"]
            j["link_note"] = r["how"]
            if r.get("description") and not j.get("description"):
                j["description"] = r["description"]
            return True
        j["third_party_url"] = j.get("apply_url")
        j["apply_url"] = None
        j["needs_link"] = True
        j["link_note"] = r["how"]
        return False
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for ok in ex.map(one, todo):
            out["fixed" if ok else "unresolved"] += 1
    return out


# ---------------------------------------------------------------- company careers sites the job-board search cannot see
def company_web_jobs(company: str, employment_type: str = "internship", search=None, year: int | None = None) -> list[dict]:
    """Postings on the company's OWN careers site found by web search - e.g. BlackRock's campus programs live on
    careers.blackrock.com, not on its Workday board. Only the company's own domain or an applicant-tracking site counts."""
    import datetime as _dt
    year = year or (_dt.date.today().year + (1 if _dt.date.today().month >= 7 else 0))
    tok = (re.findall(r"[a-z0-9]+", (company or "").lower()) or [""])[0]
    if len(tok) < 3:
        return []
    want_intern = employment_type in ("internship", "any", "")
    queries = [f"{company} {year} summer internship program apply", f"{company} careers {year} intern"] if want_intern else \
              [f"{company} careers jobs apply"]
    seen, out = set(), []
    for q in queries:
        res = search(q) if search else _tavily(q)
        for r in res:
            u = (r.get("url") or "").split("#")[0]
            host = urlparse(u).netloc.lower()
            ats = any(host == d or host.endswith("." + d) for d in ATS_DOMAINS)
            own = tok in host.replace("-", "")
            if not (own or (ats and tok in u.lower())) or is_third_party(u):
                continue
            if not re.search(r"/jobs?/|/position|/opening|/requisition|job_id|jobid|gh_jid", u, re.I):
                continue                                               # a listing page or an article, not one posting
            title = re.split(r"\s+(?:at|\||-|–)\s+" + re.escape(company) + r"\b|\s*\|\s*|\s+-\s+Careers", r.get("title") or "", flags=re.I)[0].strip()
            if not title or (want_intern and not re.search(r"intern|co-?op|summer", title, re.I)):
                continue
            if u in seen:
                continue
            seen.add(u)
            import hashlib
            out.append({"job_id": hashlib.sha1(f"web|{company}|{u}".lower().encode()).hexdigest()[:16],   # same shape as the job search
                        "company": company, "title": title[:160], "location": None, "locations": [], "apply_url": u, "url": u,
                        "source": "company careers site (web search)", "description": "", "description_source": None,
                        "posted": None, "warnings": ["requirements_not_read"], "employment_type": "internship" if want_intern else None})
    return out[:15]


def _tavily(q: str) -> list[dict]:
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        return []
    try:
        import httpx
        r = httpx.post("https://api.tavily.com/search", timeout=20, json={"api_key": key, "query": q, "max_results": 10})
        return (r.json() or {}).get("results") or [] if r.status_code < 400 else []
    except Exception:  # noqa: BLE001
        return []
