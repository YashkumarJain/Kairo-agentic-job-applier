"""Direct connectors to public employer job-board APIs.

Status per source (honest):
- greenhouse      fully automated  - documented public Job Board API, full descriptions in one call
- lever           fully automated  - public postings API, full descriptions, pagination
- ashby           fully automated  - public posting API, full descriptions
- smartrecruiters fully automated  - public postings API; descriptions need one extra call per posting
- workday         assisted         - undocumented JSON endpoint behind each tenant's career site;
                                     works for many tenants but can change or be blocked without notice

Each source has a pure ``parse_*`` function (tested offline with fixtures) and a
``fetch_*`` function that does the HTTP call. HTTP uses only the standard library
so this module has no third-party dependencies.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from .models import JobPosting
from .normalize import employment_type, html_to_text, work_arrangement

USER_AGENT = "JarvisJobSearch/2.0 (personal job-search assistant; contact via GitHub YashkumarJain)"
MAX_BYTES = 15 * 1024 * 1024


class SourceError(Exception):
    """A source could not be read. ``category`` is safe to show and log."""

    def __init__(self, category: str, detail: str = ""):
        super().__init__(f"{category}: {detail}"[:300])
        self.category = category


def http_json(url: str, *, method: str = "GET", body: dict | None = None, timeout: float = 20,
              retries: int = 2) -> object:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise SourceError("response_too_large")
                return json.loads(raw.decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise SourceError("board_not_found", url) from exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise SourceError("http_error", f"{exc.code} {url}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt < retries:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise SourceError("network_error", str(exc)) from exc
        except json.JSONDecodeError as exc:
            raise SourceError("malformed_response", url) from exc
    raise SourceError("network_error", url)


def _iso_date(value) -> str | None:
    """Return YYYY-MM-DD for ISO strings or epoch milliseconds; None when absent/unparseable."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date().isoformat()
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date().isoformat()
    except (ValueError, OSError, OverflowError):
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", str(value))
        return m.group(1) if m else None


