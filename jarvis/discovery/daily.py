"""Agent 1 daily run: 70-80 relevant, eligibility-screened internships in one call.

    feeds (7 public lists, parallel)  ->  dedupe  ->  hard filters (US, internship, 2027, target role family, not seen)
      ->  title / list-flag pre-screen (undergrad-only, PhD-only, MBA, citizenship-only)  ->  rank
      ->  fetch full descriptions for the best ~2.5 x target in parallel (employer ATS APIs, jobright job pages)
      ->  eligibility engine on every description (same rules as Agent 2)  ->  top `target` eligible jobs

Nothing is guessed: a job whose description could not be read is returned only in the 'unscreened' list, never as
eligible. Each run remembers what it returned (seen store), so the next run brings new jobs instead of repeats."""
from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .enrich import enrich_one
from .feeds import collect, fetch_jobright_detail
from .models import JobPosting
from .normalize import dedupe, norm
from .search import location_status

ROOT = Path(__file__).resolve().parents[2]
PRIORITY = ["fde", "ai", "swe", "data_science", "data_eng", "fullstack", "quant"]
_OFF_TERM = re.compile(r"\b(fall|autumn|winter|spring)\s*(20\d\d)?\b(?!\s*/?\s*summer)|\bco-?op\b", re.I)
_PAST = re.compile(r"\b(2024|2025|2026)\b(?!\s*[-–/]\s*2027)")
_NOT_FOR_MS = re.compile(r"\bph\.?d\b|\bmba\b|\bundergrad(uate)?\b|\bsophomore|\bfreshman|\bfirst[- ]year\b|\bexplore\b|"
                         r"\bhigh school\b|\bbs/ms\b(?!.*ms)|\bbachelor'?s?\b(?!.*master)", re.I)
_SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|manager|director|head)\b", re.I)


@dataclass
class DailyCriteria:
    families: list[str] = field(default_factory=lambda: list(PRIORITY))
    employment: str = "internship"
    target: int = 80
    max_age_days: int = 21
    include_seen: bool = False
    want_terms: tuple = ("summer 2027",)
    fetch_budget_s: float = 75.0
    read_factor: float = 4.0
    workers: int = 32


def seen_path() -> Path:
    return Path(os.environ.get("JARVIS_SEEN_PATH") or ROOT / "private/seen_jobs.json")


