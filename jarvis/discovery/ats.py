"""Recognise employer applicant-tracking-system (ATS) URLs.

Used two ways:
1. Turn any link (from Tavily, a curated list, or the user) into a structured
   source we can query directly, e.g. a Greenhouse board token + job id.
2. Grow the company registry: every new board token we see becomes a board we
   can list in full next time, instead of relying on web search again.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit


@dataclass(frozen=True)
class AtsRef:
    kind: str                 # greenhouse | lever | ashby | smartrecruiters | workday
    token: str | None         # board token / site / org / company identifier
    job_id: str | None = None
    workday_host: str | None = None   # e.g. nvidia.wd5.myworkdayjobs.com
    workday_site: str | None = None   # e.g. NVIDIAExternalCareerSite

    @property
    def board_key(self) -> str | None:
        if not self.token:
            return None
        if self.kind == "workday":
            return f"workday:{self.workday_host}/{self.workday_site}"
        return f"{self.kind}:{self.token.lower()}"


_TOKEN = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}"
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_LOCALE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")


def parse_ats_url(url: str) -> AtsRef | None:
    """Return an AtsRef for a recognised ATS URL, else None. Never raises."""
    try:
        parts = urlsplit(url.strip())
    except (ValueError, AttributeError):
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname.lower()
    segs = [s for s in parts.path.split("/") if s]
    query = parse_qs(parts.query)

    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io", "boards.eu.greenhouse.io", "job-boards.eu.greenhouse.io"):
        if segs[:1] == ["embed"]:  # /embed/job_app?for=token&token=id
            token = (query.get("for") or [None])[0]
            job = (query.get("token") or [None])[0]
            if token:
                return AtsRef("greenhouse", token, job if job and job.isdigit() else None)
            # /embed/job_app?token=<id> without the board name: the board is found from the company name later
            return AtsRef("greenhouse", None, job) if job and job.isdigit() else None
        if segs and re.fullmatch(_TOKEN, segs[0]):
            job = segs[2] if len(segs) >= 3 and segs[1] == "jobs" and segs[2].isdigit() else None
            job = job or (query.get("gh_jid") or [None])[0]
            return AtsRef("greenhouse", segs[0], job)
        return None
    if "gh_jid" in query and query["gh_jid"][0].isdigit():
        # Company-hosted careers page backed by Greenhouse; board token unknown from the URL.
        return AtsRef("greenhouse", None, query["gh_jid"][0])

    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        if segs and re.fullmatch(_TOKEN, segs[0]):
            job = segs[1] if len(segs) >= 2 and re.fullmatch(_UUID, segs[1]) else None
            return AtsRef("lever", segs[0], job)
        return None

    if host == "jobs.ashbyhq.com":
        if segs and re.fullmatch(_TOKEN, segs[0]):
            job = segs[1] if len(segs) >= 2 and re.fullmatch(_UUID, segs[1]) else None
            return AtsRef("ashby", segs[0], job)
        return None

    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"):
        if segs and re.fullmatch(_TOKEN, segs[0]):
            job = None
            if len(segs) >= 2:
                m = re.match(r"^(\d{6,})", segs[1])
                job = m.group(1) if m else None
            return AtsRef("smartrecruiters", segs[0], job)
        return None

    m = re.fullmatch(r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com", host)
    if m:
        rest = segs[1:] if segs and _LOCALE.match(segs[0]) else segs
        if not rest:
            return None
        site = rest[0]
        job = None
        if "job" in rest:
            tail = rest[-1]
            jm = re.search(r"_([A-Za-z0-9-]+)$", tail)
            job = jm.group(1) if jm else None
        return AtsRef("workday", m.group(1), job, workday_host=host, workday_site=site)
    return None


def canonical_apply_url(ref: AtsRef) -> str | None:
    """Official employer application URL for a parsed reference (None when not derivable)."""
    if not ref.token or not ref.job_id:
        return None
    if ref.kind == "greenhouse":
        return f"https://job-boards.greenhouse.io/{ref.token}/jobs/{ref.job_id}"
    if ref.kind == "lever":
        return f"https://jobs.lever.co/{ref.token}/{ref.job_id}"
    if ref.kind == "ashby":
        return f"https://jobs.ashbyhq.com/{ref.token}/{ref.job_id}"
    if ref.kind == "smartrecruiters":
        return f"https://jobs.smartrecruiters.com/{ref.token}/{ref.job_id}"
    return None  # Workday URLs carry location/title slugs; keep the original URL.
