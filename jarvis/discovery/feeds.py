"""Aggregator feeds for Agent 1 (job discovery). All are public and free, read the way a browser would.

Feed                         | What it gives                                   | Volume (2026-10-23)
-----------------------------|-------------------------------------------------|-------------------------------
simplify   (GitHub JSON)     | US internships, employer apply URL, date, terms | ~5,000 active, ~100 new / day
vanshb03   (GitHub JSON)     | community internship list, employer apply URL   | ~900
speedyapply (GitHub README)  | 2027 SWE and AI internship tables, age in days  | ~1,000 rows
jobright   (minisite pages)  | newest 50 US internships per category, with     | 50 x 7 categories / run
                             | H-1B / citizen-only / clearance flags           |
jobright-gh (GitHub README)  | daily SWE / data / engineering intern lists     | ~100 per list
intern-list.com is a front end for the same jobright data (an Airtable embed with no public API), so Jarvis reads
jobright's own public pages and GitHub lists instead of scraping the embed.

Every feed returns JobPosting leads (verification='listed_by_aggregator'). Full descriptions come later from the
employer's ATS (enrich.py) or, for jobright-only leads, from the jobright job page (fetch_jobright_detail)."""
from __future__ import annotations

import html
import json
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .connectors import USER_AGENT, SourceError, http_json
from .models import JobPosting
from .normalize import employment_type as classify_type

RAW = "https://raw.githubusercontent.com"
FEEDS = {
    "simplify": f"{RAW}/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
    "simplify_newgrad": f"{RAW}/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    "vanshb03": f"{RAW}/vanshb03/Summer2027-Internships/dev/.github/scripts/listings.json",
    "speedyapply_swe": f"{RAW}/speedyapply/2027-SWE-College-Jobs/main/README.md",
    "speedyapply_ai": f"{RAW}/speedyapply/2027-AI-College-Jobs/main/README.md",
    "jobright_gh_swe": f"{RAW}/jobright-ai/2026-Software-Engineer-Internship/master/README.md",
    "jobright_gh_data": f"{RAW}/jobright-ai/2026-Data-Analysis-Internship/master/README.md",
    "jobright_gh_eng": f"{RAW}/jobright-ai/2026-Engineer-Internship/master/README.md",
}
JOBRIGHT_CATEGORIES = ["swe", "ml_ai", "data_analysis", "data_engineer", "engineering_development", "cyber_security",
                       "consulting"]
_CACHE: dict[str, tuple[float, object]] = {}
CACHE_SECONDS = 1800


def _get_text(url: str, timeout: float = 40) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(30 * 1024 * 1024).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        raise SourceError("feed_unreachable", f"{type(e).__name__} {url}") from e


def _cached(key: str, loader):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    val = loader()
    _CACHE[key] = (time.time(), val)
    return val


def _epoch_ts(v) -> str | None:
    try:
        v = int(v)
        if v > 10 ** 11:
            v //= 1000
        return datetime.fromtimestamp(v, tz=timezone.utc).isoformat(timespec="seconds") if v else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _epoch_date(v) -> str | None:
    try:
        v = int(v)
        if v > 10 ** 11:          # milliseconds
            v //= 1000
        return datetime.fromtimestamp(v, tz=timezone.utc).date().isoformat() if v else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


# ------------------------------------------------------------------ simplify-style JSON (Simplify, vanshb03)
def parse_listings_json(raw: list, source: str, default_type: str = "internship") -> list[JobPosting]:
    out = []
    for it in raw if isinstance(raw, list) else []:
        if not isinstance(it, dict) or not it.get("active") or it.get("is_visible") is False:
            continue
        url, title, company = it.get("url"), it.get("title"), it.get("company_name")
        if not (url and title and company and str(url).startswith("http")):
            continue
        sp = it.get("sponsorship")
        locs = [x for x in it.get("locations") or [] if isinstance(x, str) and x.strip()]
        terms = [t for t in it.get("terms") or ([it["season"]] if it.get("season") else []) if t and t != "N/A"]
        out.append(JobPosting(source=source, company=company.strip(), title=title.strip(), source_url=url, apply_url=url,
                              location="; ".join(locs) or None, locations=locs,
                              employment_type=classify_type(title) or default_type, posted_at=_epoch_date(it.get("date_posted")),
                              posted_ts=_epoch_ts(it.get("date_posted")), posted_ts_source=f"{source} listing",
                              sponsorship_note=sp if sp and sp != "Other" else None,
                              department="; ".join([it.get("category") or "", *terms]).strip("; ") or None,
                              verification="listed_by_aggregator"))
    return out


