"""Shared job-posting record used by every discovery source.

Every field that a source does not state stays ``None`` (unknown). Nothing is
guessed: a missing posting date is unknown, not "today"; missing salary is
unknown, not "unpaid".
"""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


@dataclass
class JobPosting:
    source: str                      # greenhouse | lever | ashby | smartrecruiters | workday | simplify | web
    company: str
    title: str
    source_url: str                  # where we found it
    apply_url: str | None = None     # canonical employer application URL, when known
    company_token: str | None = None # ATS board token / site name
    requisition_id: str | None = None
    location: str | None = None
    locations: list[str] = field(default_factory=list)
    work_arrangement: str | None = None   # remote | hybrid | onsite | None (unknown)
    employment_type: str | None = None    # internship | co-op | full-time | part-time | contract | None
    description_html: str | None = None
    description_text: str | None = None
    department: str | None = None
    posted_at: str | None = None     # ISO date as stated by the source; None when the source gives none
    posted_ts: str | None = None     # Kairo: full UTC timestamp when the source gives a time (ATS APIs, feed epochs)
    posted_ts_source: str | None = None   # who said so: "greenhouse api", "lever api", "simplify listing", ...
    updated_at: str | None = None    # source "updated" stamp; never used as the posting date
    salary: str | None = None        # only when the source states it explicitly
    sponsorship_note: str | None = None   # only when the source states it explicitly
    retrieved_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    verification: str = "unverified"  # verified_ats | listed_by_aggregator | unverified

    @property
    def job_id(self) -> str:
        """Stable ID: same posting from the same source always gets the same ID."""
        basis = f"{self.source}|{self.company_token or self.company}|{self.requisition_id or self.apply_url or self.source_url}"
        return hashlib.sha1(basis.lower().encode()).hexdigest()[:16]

    @property
    def has_description(self) -> bool:
        return bool(self.description_text and len(self.description_text) >= 200)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["job_id"] = self.job_id
        return data
