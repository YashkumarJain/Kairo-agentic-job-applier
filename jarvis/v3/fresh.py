"""Kairo 24-Hour Jobs: the daily 6 AM (Pacific) run, verified posting times, and the server-side move at 24 hours.

Daily run (the hourly scheduler tick starts it once a day at or after 06:00 America/Los_Angeles, so it is DST-safe):
  1. search the internship feeds for postings from the last ~2 days (the same feeds and eligibility screen as Find jobs)
  2. VERIFY each posting time - the employer's ATS API time, else the posting page's own schema.org `datePosted`,
     else the job-list's listing time, else a web search ("posted 3 hours ago"), else the date the source states.
     A job whose posting time cannot be confirmed by any of these is NOT shown (it stays out of 24-Hour Jobs).
  3. keep postings from the last 24 hours, newest first, at most DAILY_CAP (40), skipping ones already on the board
  4. queue them (durable queue 'daily'): analyze, then build the tailored resume, ONE AT A TIME, through the same
     functions as the Analyze and Build resume buttons
  5. record what it found, skipped, built, failed and what the LLM calls cost (list prices)

24-hour rule (server-side): a job stays on 24-Hour Jobs until 24 hours after its verified posting time
(`fresh_until`). Then `expire()` takes it off (fresh=False) and its resume shows on the Resume page under Resume
Ready. expire() runs on every scheduler tick and before the board or the 24-hour list is returned, so the move does not
depend on the page being open."""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")
WINDOW_S = 24 * 3600
DAILY_HOUR = int(os.environ.get("DAILY_RUN_HOUR", "6"))
DAILY_CAP = int(os.environ.get("DAILY_CAP", "40"))
STATE = ("daily", "state")
UA = "Mozilla/5.0 (KairoJobSearch; personal job-search assistant)"
ATS_SOURCES = ("greenhouse api", "lever api", "ashby api", "smartrecruiters api")


# ---------------------------------------------------------------- time helpers
def parse_ts(v) -> float | None:
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v) / (1000 if v > 1e11 else 1)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def date_estimate(day: date, now: float) -> float:
    """A date with no time of day: count it as noon Pacific on that date (never later than now)."""
    noon = datetime(day.year, day.month, day.day, 12, tzinfo=PT).timestamp()
    return min(noon, now)


def next_run_at(now: float, paused: bool = False) -> float | None:
    if paused:
        return None
    d = datetime.fromtimestamp(now, PT)
    run = d.replace(hour=DAILY_HOUR, minute=0, second=0, microsecond=0)
    if d >= run:
        run = (run + timedelta(days=1)).replace(hour=DAILY_HOUR)     # zoneinfo keeps 06:00 local across DST changes
    return run.timestamp()


def due(state: dict, now: float) -> bool:
    """True once per Pacific day, at the first scheduler tick at or after 06:00."""
    if state.get("paused") or state.get("running"):
        return False
    d = datetime.fromtimestamp(now, PT)
    if d.hour < DAILY_HOUR:
        return False
    last = (state.get("last_run") or {}).get("started")
    return not last or datetime.fromtimestamp(float(last), PT).date() != d.date()


# ---------------------------------------------------------------- posting-time verification
_LD = re.compile(r'"datePosted"\s*:\s*"([^"]{8,40})"')
_META = re.compile(r'<meta[^>]+(?:property|name)="(?:article:published_time|og:published_time|datePosted)"[^>]+content="([^"]+)"', re.I)
_REL = re.compile(r"(?:posted|reposted|listed)?\s*(\d+|an?|one)\s*\+?\s*(minute|min|hour|hr|day)s?\s+ago|\b(posted|listed)\s+(today|yesterday)\b|\b(just posted)\b", re.I)


def _rel_ts(text: str, now: float) -> tuple[float, str] | None:
    m = _REL.search(text or "")
    if not m:
        return None
    if m.group(5):
        return now - 1800, "exact"
    if m.group(4):
        day = datetime.fromtimestamp(now, PT).date() - timedelta(days=0 if m.group(4).lower() == "today" else 1)
        return date_estimate(day, now), "date"
    n = 1 if m.group(1).lower() in ("a", "an", "one") else int(m.group(1))
    unit = m.group(2).lower()
    if unit.startswith("min"):
        return now - n * 60, "exact"
    if unit in ("hour", "hr"):
        return now - n * 3600, "exact"
    day = datetime.fromtimestamp(now - n * 86400, PT).date()
    return date_estimate(day, now), "date"