# ------------------------------------------------------------------ markdown tables (speedyapply, jobright GitHub)
_A = re.compile(r'<a href="([^"]+)"')
_MDLINK = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")


def _cell_text(c: str) -> str:
    c = _MDLINK.sub(lambda m: m.group(1), c)
    return html.unescape(re.sub(r"<[^>]+>|\*\*", "", c)).strip()


def _cell_url(c: str) -> str | None:
    m = _A.search(c) or _MDLINK.search(c)
    if not m:
        return None
    u = m.group(1) if m.re is _A else m.group(2)
    return u if u.startswith("http") else None


def parse_markdown_tables(md: str, source: str) -> list[JobPosting]:
    """Rows of `| Company | Position | Location | ... | Posting/link | Age or Date |` tables."""
    out, head = [], None
    today = datetime.now(timezone.utc).date()
    for line in md.splitlines():
        if not line.startswith("|"):
            head = None if not line.strip() else head
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        low = [c.lower() for c in cells]
        if "company" in low[0] and any("position" in x or "role" in x or "job" in x for x in low[1:3]):
            head = low
            continue
        if head is None or set(cells[0]) <= set("-: "):
            continue
        row = dict(zip(head, cells))
        company = _cell_text(cells[0])
        title = _cell_text(cells[1])
        loc = _cell_text(row.get("location", ""))
        link = None
        for c in reversed(cells):
            link = _cell_url(c)
            if link and "imgur" not in link:
                break
        if not link and len(cells) > 1:
            link = _cell_url(cells[1])
        if not (company and title and link) or company in ("↳",):
            continue
        posted = None
        age = row.get("age") or row.get("date posted") or row.get("date") or ""
        m = re.match(r"(\d+)\s*d", age.strip())
        if m:
            posted = (today - timedelta(days=int(m.group(1)))).isoformat()
        else:
            m = re.match(r"([A-Z][a-z]{2})\s+(\d{1,2})", age.strip())
            if m:
                try:
                    d = datetime.strptime(f"{m.group(1)} {m.group(2)} {today.year}", "%b %d %Y").date()
                    posted = (d if d <= today else d.replace(year=today.year - 1)).isoformat()
                except ValueError:
                    posted = None
        locs = [x.strip() for x in re.split(r"<br\s*/?>|;|\n", loc) if x.strip()]
        out.append(JobPosting(source=source, company=company, title=title, source_url=link, apply_url=link,
                              location=loc or None, locations=locs, employment_type=classify_type(title) or "internship",
                              posted_at=posted, verification="listed_by_aggregator"))
    return out


# ------------------------------------------------------------------ jobright minisite pages (server-rendered JSON)
_NEXT = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def _sponsor_note(flag) -> str | None:
    f = str(flag or "").lower()
    return {"yes": "Offers Sponsorship", "true": "Offers Sponsorship", "no": "Does Not Offer Sponsorship",
            "false": "Does Not Offer Sponsorship"}.get(f)


def parse_jobright_minisite(page_html: str, category: str) -> list[JobPosting]:
    m = _NEXT.search(page_html or "")
    if not m:
        return []
    jobs = (json.loads(m.group(1)).get("props", {}).get("pageProps", {}) or {}).get("initialJobs") or []
    out = []
    for j in jobs:
        if not j.get("title") or not j.get("company") or not j.get("applyUrl"):
            continue
        locs = [x.strip() for x in (j.get("location") or "").split(";") if x.strip()]
        url = j["applyUrl"].split("?")[0]
        out.append(JobPosting(source="jobright", company=j["company"].strip(), title=j["title"].strip(), source_url=url,
                              apply_url=url, requisition_id=j.get("id"), location="; ".join(locs) or None, locations=locs,
                              work_arrangement=(j.get("workModel") or "").lower().replace("on site", "onsite") or None,
                              employment_type="internship", posted_at=_epoch_date(j.get("postedDate")), salary=j.get("salary"),
                              posted_ts=_epoch_ts(j.get("postedDate")), posted_ts_source="jobright listing",
                              sponsorship_note=_sponsor_note(j.get("h1bSponsored")),
                              description_text=("Qualifications:\n" + j["qualifications"]) if j.get("qualifications") else None,
                              department=f"jobright:{category}; hire {j.get('hireTime') or ''}".strip(),
                              verification="listed_by_aggregator"))
    return out


