"""The one email address a resume may show: the profile's `contact.resume_email` (owner: owner@example.com,
set 2026-11-04; demo: the synthetic candidate's address). Every renderer reads it from here, and the checker flags any
other address that appears in a resume, so no old or invented email can reach an application."""
from __future__ import annotations

import re

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def resume_email(profile: dict) -> str | None:
    c = profile.get("contact", {}) or {}
    return c.get("resume_email") or c.get("email")


def foreign_emails(text: str, profile: dict) -> list[str]:
    """Email addresses in `text` other than the profile's resume email (case-insensitive)."""
    allowed = (resume_email(profile) or "").lower()
    return sorted({m.group(0) for m in EMAIL.finditer(text or "") if m.group(0).lower() != allowed})