def _from_value(v: str, now: float) -> tuple[float, str] | None:
    ts = parse_ts(v)
    if ts is None:
        try:
            return date_estimate(date.fromisoformat(v[:10]), now), "date"
        except ValueError:
            return None
    has_time = bool(re.search(r"T\d{2}:\d{2}", v)) and not re.search(r"T00:00(:00)?(\.0+)?(Z|[+-]00:?00)?$", v)
    return (min(ts, now), "exact") if has_time else (date_estimate(datetime.fromtimestamp(ts, timezone.utc).date(), now), "date")


def page_date(url: str, fetch=None) -> tuple[str, str] | None:
    """(value, how) from the posting page itself: schema.org JobPosting datePosted or a published-time meta tag."""
    if not url:
        return None
    try:
        if fetch:
            html = fetch(url)
        else:
            import httpx
            r = httpx.get(url, headers={"User-Agent": UA}, timeout=12, follow_redirects=True)
            html = r.text if r.status_code < 400 else ""
    except Exception:  # noqa: BLE001
        return None
    m = _LD.search(html or "") or _META.search(html or "")
    return (m.group(1), "the posting page (schema.org datePosted)" if m.re is _LD else "the posting page (published time)") if m else None


def web_lookup(company: str, title: str, search=None) -> list[dict]:
    """Web search results ({title, url, content}) for this posting - Tavily, when its key is set."""
    if search:
        return search(company, title)
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        return []
    try:
        import httpx
        r = httpx.post("https://api.tavily.com/search", timeout=20, json={
            "api_key": key, "query": f'"{title}" {company} job posted', "max_results": 6, "search_depth": "basic"})
        return (r.json() or {}).get("results") or [] if r.status_code < 400 else []
    except Exception:  # noqa: BLE001
        return []


def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (s or "").lower()))