def fetch_jobright_detail(job: JobPosting) -> str:
    """Fill a jobright lead's description from its public job page (summary, responsibilities, qualifications and
    the page's own citizen-only / clearance / H-1B flags). Returns 'ok' or an error category."""
    try:
        page = _get_text(job.source_url, timeout=25)
        m = _NEXT.search(page)
        jr = ((json.loads(m.group(1))["props"]["pageProps"].get("dataSource") or {}).get("jobResult") or {}) if m else {}
    except Exception:  # noqa: BLE001
        return "page_unreadable"
    if not jr:
        return "page_unreadable"
    q = jr.get("qualifications") or {}
    parts = [jr.get("jobSummary") or ""]
    if jr.get("coreResponsibilities"):
        parts.append("Responsibilities:\n" + "\n".join(f"- {x}" for x in jr["coreResponsibilities"]))
    if isinstance(q, dict):
        for k, label in (("mustHave", "Required qualifications"), ("preferredHave", "Preferred qualifications")):
            if q.get(k):
                parts.append(f"{label}:\n" + "\n".join(f"- {x}" for x in q[k]))
    flags = []
    if jr.get("isCitizenOnly"):
        flags.append("U.S. citizenship is required for this role.")
    if jr.get("isClearanceRequired"):
        flags.append("An active U.S. security clearance is required.")
    if jr.get("isH1bSponsor") is True:
        job.sponsorship_note = job.sponsorship_note or "Employer has sponsored H-1B (jobright flag)"
    text = "\n\n".join(p for p in parts + flags if p)
    if len(text) < 200:
        return "empty"
    job.description_text = text
    job.posted_at = job.posted_at or (jr.get("publishTime") or "")[:10] or None
    return "ok"


# ------------------------------------------------------------------ collect everything
def load_feed(name: str) -> list[JobPosting]:
    url = FEEDS[name]
    if url.endswith(".json"):
        raw = _cached(name, lambda: http_json(url, timeout=90))
        return parse_listings_json(raw, name.split("_")[0] if name != "simplify_newgrad" else "simplify",
                                   "full-time" if "newgrad" in name else "internship")
    md = _cached(name, lambda: _get_text(url))
    return parse_markdown_tables(md, name)


def load_jobright(category: str, kind: str = "intern") -> list[JobPosting]:
    url = f"https://jobright.ai/minisites-jobs/{kind}/us/{category}"
    return parse_jobright_minisite(_cached(url, lambda: _get_text(url)), category)


def collect(employment: str = "internship", workers: int = 12) -> tuple[list[JobPosting], dict]:
    """All feeds in parallel. Returns (leads, per-feed stats); one failing feed never stops the others."""
    names = [n for n in FEEDS if ("newgrad" in n) == (employment == "full-time")]
    if employment == "full-time":
        names = ["simplify_newgrad"]
    tasks = [(n, (lambda n=n: load_feed(n))) for n in names]
    tasks += [(f"jobright:{c}", (lambda c=c: load_jobright(c, "newgrad" if employment == "full-time" else "intern")))
              for c in JOBRIGHT_CATEGORIES]
    stats, leads = {}, []
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {name: pool.submit(fn) for name, fn in tasks}
        for name, f in futs.items():
            try:
                got = f.result()
                leads.extend(got)
                stats[name] = {"leads": len(got)}
            except Exception as e:  # noqa: BLE001
                stats[name] = {"leads": 0, "error": getattr(e, "category", type(e).__name__)}
    stats["_elapsed_s"] = round(time.perf_counter() - t0, 1)
    return leads, stats
