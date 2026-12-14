"""Deterministic clean-up, classification and de-duplication of job postings.

No LLM here: these rules decide what counts as the same job and what a source
explicitly states. Anything a rule cannot determine stays None (unknown).
"""
from __future__ import annotations

import html
import functools
import re
from collections.abc import Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .ats import parse_ats_url
from .models import JobPosting

_SOURCE_RANK = {"greenhouse": 0, "lever": 0, "ashby": 0, "smartrecruiters": 0, "workday": 1, "simplify": 2, "vanshb03": 2,
                "speedyapply_swe": 3, "speedyapply_ai": 3, "web": 3, "jobright": 4, "jobright_gh_swe": 5, "jobright_gh_data": 5,
                "jobright_gh_eng": 5}   # employer copies first; jobright last (its link is a jobright page, not the employer)


def html_to_text(value: str | None) -> str | None:
    if not value:
        return None
    text = html.unescape(html.unescape(value))
    text = re.sub(r"(?i)<\s*(br|/p|/li|/h\d|/div|/tr)\s*/?>", "\n", text)
    text = re.sub(r"(?i)<\s*li[^>]*>", "\n- ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip() or None


_INTERN = re.compile(r"\b(intern|internship|summer analyst|summer associate)\b", re.I)
_COOP = re.compile(r"\b(co-?op|cooperative education)\b", re.I)
_PART = re.compile(r"\bpart[- ]time\b", re.I)
_CONTRACT = re.compile(r"\b(contract|contractor|temporary|temp)\b", re.I)
_FULL = re.compile(r"\bfull[- ]time\b", re.I)


def employment_type(title: str, stated: str | None = None) -> str | None:
    """Classify from the title first (most reliable), then the source's stated type."""
    for text in (title, stated or ""):
        if _COOP.search(text):
            return "co-op"
        if _INTERN.search(text):
            return "internship"
    stated_l = (stated or "").lower()
    if _PART.search(stated_l):
        return "part-time"
    if _CONTRACT.search(stated_l):
        return "contract"
    if _FULL.search(stated_l) or stated_l in ("permanent", "regular"):
        return "full-time"
    return None


def work_arrangement(*texts: str | None) -> str | None:
    """Only explicit words count. 'Remote-friendly' in a description is not enough to call it remote."""
    joined = " | ".join(t for t in texts if t).lower()
    if not joined:
        return None
    if re.search(r"\bhybrid\b", joined):
        return "hybrid"
    if re.search(r"\b(fully remote|remote)\b", joined) and not re.search(r"\bnot remote\b|\bno remote\b", joined):
        return "remote"
    if re.search(r"\b(on-?site|in[- ]office|in person)\b", joined):
        return "onsite"
    return None


@functools.lru_cache(maxsize=200_000)      # titles, companies and places repeat thousands of times per search
def norm(text: str | None) -> str:
    text = (text or "").lower()
    text = re.sub(r"\(.*?\)", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


_TITLE_NOISE = re.compile(r"\b(20\d\d|summer|fall|spring|winter|new grad|university grad|i|ii|iii)\b")


def title_key(title: str) -> str:
    t = norm(title).replace("engineering", "engineer").replace("internship", "intern")
    return " ".join(_TITLE_NOISE.sub(" ", t).split())


_TRACKING = re.compile(r"^(utm|utm_.*|gh_src|source|src|ref|referrer|lever-source.*|lever-origin|ashby_jid_src|mode|iis|iisn)$", re.I)


def canonical_url(url: str | None) -> str | None:
    """Lower-case host/path, drop tracking parameters but KEEP identifying ones such as gh_jid.

    Many company career sites put the job id in the query string (…/job?gh_jid=123), so
    stripping the whole query would merge every job on that site into one.
    """
    if not url:
        return None
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False) if not _TRACKING.match(k)]
    path = re.sub(r"/(apply|application)/?$", "", parts.path.rstrip("/"))
    return urlunsplit(("https", (parts.hostname or "").lower(), path.lower(), urlencode(sorted(query)), ""))


def dedupe_keys(job: JobPosting) -> list[str]:
    """Keys that identify the same opening across sources (cross-postings)."""
    company = re.sub(r"\s+(jobs|careers|career site|hiring|recruiting)$", "", norm(job.company))   # "Bertelsmann-Jobs" = "Bertelsmann"
    keys = []
    for url in (job.apply_url, job.source_url):
        ref = parse_ats_url(url) if url else None
        if ref and ref.job_id:   # same ATS job regardless of host/path variant or tracking params
            keys.append(f"ats|{ref.kind}|{(ref.token or '').lower()}|{ref.job_id.lower()}")
    # placeholder requisition ids ("See Opening ID", "N/A") would merge a whole board into one job (Stripe, 730 -> 1)
    if job.requisition_id and re.search(r"\d", job.requisition_id) and len(job.requisition_id) <= 40:
        keys.append(f"req|{company}|{norm(job.requisition_id)}")
    for url in {canonical_url(job.apply_url), canonical_url(job.source_url)} - {None}:
        keys.append("url|" + url)
    loc = re.sub(r"\b(united states( of america)?|usa|us)\b", " ", norm(job.location))
    loc = re.sub(r"\bnyc\b", "new york", re.sub(r"\bsf\b", "san francisco", loc))
    seen_w: list[str] = []
    for w in loc.split():                                   # "New York, New York (NY)" = "NYC" = "new york"
        if len(w) > 2 and w not in seen_w:
            seen_w.append(w)
    loc = " ".join(seen_w)
    keys.append(f"tl|{company}|{title_key(job.title)}|{loc}")
    return keys


def _better(a: JobPosting, b: JobPosting) -> JobPosting:
    """Prefer an official ATS record with a full description over aggregator copies."""
    def score(j):
        return (_SOURCE_RANK.get(j.source, 9), 0 if j.has_description else 1, 0 if j.apply_url else 1)
    return a if score(a) <= score(b) else b


def dedupe(jobs: Iterable[JobPosting]) -> tuple[list[JobPosting], int]:
    """Return unique jobs (keeping the best copy) and the number of duplicates removed."""
    kept: list[JobPosting] = []
    index: dict[str, int] = {}
    dupes = 0
    for job in jobs:
        keys = dedupe_keys(job)
        hit = next((index[k] for k in keys if k in index), None)
        if hit is not None:
            mine, theirs = {k for k in keys if k.startswith("ats|")}, {k for k in dedupe_keys(kept[hit]) if k.startswith("ats|")}
            if mine and theirs and not mine & theirs:
                hit = None      # two different job ids on employer boards (Jane Street posts intern and full-time
                                # roles under one title and city) are two openings, not one
        if hit is None:
            kept.append(job)
            pos = len(kept) - 1
        else:
            dupes += 1
            best = _better(kept[hit], job)
            other = job if best is kept[hit] else kept[hit]
            # One opening posted in several cities: keep every location; keep any explicit
            # sponsorship note the other copy had (e.g. from a curated list).
            best.locations = list(dict.fromkeys([*best.locations, *other.locations]))
            best.sponsorship_note = best.sponsorship_note or other.sponsorship_note
            best.posted_at = best.posted_at or other.posted_at
            if not best.posted_ts and other.posted_ts:
                best.posted_ts, best.posted_ts_source = other.posted_ts, other.posted_ts_source
            # a curated INTERNSHIP list knows the type even when the employer's title omits 'Intern' (Jane Street)
            best.employment_type = best.employment_type or other.employment_type
            kept[hit] = best
            pos = hit
        for k in dedupe_keys(kept[pos]) + keys:
            index[k] = pos
    return kept, dupes