def verify_posting_time(job: dict, now: float | None = None, fetch=None, search=None, use_web: bool = True) -> dict | None:
    """{'ts', 'precision': 'exact'|'date', 'source'} for the job's posting time, or None when no source confirms it."""
    now = now or time.time()
    src = (job.get("posted_ts_source") or "").lower()
    if job.get("posted_ts") and src in ATS_SOURCES:                         # 1. the employer's ATS API
        ts = parse_ts(job["posted_ts"])
        if ts:
            return {"ts": min(ts, now), "precision": "exact", "source": f"employer's {src.replace(' api', '')} job board (API time)"}
    pd = page_date(job.get("apply_url"), fetch)                             # 2. the posting page itself
    if pd:
        got = _from_value(pd[0], now)
        if got:
            return {"ts": got[0], "precision": got[1], "source": pd[1]}
    if job.get("posted_ts"):                                                # 3. the job list's own listing time
        ts = parse_ts(job["posted_ts"])
        if ts:
            return {"ts": min(ts, now), "precision": "exact", "source": job.get("posted_ts_source") or "job list"}
    if use_web:                                                             # 4. the web: "posted 5 hours ago"
        c, t = _norm(job.get("company")), _norm(job.get("title"))
        for r in web_lookup(job.get("company") or "", job.get("title") or "", search):
            text = f"{r.get('title', '')} {r.get('content', '')}"
            nt = _norm(text)
            if c and c.split()[0] in nt and t and len(set(t.split()) & set(nt.split())) >= max(1, len(t.split()) // 2):
                got = _rel_ts(text, now)
                if got:
                    host = re.sub(r"^www\.", "", (re.findall(r"https?://([^/]+)", r.get("url") or "") or ["the web"])[0])
                    return {"ts": got[0], "precision": got[1], "source": f"web search ({host})"}
    if job.get("posted"):                                                   # 5. the date the source states
        try:
            return {"ts": date_estimate(date.fromisoformat(str(job["posted"])[:10]), now), "precision": "date",
                    "source": "date shown by the job source"}
        except ValueError:
            pass
    return None


# ---------------------------------------------------------------- 24-hour window (server-side)
def is_fresh(j: dict, now: float | None = None) -> bool:
    now = now or time.time()
    return bool(j.get("fresh")) and float(j.get("fresh_until") or 0) > now


def expire(b, bk: str, now: float | None = None) -> int:
    """Take jobs off 24-Hour Jobs once 24 hours have passed since their verified posting time."""
    now = now or time.time()
    n = 0
    for j in b.list_jobs(bk, limit=2000):
        if j.get("fresh") and float(j.get("fresh_until") or 0) <= now:
            b.update_job(bk, j["key"], {"fresh": False, "moved_at": now})
            n += 1
    return n


def fresh_jobs(b, bk: str, now: float | None = None) -> list[dict]:
    now = now or time.time()
    out = []
    apps = {a["key"]: a for a in b.list_applications(bk)}
    for j in b.list_jobs(bk, limit=2000):
        if not is_fresh(j, now):
            continue
        a = apps.get(j["key"])
        out.append({k: j.get(k) for k in ("key", "company", "title", "location", "apply_url", "family", "posted_ts", "posted_ts_source",
                                          "posted_precision", "fresh_until", "screening", "screening_reason", "analysis_state",
                                          "daily_run", "found_at", "origin")}
                   | {"stage": stage_of(j, a), "application": {**{k: (a or {}).get(k) for k in ("status", "ats_match", "quality", "resume_name", "applied_at", "applied_by")},
                                                               "apply": {k: ((a or {}).get("apply") or {}).get(k) for k in ("state", "reason", "at")},
                                                               "supervisor": {k: ((a or {}).get("supervisor") or {}).get(k) for k in ("decision", "reason", "concerns", "by")}} if a else None})
    return sorted(out, key=lambda x: -(parse_ts(x.get("posted_ts")) or 0))


def stage_of(j: dict, a: dict | None, q_item: dict | None = None) -> str:
    """Card state on 24-Hour Jobs, from real results only."""
    if a and a.get("status") in ("applied", "oa", "interview", "offer", "rejected"):
        return "applied"
    if a and a.get("resume_name"):
        return "ready"
    if j.get("screening") == "rejected":
        return "attention"
    if j.get("fresh_error") or j.get("screening") == "needs_review":
        return "attention"
    if j.get("screening") == "analyzed":
        from jarvis.v3 import fit
        return "building" if fit.assess(j, a)["level"] == "ok" else "attention"
    return "analyzing"


# ---------------------------------------------------------------- the daily run
def get_state(b, bk: str) -> dict:
    return b.doc_get(bk, *STATE) or {}


def set_state(b, bk: str, **fields) -> dict:
    st = get_state(b, bk)
    st.update(fields)
    b.doc_set(bk, *STATE, st)
    return st


def public_state(b, bk: str, now: float | None = None) -> dict:
    now = now or time.time()
    st = get_state(b, bk)
    lr = st.get("last_run") or {}
    busy = bool(st.get("running")) or (lr.get("state") in ("searching", "preparing", "analyzing", "building", "applying")
                                       and not lr.get("finished") and now - float(lr.get("started") or 0) < 3 * 3600)
    return {"paused": bool(st.get("paused")), "running": busy, "cap": DAILY_CAP, "hour_pt": DAILY_HOUR,
            "last_run": st.get("last_run"), "history": (st.get("history") or [])[-14:],
            "next_run": next_run_at(now, bool(st.get("paused"))), "now": now}


def search_recent(profile: dict, days: int = 2) -> dict:
    """The internship feeds + eligibility screen (same as Find jobs), limited to recent postings."""
    from jarvis.discovery.daily import PRIORITY, DailyCriteria, run
    c = DailyCriteria(families=list(PRIORITY), target=150, max_age_days=days, include_seen=True)
    return run(c, profile, None, False, None)          # mark_seen=False: the daily run never hides jobs from Find jobs


def select(found: list[dict], existing: dict, now: float, cap: int = DAILY_CAP, fetch=None, search=None,
           use_web: bool = True, resolver=None) -> tuple[list[dict], dict]:
    """Verify each posting time; keep the last 24 hours, newest first, not already on the board; at most cap."""
    from jarvis.board import job_key
    stats = {"found": len(found), "unverified": 0, "older": 0, "already": 0, "kept": 0, "capped": 0}
    keep = []
    for j in found:
        k = job_key(j.get("company", ""), j.get("title", ""))
        old = existing.get(k)
        if old and (old.get("analysis") or old.get("application") or old.get("fresh") or old.get("screening") == "rejected"):
            stats["already"] += 1
            continue
        v = verify_posting_time(j, now, fetch=fetch, search=search, use_web=use_web)
        if not v:
            stats["unverified"] += 1
            continue
        if now - v["ts"] > WINDOW_S:
            stats["older"] += 1
            continue
        keep.append({**j, "posted_ts": datetime.fromtimestamp(v["ts"], timezone.utc).isoformat(timespec="seconds"),
                     "posted_ts_source": v["source"], "posted_precision": v["precision"], "fresh": True,
                     "fresh_until": v["ts"] + WINDOW_S, "_ts": v["ts"]})
    keep.sort(key=lambda x: -x["_ts"])
    # the employer's own application page for every job (never a jobright / LinkedIn / Simplify page that needs a sign-in)
    from jarvis.v3 import official
    in_window = len(keep)
    pool = keep[:cap + 15]
    if resolver is not False:
        (resolver or official.fix_jobs)(pool)
    no_link = [x for x in pool if not x.get("apply_url")]
    keep = [x for x in pool if x.get("apply_url")]
    stats["no_official_link"] = len(no_link)
    stats["capped"] = max(0, in_window - len(no_link) - cap)
    keep = keep[:cap]
    stats["kept"] = len(keep)
    stats["_no_link"] = no_link
    for x in keep:
        x.pop("_ts", None)
    return keep, stats


async def run_daily(b, bk: str, profile: dict, by: str = "schedule", search_fn=None, fetch=None, search=None) -> dict:
    """Steps 1-3 here; step 4 is the durable 'daily' queue (one job at a time). Returns the run record."""
    from jarvis.board import job_key
    from jarvis.llm import router
    from jarvis.v3 import jobqueue as Q
    now = time.time()
    run_id = "daily-" + datetime.fromtimestamp(now, PT).strftime("%Y%m%d-%H%M") + "-" + uuid.uuid4().hex[:4]
    rec = {"id": run_id, "started": now, "by": by, "state": "searching"}
    await asyncio.to_thread(set_state, b, bk, running=True, last_run=rec)
    try:
        with router.meter() as mt:
            r = await asyncio.to_thread(search_fn or search_recent, profile)
            found = list(r.get("jobs") or [])
            existing = {j["key"]: j for j in await asyncio.to_thread(b.list_jobs, bk, 2000)}
            keep, stats = await asyncio.to_thread(select, found, existing, now, DAILY_CAP, fetch, search)
        no_link = stats.pop("_no_link", [])
        if no_link:                                       # kept on the Jobs board, in Needs Review, with the reason
            for j in no_link:
                j.update(fresh=False, origin="daily", origin_note=f"Daily run: {j.get('link_note')} - paste the employer's link")
            await asyncio.to_thread(b.save_jobs, bk, no_link, run_id, "needs_review")
        for j in keep:
            j["daily_run"] = run_id
            j["origin"] = "daily"
            j["origin_note"] = f"Daily run {datetime.fromtimestamp(now, PT).strftime('%b %d, %I:%M %p')} PT"
        if keep:
            await asyncio.to_thread(b.save_jobs, bk, keep, run_id, "pending")
            for j in keep:                                    # save_jobs keeps old values; make the fresh fields current
                await asyncio.to_thread(b.update_job, bk, job_key(j["company"], j["title"]), {
                    k: j[k] for k in ("posted_ts", "posted_ts_source", "posted_precision", "fresh", "fresh_until", "daily_run")})
            items = [{"key": job_key(j["company"], j["title"]), "label": f"{j['company']} - {j['title']}"} for j in keep]
            await asyncio.to_thread(Q.enqueue, b, bk, "daily", items, "Daily run: analyze + build resumes", by)
        rec.update(state="preparing" if keep else "done", stats=stats, blocked=len(r.get("blocked") or []),
                   search_cost=mt.as_dict(), finished=None if keep else time.time())
    except Exception as e:  # noqa: BLE001 - the page shows the real reason
        rec.update(state="failed", error=f"{type(e).__name__}: {str(e)[:200]}", finished=time.time())
    st = get_state(b, bk)
    hist = [h for h in (st.get("history") or []) if h.get("id") != run_id][-13:] + [rec]
    await asyncio.to_thread(set_state, b, bk, running=False, last_run=rec, history=hist)
    if rec["state"] == "preparing":
        Q.ensure_worker(b, bk, "daily")
    return rec


def finish_run(b, bk: str, q_summary: dict, items: list[dict]) -> None:
    """When the 'daily' queue is empty: totals and the measured cost go on the run record."""
    st = get_state(b, bk)
    rec = st.get("last_run") or {}
    if rec.get("state") != "preparing":
        return
    usd = sum(float(((it.get("result") or {}).get("cost") or {}).get("usd") or 0) for it in items)
    calls = sum(int(((it.get("result") or {}).get("cost") or {}).get("calls") or 0) for it in items)
    built = sum(1 for it in items if (it.get("result") or {}).get("built"))
    rec.update(state="done", finished=time.time(), built=built, failed=q_summary.get("failed", 0),
               prepare_cost={"usd": round(usd, 4), "calls": calls},
               total_usd=round(usd + float((rec.get("search_cost") or {}).get("usd") or 0), 4),
               usd_per_job=round(usd / max(1, len(items)), 4))
    hist = [h for h in (st.get("history") or []) if h.get("id") != rec.get("id")][-13:] + [rec]
    set_state(b, bk, last_run=rec, history=hist)
