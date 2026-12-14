"""Curated public listings (SimplifyJobs GitHub repositories) as a discovery source.

These are community-maintained lists with direct application links, updated daily. Jarvis
uses them two ways:
1. as leads ("listed_by_aggregator") with posting date, locations and any explicit
   sponsorship note;
2. to find employer ATS boards we do not know yet, which are then read directly so the
   final record has the employer's full description and official apply URL.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from .connectors import http_json
from .models import JobPosting
from .normalize import employment_type as classify_type

LISTS = {
    "internships": "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
    "new_grad": "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
}
_CACHE: dict[str, tuple[float, list]] = {}
CACHE_SECONDS = 3600


def fetch_list(name: str) -> list:
    cached = _CACHE.get(name)
    if cached and time.time() - cached[0] < CACHE_SECONDS:
        return cached[1]
    data = http_json(LISTS[name], timeout=60)
    data = data if isinstance(data, list) else []
    _CACHE[name] = (time.time(), data)
    return data


def parse_list(raw: list, name: str) -> list[JobPosting]:
    jobs = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not item.get("active") or item.get("is_visible") is False:
            continue
        url, title, company = item.get("url"), item.get("title"), item.get("company_name")
        if not (url and title and company and str(url).startswith("http")):
            continue
        posted = item.get("date_posted")
        try:
            posted_at = datetime.fromtimestamp(int(posted), tz=timezone.utc).date().isoformat() if posted else None
        except (ValueError, OverflowError, OSError):
            posted_at = None
        sponsorship = item.get("sponsorship")
        locations = [x for x in item.get("locations") or [] if isinstance(x, str) and x.strip()]
        default_type = "internship" if name == "internships" else "full-time"
        jobs.append(JobPosting(
            source="simplify",
            company=company.strip(),
            title=title.strip(),
            source_url=url,
            apply_url=url,
            location="; ".join(locations) or None,
            locations=locations,
            employment_type=classify_type(title) or default_type,
            posted_at=posted_at,
            sponsorship_note=sponsorship if sponsorship and sponsorship != "Other" else None,
            department=item.get("category"),
            verification="listed_by_aggregator",
        ))
    return jobs