def load_seen(path: Path | None = None) -> dict:
    try:
        return json.loads((path or seen_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_seen(seen: dict, path: Path | None = None) -> None:
    p = path or seen_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(seen, indent=0), encoding="utf-8")
    except OSError:
        pass                     # read-only deployments simply do not remember


def seen_key(j: JobPosting) -> str:
    return f"{norm(j.company)}|{norm(j.title)}"


def _age_days(j: JobPosting, today: date) -> int | None:
    try:
        return (today - date.fromisoformat((j.posted_at or "")[:10])).days
    except ValueError:
        return None


def prefilter(j: JobPosting, c: DailyCriteria, today: date) -> str | None:
    """Reason a lead is dropped before any description is read, or None to keep it."""
    from jarvis.resume.role_framing import family_of
    t = j.title or ""
    if c.employment == "internship" and j.employment_type not in ("internship", None) and not re.search(r"\bintern", t, re.I):
        return "not_internship"
    if location_status(j, ["United States"]) == "not_matched":
        return "not_us"
    fam = family_of(t)
    if fam not in c.families:
        return "role_not_targeted"
    if _SENIOR.search(t) and not re.search(r"\bintern", t, re.I):
        return "senior"
    terms = (j.department or "") + " " + t
    if _PAST.search(t) or re.search(r"\bsummer 2026\b", terms, re.I) and not re.search(r"2027", terms):
        return "past_term"
    if _OFF_TERM.search(t) and not re.search(r"summer", t, re.I):
        return "off_term"
    if _NOT_FOR_MS.search(t) and not re.search(r"\bmaster|\bms\b|\bgraduate\b", t, re.I):
        return "degree_title"
    note = (j.sponsorship_note or "").lower()
    if "citizenship is required" in note:
        return "list_flag_citizenship"
    if "does not offer sponsorship" in note:
        return "list_flag_no_sponsorship"
    age = _age_days(j, today)
    if age is not None and age > c.max_age_days:
        return "too_old"
    return None


def score(j: JobPosting, today: date) -> float:
    from jarvis.resume.role_framing import family_of
    fam = family_of(j.title) or "swe"
    s = 3.0 - 0.35 * PRIORITY.index(fam) if fam in PRIORITY else 0.0
    age = _age_days(j, today)
    s += 2.0 * max(0.0, 1 - (age if age is not None else 30) / 30)          # newer first
    s += 1.0 if "summer 2027" in ((j.department or "") + " " + j.title).lower() else 0.0
    s += 0.8 if (j.sponsorship_note or "").lower().startswith(("offers", "employer has sponsored")) else 0.0
    s += 0.5 if j.source in ("simplify", "vanshb03", "greenhouse", "lever", "ashby") else 0.0
    return s


def _read_description(j: JobPosting) -> str:
    if j.has_description and j.source != "jobright":
        return "already"
    if j.source.startswith("jobright"):
        return fetch_jobright_detail(j) if "jobright.ai/jobs/info" in j.source_url else "needs_page_read"
    return enrich_one(j)


def run(c: DailyCriteria | None = None, profile: dict | None = None, today: date | None = None, mark_seen: bool = True,
        seen_file: Path | None = None) -> dict:
    """Returns {"jobs": [...eligible...], "unscreened": [...], "blocked": [...], "stats": {...}}."""
    from jarvis.analysis.eligibility import check
    from jarvis.analysis.keywords import extract_job_keywords
    from jarvis.resume.role_framing import family_of
    c = c or DailyCriteria()
    return _run(c, profile, today, mark_seen, Path(seen_file) if seen_file else None)


def _run(c: DailyCriteria, profile: dict | None, today: date | None, mark_seen: bool, seen_file: Path | None) -> dict:
    from jarvis.analysis.eligibility import check
    from jarvis.analysis.keywords import extract_job_keywords
    from jarvis.resume.role_framing import family_of
    today = today or datetime.now(timezone.utc).date()
    answers = (profile or {}).get("eligibility_profile") or {}
    t0 = time.perf_counter()
    leads, feed_stats = collect(c.employment)
    unique, dupes = dedupe(leads)
    seen = load_seen(seen_file)
    drop: dict[str, int] = {}
    pool = []
    for j in unique:
        why = prefilter(j, c, today)
        if why is None and not c.include_seen and seen_key(j) in seen:
            why = "already_sent"
        if why:
            drop[why] = drop.get(why, 0) + 1
        else:
            pool.append(j)
    pool.sort(key=lambda j: -score(j, today))
    to_read = pool[: int(c.target * c.read_factor)]
    read_status: dict[str, int] = {}
    deadline = time.perf_counter() + c.fetch_budget_s
    with ThreadPoolExecutor(max_workers=c.workers) as ex:
        futs = {ex.submit(_read_description, j): j for j in to_read}
        for f in as_completed(futs):
            try:
                st = f.result(timeout=max(1.0, deadline - time.perf_counter()))
            except Exception:  # noqa: BLE001
                st = "timeout"
            read_status[st] = read_status.get(st, 0) + 1
    eligible, blocked, unscreened = [], [], []
    for j in to_read:
        fam = family_of(j.title)
        rec = {"company": j.company, "title": j.title, "family": fam, "location": j.location, "posted": j.posted_at,
               "posted_ts": j.posted_ts, "posted_ts_source": j.posted_ts_source,
               "apply_url": j.apply_url or j.source_url, "source": j.source, "job_id": j.job_id,
               "sponsorship_note": j.sponsorship_note, "salary": j.salary}
        age = _age_days(j, today)
        if age is not None and age > c.max_age_days:     # the employer's own date can be older than the list's
            continue
        if not j.has_description:
            unscreened.append({**rec, "why": "description could not be read automatically - open the link"})
            continue
        r = check(f"{j.title}\n{j.description_text}", answers, title=j.title)
        rec["eligibility"] = r["status"]
        rec["findings"] = [{"rule": f["rule"], "severity": f["severity"], "quote": f["quote"][:240]} for f in r["findings"]
                           if f["rule"] != "profile_incomplete"]
        if r["status"] == "blocked":
            rec["description"] = j.description_text[:6000]          # kept so the screening decision can be inspected
            blocked.append(rec)
            continue
        kws = extract_job_keywords(j.description_text, j.title)
        rec["top_keywords"] = [k["skill"] for k in kws if k["kind"] == "hard"][:12]
        rec["warnings"] = [f["rule"] for f in r["findings"] if f["severity"] == "warn"]
        if j.source.startswith("jobright"):      # jobright pages give a summary, which can leave out sponsorship lines
            rec["warnings"].append("screened_from_summary")
        rec["description"] = j.description_text[:12000]
        eligible.append(rec)
    merged, at = [], {}
    for rec in eligible:              # one card per company + title; the extra cities go into its location list
        k = f"{norm(rec['company'])}|{norm(rec['title'])}"
        if k in at:
            m = merged[at[k]]
            m["location"] = "; ".join(dict.fromkeys([*(m["location"] or "").split("; "), *(rec["location"] or "").split("; ")])).strip("; ")
            continue
        at[k] = len(merged)
        merged.append(rec)
    eligible = merged[: c.target]
    if mark_seen and eligible:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for rec in eligible:
            seen[f"{norm(rec['company'])}|{norm(rec['title'])}"] = now
        save_seen(seen, seen_file)
    fams: dict[str, int] = {}
    for rec in eligible:
        fams[rec["family"]] = fams.get(rec["family"], 0) + 1
    stats = {"feeds": feed_stats, "leads": len(leads), "unique": len(unique), "duplicates_removed": dupes,
             "dropped_before_reading": drop, "candidates": len(pool), "descriptions_read": read_status,
             "eligible": len(eligible), "blocked_after_reading": len(blocked), "unscreened": len(unscreened),
             "by_family": fams, "elapsed_s": round(time.perf_counter() - t0, 1)}
    return {"jobs": eligible, "unscreened": unscreened, "blocked": blocked, "stats": stats}
