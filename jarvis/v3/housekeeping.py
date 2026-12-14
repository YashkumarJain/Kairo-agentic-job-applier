"""Rejected jobs are deleted 48 hours after they were rejected, unless the user saved them. A deleted job's key is
remembered (collection 'deleted') so the same posting does not come back on the next search. Runs from the
scheduler tick (/api/cron/tick), so it happens whether or not the user is signed in."""
from __future__ import annotations

import time

TTL_S = 48 * 3600


def cleanup_rejected(board, account: str, now: float | None = None, ttl_s: float = TTL_S) -> dict:
    now = now or time.time()
    started, expired = 0, []
    for j in board.list_jobs(account, limit=2000):
        if j.get("screening") != "rejected" or j.get("saved"):
            continue
        at = j.get("rejected_at")
        if not at:                                    # rejected before v3 recorded the time: the clock starts now
            board.update_job(account, j["key"], {"rejected_at": now})
            started += 1
        elif now - float(at) >= ttl_s:
            expired.append(j)
    for j in expired:
        board.doc_set(account, "deleted", j["key"], {"key": j["key"], "company": j.get("company"), "title": j.get("title"),
                                                     "reason": j.get("screening_reason"), "deleted_at": now})
    board.delete_jobs(account, [j["key"] for j in expired])
    return {"deleted": len(expired), "clock_started": started}


def save_job(board, account: str, key: str) -> dict | None:
    """Save: never auto-deleted; a rejected job moves to Needs Review with the rejection reason kept."""
    j = board.get_job(account, key)
    if not j:
        return None
    fields = {"saved": True}
    if j.get("screening") == "rejected":
        why = j.get("screening_reason") or "eligibility blocker"
        fields.update(screening="needs_review", screening_reason=f"Earlier rejected: {why}", rejected_at=None)
    board.update_job(account, key, fields)
    return {**j, **fields}