def _iso_ts(value) -> str | None:
    """Full UTC timestamp (YYYY-MM-DDTHH:MM:SS+00:00) when the value carries a time of day; None for date-only values."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat(timespec="seconds")
        v = str(value)
        if not re.search(r"\d{2}:\d{2}", v):
            return None
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OSError, OverflowError):
        return None


# ---------------------------------------------------------------- Greenhouse
GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards"


def parse_greenhouse(payload: dict, token: str, company: str | None = None) -> list[JobPosting]:
    jobs = []
    for raw in payload.get("jobs", []) if isinstance(payload, dict) else []:
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("title"):
            continue
        desc_html = raw.get("content")
        text = html_to_text(desc_html)
        location = (raw.get("location") or {}).get("name")
        offices = [o.get("name") for o in raw.get("offices") or [] if isinstance(o, dict) and o.get("name")]
        job_id = str(raw["id"])
        jobs.append(JobPosting(
            source="greenhouse",
            company=raw.get("company_name") or company or token,
            company_token=token,
            title=raw["title"].strip(),
            source_url=raw.get("absolute_url") or f"https://job-boards.greenhouse.io/{token}/jobs/{job_id}",
            apply_url=f"https://job-boards.greenhouse.io/{token}/jobs/{job_id}",
            requisition_id=str(raw.get("requisition_id") or "") or None,
            location=location,
            # The posting's own location is authoritative; office lists can include unrelated offices.
            locations=[location] if location else offices,
            work_arrangement=work_arrangement(location, raw["title"]),
            employment_type=employment_type(raw["title"]),
            description_html=desc_html,
            description_text=text,
            department=", ".join(d.get("name", "") for d in raw.get("departments") or [] if isinstance(d, dict)) or None,
            posted_at=_iso_date(raw.get("first_published")), posted_ts=_iso_ts(raw.get("first_published")), posted_ts_source="greenhouse api",   # updated_at is NOT a posting date
            updated_at=_iso_date(raw.get("updated_at")),
            verification="verified_ats",
        ))
    return jobs


def fetch_greenhouse(token: str, company: str | None = None) -> list[JobPosting]:
    payload = http_json(f"{GREENHOUSE_API}/{quote(token)}/jobs?content=true")
    return parse_greenhouse(payload, token, company)


# --------------------------------------------------------------------- Lever
LEVER_API = "https://api.lever.co/v0/postings"


def parse_lever(payload: list, site: str, company: str | None = None) -> list[JobPosting]:
    jobs = []
    for raw in payload if isinstance(payload, list) else []:
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("text"):
            continue
        cats = raw.get("categories") or {}
        parts = [raw.get("descriptionPlain") or html_to_text(raw.get("description")) or ""]
        for block in raw.get("lists") or []:
            if isinstance(block, dict):
                parts.append((block.get("text") or "") + "\n" + (html_to_text(block.get("content")) or ""))
        parts.append(raw.get("additionalPlain") or "")
        text = "\n".join(p for p in parts if p).strip() or None
        salary = None
        rng = raw.get("salaryRange")
        if isinstance(rng, dict) and rng.get("min") is not None:
            salary = f"{rng.get('currency', '')} {rng.get('min')}-{rng.get('max')} {rng.get('interval', '')}".strip()
        workplace = raw.get("workplaceType")
        jobs.append(JobPosting(
            source="lever",
            company=company or site,
            company_token=site,
            title=raw["text"].strip(),
            source_url=raw.get("hostedUrl") or f"https://jobs.lever.co/{site}/{raw['id']}",
            apply_url=raw.get("hostedUrl") or f"https://jobs.lever.co/{site}/{raw['id']}",
            requisition_id=raw["id"],
            location=cats.get("location"),
            locations=[x for x in cats.get("allLocations") or [] if x] or ([cats["location"]] if cats.get("location") else []),
            work_arrangement=workplace if workplace in ("remote", "hybrid", "onsite") else work_arrangement(cats.get("location")),
            employment_type=employment_type(raw["text"], cats.get("commitment")),
            description_html=raw.get("description"),
            description_text=text,
            department=cats.get("team") or cats.get("department"),
            posted_at=_iso_date(raw.get("createdAt")), posted_ts=_iso_ts(raw.get("createdAt")), posted_ts_source="lever api",
            salary=salary,
            verification="verified_ats",
        ))
    return jobs


def fetch_lever(site: str, company: str | None = None, max_pages: int = 10) -> list[JobPosting]:
    out: list[JobPosting] = []
    for page in range(max_pages):
        payload = http_json(f"{LEVER_API}/{quote(site)}?mode=json&skip={page * 100}&limit=100")
        batch = parse_lever(payload, site, company)
        out.extend(batch)
        if not isinstance(payload, list) or len(payload) < 100:
            break
    return out


# --------------------------------------------------------------------- Ashby
ASHBY_API = "https://api.ashbyhq.com/posting-api/job-board"


def parse_ashby(payload: dict, org: str, company: str | None = None) -> list[JobPosting]:
    jobs = []
    for raw in payload.get("jobs", []) if isinstance(payload, dict) else []:
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("title"):
            continue
        if raw.get("isListed") is False:
            continue
        secondary = [s.get("location") for s in raw.get("secondaryLocations") or [] if isinstance(s, dict) and s.get("location")]
        location = raw.get("location")
        workplace = (raw.get("workplaceType") or "").lower()
        arrangement = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}.get(workplace)
        if arrangement is None and raw.get("isRemote") is True:
            arrangement = "remote"
        comp = raw.get("compensation") or {}
        jobs.append(JobPosting(
            source="ashby",
            company=company or org,
            company_token=org,
            title=raw["title"].strip(),
            source_url=raw.get("jobUrl") or f"https://jobs.ashbyhq.com/{org}/{raw['id']}",
            apply_url=raw.get("applyUrl") or raw.get("jobUrl"),
            requisition_id=raw["id"],
            location=location,
            locations=[x for x in [location, *secondary] if x],
            work_arrangement=arrangement or work_arrangement(location),
            employment_type=employment_type(raw["title"], raw.get("employmentType")),
            description_html=raw.get("descriptionHtml"),
            description_text=raw.get("descriptionPlain") or html_to_text(raw.get("descriptionHtml")),
            department=raw.get("department") or raw.get("team"),
            posted_at=_iso_date(raw.get("publishedAt")), posted_ts=_iso_ts(raw.get("publishedAt")), posted_ts_source="ashby api",
            salary=(comp.get("compensationTierSummary") if isinstance(comp, dict) else None) or None,
            verification="verified_ats",
        ))
    return jobs


def fetch_ashby(org: str, company: str | None = None) -> list[JobPosting]:
    payload = http_json(f"{ASHBY_API}/{quote(org)}?includeCompensation=true")
    return parse_ashby(payload, org, company)


# ----------------------------------------------------------- SmartRecruiters
SR_API = "https://api.smartrecruiters.com/v1/companies"


def parse_smartrecruiters_list(payload: dict, company_id: str) -> list[JobPosting]:
    jobs = []
    for raw in payload.get("content", []) if isinstance(payload, dict) else []:
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("name"):
            continue
        loc = raw.get("location") or {}
        location = loc.get("fullLocation") or ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x) or None
        arrangement = "remote" if loc.get("remote") is True else (
            "hybrid" if loc.get("hybrid") is True else work_arrangement(location))
        url = f"https://jobs.smartrecruiters.com/{company_id}/{raw['id']}"
        jobs.append(JobPosting(
            source="smartrecruiters",
            company=(raw.get("company") or {}).get("name") or company_id,
            company_token=company_id,
            title=raw["name"].strip(),
            source_url=url,
            apply_url=url,
            requisition_id=raw.get("refNumber") or str(raw["id"]),
            location=location,
            locations=[location] if location else [],
            work_arrangement=arrangement,
            employment_type=employment_type(raw["name"], (raw.get("typeOfEmployment") or {}).get("label")),
            posted_at=_iso_date(raw.get("releasedDate")), posted_ts=_iso_ts(raw.get("releasedDate")), posted_ts_source="smartrecruiters api",
            verification="verified_ats",
        ))
    return jobs


def parse_smartrecruiters_detail(payload: dict) -> str | None:
    sections = ((payload or {}).get("jobAd") or {}).get("sections") or {}
    parts = []
    for key in ("jobDescription", "qualifications", "additionalInformation", "companyDescription"):
        sec = sections.get(key) or {}
        if sec.get("text"):
            parts.append(f"{sec.get('title') or key}\n{html_to_text(sec['text'])}")
    return "\n\n".join(parts) or None


def fetch_smartrecruiters(company_id: str, max_pages: int = 10, with_details: bool = False) -> list[JobPosting]:
    out: list[JobPosting] = []
    for page in range(max_pages):
        payload = http_json(f"{SR_API}/{quote(company_id)}/postings?limit=100&offset={page * 100}")
        out.extend(parse_smartrecruiters_list(payload, company_id))
        total = payload.get("totalFound", 0) if isinstance(payload, dict) else 0
        if (page + 1) * 100 >= total:
            break
    if with_details:
        for job in out:
            fill_smartrecruiters_description(job)
    return out


def fill_smartrecruiters_description(job: JobPosting) -> None:
    posting_id = job.source_url.rstrip("/").rsplit("/", 1)[-1]
    detail = http_json(f"{SR_API}/{quote(job.company_token or '')}/postings/{quote(posting_id)}")
    job.description_text = parse_smartrecruiters_detail(detail)


# ------------------------------------------------------------------- Workday
_RELATIVE = re.compile(r"posted\s+(today|yesterday|(\d+)\+?\s+days?\s+ago)", re.I)


def workday_posted_date(text: str | None, today: date | None = None) -> str | None:
    """'Posted 3 Days Ago' -> date. '30+ Days Ago' is a lower bound, so it stays unknown."""
    if not text:
        return None
    m = _RELATIVE.search(text)
    if not m or "+" in text:
        return None
    today = today or datetime.now(timezone.utc).date()
    word = m.group(1).lower()
    days = 0 if word == "today" else 1 if word == "yesterday" else int(m.group(2))
    return (today - timedelta(days=days)).isoformat()


def parse_workday_list(payload: dict, host: str, tenant: str, site: str, company: str | None = None) -> list[JobPosting]:
    jobs = []
    for raw in payload.get("jobPostings", []) if isinstance(payload, dict) else []:
        if not isinstance(raw, dict) or not raw.get("title") or not raw.get("externalPath"):
            continue
        bullets = raw.get("bulletFields") or []
        url = f"https://{host}/{site}{raw['externalPath']}"
        jobs.append(JobPosting(
            source="workday",
            company=company or tenant,
            company_token=f"{host}/{site}",
            title=raw["title"].strip(),
            source_url=url,
            apply_url=url,
            requisition_id=str(bullets[0]) if bullets else None,
            location=raw.get("locationsText"),
            locations=[raw["locationsText"]] if raw.get("locationsText") else [],
            work_arrangement=work_arrangement(raw.get("locationsText"), raw.get("remoteType")),
            employment_type=employment_type(raw["title"]),
            posted_at=workday_posted_date(raw.get("postedOn")),
            verification="verified_ats",
        ))
    return jobs


def fetch_workday(host: str, site: str, search_text: str = "", company: str | None = None,
                  max_pages: int = 10, with_details: bool = False) -> list[JobPosting]:
    tenant = host.split(".")[0]
    base = f"https://{host}/wday/cxs/{tenant}/{site}"
    out: list[JobPosting] = []
    for page in range(max_pages):
        payload = http_json(f"{base}/jobs", method="POST",
                            body={"appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": search_text})
        batch = parse_workday_list(payload, host, tenant, site, company)
        out.extend(batch)
        total = payload.get("total", 0) if isinstance(payload, dict) else 0
        if not batch or (page + 1) * 20 >= total:
            break
    if with_details:
        for job in out:
            fill_workday_description(job)
    return out


def fill_workday_description(job: JobPosting) -> None:
    host, site = (job.company_token or "/").split("/", 1)
    tenant = host.split(".")[0]
    path = job.source_url.split(f"/{site}", 1)[-1]
    info = (http_json(f"https://{host}/wday/cxs/{tenant}/{site}{path}") or {}).get("jobPostingInfo") or {}
    job.description_html = info.get("jobDescription")
    job.description_text = html_to_text(info.get("jobDescription"))
    job.posted_at = _iso_date(info.get("startDate")) or job.posted_at
    job.requisition_id = info.get("jobReqId") or job.requisition_id
    job.employment_type = employment_type(job.title, info.get("timeType")) or job.employment_type
    job.work_arrangement = work_arrangement(info.get("remoteType"), info.get("location")) or job.work_arrangement
    if info.get("externalUrl"):
        job.apply_url = info["externalUrl"]


# ----------------------------------------------------------------- dispatcher
def fetch_board(entry: dict, search_text: str = "") -> list[JobPosting]:
    """Fetch every posting from one registry entry. Raises SourceError on failure."""
    kind, token, name = entry["ats"], entry["token"], entry.get("company")
    if kind == "greenhouse":
        return fetch_greenhouse(token, name)
    if kind == "lever":
        return fetch_lever(token, name)
    if kind == "ashby":
        return fetch_ashby(token, name)
    if kind == "smartrecruiters":
        return fetch_smartrecruiters(token)
    if kind == "workday":
        host, site = token.split("/", 1)
        return fetch_workday(host, site, search_text, name)
    raise SourceError("unsupported_source", kind)
