"""Fill in full job descriptions for the jobs a search keeps.

Board listings from Workday and SmartRecruiters, and curated-list leads, arrive without a
description. Analysis needs the full text, so this step reads each one from the employer's
own system. Pages on sites with no public API (company-built career sites) are left for the
page reader (Tavily Extract) and marked, never guessed.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .ats import canonical_apply_url, parse_ats_url
from .connectors import (GREENHOUSE_API, LEVER_API, SourceError, fetch_ashby, fill_smartrecruiters_description,
                         fill_workday_description, http_json, parse_greenhouse, parse_lever)
from .models import JobPosting


def _upgrade(job: JobPosting, official: JobPosting) -> None:
    """Copy the employer's own record onto a lead, keeping explicit notes the lead had."""
    note, posted, locations = job.sponsorship_note, job.posted_at, job.locations
    if not job.title and official.title:          # a bare URL (e.g. from web search) learns its title here
        job.title = official.title
    if official.company and (not job.company or job.company == job.company_token):
        job.company = official.company
    for name in ("description_html", "description_text", "requisition_id", "work_arrangement", "salary",
                 "department", "updated_at", "company_token"):
        value = getattr(official, name)
        if value:
            setattr(job, name, value)
    job.apply_url = official.apply_url or job.apply_url
    job.posted_at = official.posted_at or posted
    if official.posted_ts:                       # the employer's own timestamp beats an aggregator's listing time
        job.posted_ts, job.posted_ts_source = official.posted_ts, official.posted_ts_source
    job.locations = list(dict.fromkeys([*official.locations, *locations]))
    job.sponsorship_note = note or official.sponsorship_note
    job.verification = "verified_ats"


def enrich_one(job: JobPosting) -> str:
    """Return 'ok', 'already', 'needs_page_read' or an error category."""
    if job.has_description:
        return "already"
    try:
        if job.source == "workday":
            fill_workday_description(job)
            return "ok" if job.has_description else "empty"
        if job.source == "smartrecruiters":
            fill_smartrecruiters_description(job)
            return "ok" if job.has_description else "empty"
        ref = parse_ats_url(job.apply_url or job.source_url)
        if not ref or not ref.job_id:
            return "needs_page_read"
        if ref.kind == "greenhouse" and ref.token:
            raw = http_json(f"{GREENHOUSE_API}/{ref.token}/jobs/{ref.job_id}")
            found = parse_greenhouse({"jobs": [raw]}, ref.token, job.company)
        elif ref.kind == "lever" and ref.token:
            raw = http_json(f"{LEVER_API}/{ref.token}/{ref.job_id}?mode=json")
            found = parse_lever([raw], ref.token, job.company)
        elif ref.kind == "ashby" and ref.token:
            found = [j for j in fetch_ashby(ref.token, job.company) if j.requisition_id == ref.job_id]
        elif ref.kind == "workday":
            job.company_token = f"{ref.workday_host}/{ref.workday_site}"
            job.source_url = job.source_url.split("?")[0]
            fill_workday_description(job)
            job.verification = "verified_ats" if job.has_description else job.verification
            return "ok" if job.has_description else "empty"
        elif ref.kind == "smartrecruiters" and ref.token:
            job.company_token = ref.token
            job.source_url = canonical_apply_url(ref) or job.source_url
            fill_smartrecruiters_description(job)
            return "ok" if job.has_description else "empty"
        else:
            return "needs_page_read"
        if not found:
            return "not_found_on_board"   # likely closed or moved
        _upgrade(job, found[0])
        return "ok"
    except SourceError as exc:
        return exc.category
    except Exception:
        return "unexpected_error"


def enrich(jobs: list[JobPosting], workers: int = 12) -> dict[str, int]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(enrich_one, jobs))
    counts: dict[str, int] = {}
    for outcome in outcomes:
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
