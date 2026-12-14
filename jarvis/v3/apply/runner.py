"""Auto-apply: limits (30 a day, one company per 7 days), saving results on the application card, and moving submitted
applications to the Application Dashboard. NOTHING IS SUBMITTED WITHOUT YOUR APPROVAL: a real submit needs
apply.approved on the card (set only by your click, per card or for a batch). Unapproved runs are 'prepare' runs: the
form is filled and the agent stops before Submit. The queues themselves are durable (jarvis/v3/jobqueue.py)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from jarvis import accounts
from jarvis.discovery import ats
from jarvis.v3.apply import answers as A
from jarvis.v3.apply import bot

PT = ZoneInfo("America/Los_Angeles")
DAILY = int(os.environ.get("APPLY_DAILY_LIMIT", "30"))
COMPANY_DAYS = int(os.environ.get("APPLY_COMPANY_DAYS", "7"))
DONE = ("submitted", "unverified")
STOP_STATES = ("submitted", "unverified", "needs_you", "needs_answer", "closed", "running", "awaiting_approval", "queued",
               "supervisor_skip", "supervisor_hold")


def _co(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def limits_ok(b, bk: str, company: str | None, now: float | None = None) -> tuple[bool, str]:
    now = now or time.time()
    log = [x for x in b.doc_list(bk, "apply_log") if x.get("state") in DONE]
    today = datetime.fromtimestamp(now, PT).date()
    n = sum(1 for x in log if datetime.fromtimestamp(float(x.get("at", 0)), PT).date() == today)
    if n >= DAILY:
        return False, f"daily limit of {DAILY} applications reached - continues tomorrow"
    c = _co(company)
    for x in log:
        if c and _co(x.get("company")) == c and now - float(x.get("at", 0)) < COMPANY_DAYS * 86400:
            return False, f"already applied to {company} in the last {COMPANY_DAYS} days (one per company per week)"
    return True, ""


def std_answers() -> dict:
    d = accounts.data("owner").get("apply_answers") or {}
    if not d:
        f = accounts.ROOT / "private" / "apply_answers.json"
        d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    return d


DEFAULT_SETTINGS = {"auto_submit": True, "autopilot": True,      # owner's choice 2026-11-09: apply without asking
                    "auto_apply_24h": True, "supervisor": True,   # 24-Hour Jobs apply right after their resume; supervisor decides
                    "five_part_min": 5}       # owner 2026-11-23: every entry on the page answers all 5 (problem/built/challenge/result/role)
# Starting answers to legal / consent questions until the owner confirms them on the Resume page (Standard answers).
DEFAULT_ONE_TIME = {"previously_applied": "computed", "relatives": "No", "noncompete": "No", "background_check": "Yes",
                    "recording_consent": "Yes", "sms_consent": "No", "referral": "No", "offer_deadline": "No",
                    "security_clearance": "No", "us_person": "No"}


def one_time(b, bk: str) -> dict:
    mine = b.doc_get(bk, "apply", "one_time") or {}
    return {**DEFAULT_ONE_TIME, **(std_answers().get("one_time") or {}), **{k: v for k, v in mine.items() if not k.startswith("_")}}


def settings(b, bk: str) -> dict:
    return {**DEFAULT_SETTINGS, **(b.doc_get(bk, "apply", "settings") or {})}


def applied_before(b, bk: str, company: str | None) -> bool:
    c = _co(company)
    return bool(c) and any(_co(x.get("company")) == c for x in b.doc_list(bk, "apply_log") if x.get("state") in DONE)


def ctx_for(b, bk: str, job: dict, allow_password: bool = False, autopilot: bool | None = None) -> A.Ctx:
    st = settings(b, bk)
    std = dict(std_answers())
    std["one_time"] = one_time(b, bk)                        # app answers > private file > defaults
    return A.Ctx(profile=accounts.data("owner")["profile"], std=std, bank=b.doc_get(bk, "apply", "bank") or {},
                 job={**{k: job.get(k) for k in ("company", "title", "description", "location")},
                      "_applied_before": applied_before(b, bk, job.get("company"))},
                 allow_password=allow_password, password=os.environ.get("JOB_SITE_PASSWORD") if allow_password else None,
                 autopilot=st["autopilot"] if autopilot is None else autopilot)


def _save_shot(b, bk, key, shot):
    if shot and len(shot) < 900_000:
        b.doc_set(bk, "apply_shots", key, {"b64": shot, "at": time.time()})


async def apply_one(b, bk: str, key: str, dry_run: bool = False, runner=None, auto: bool = False, sup_complete=None) -> dict:
    """auto=True: the 24-Hour Jobs run (its own switch, no approval). Every automatic submission - anything you did not
    approve yourself - first goes to the supervising agent (option A: it can only be stricter than the fit rules)."""
    a = await asyncio.to_thread(b.get_application, bk, key)
    if not a:
        return {"state": "failed", "reason": "no application card (build the resume first)"}
    ap = a.get("apply") or {}
    if not dry_run and (a.get("status") != "resume_ready" or ap.get("state") in DONE):
        return {"state": ap.get("state") or a.get("status"), "reason": "already applied"}
    fp = a.get("five_part") or {}
    if not dry_run and not ap.get("approved") and fp.get("min") is not None and fp["min"] < settings(b, bk)["five_part_min"]:
        rec = {**ap, "state": "needs_you", "at": time.time(),
               "reason": f"resume story score {fp['min']}/5 on its weakest entry (needs {settings(b, bk)['five_part_min']}) - answer the "
                         "story questions on the card, the resume is rebuilt, then it applies. Nothing was submitted."}
        await asyncio.to_thread(b.update_application, bk, key, {"apply": rec})
        return rec
    if not dry_run and not ap.get("approved") and not auto and not settings(b, bk)["auto_submit"]:   # auto-submit off: your approval needed
        rec = {**ap, "state": "awaiting_approval" if ap.get("has_shot") else (ap.get("state") or "needs_you"),
               "reason": "waiting for your approval - nothing was submitted", "at": time.time()}
        await asyncio.to_thread(b.update_application, bk, key, {"apply": rec})
        return {**rec, "state": "awaiting_approval"}
    if not dry_run and not ap.get("approved") and settings(b, bk)["supervisor"]:
        from jarvis.v3.apply import supervisor as SUP
        d = await SUP.gate(b, bk, key, complete=sup_complete)
        if d.get("decision") != "apply":
            return {"state": "supervisor_" + d.get("decision", "hold"), "reason": d.get("reason"), "supervisor": d}
        a = await asyncio.to_thread(b.get_application, bk, key)
        ap = a.get("apply") or {}
    job = await asyncio.to_thread(b.get_job, bk, key) or {}
    url = a.get("apply_url") or job.get("apply_url")
    if not dry_run:
        ok, why = await asyncio.to_thread(limits_ok, b, bk, a.get("company"))
        if not ok:
            rec = {**ap, "state": "waiting", "reason": why, "at": time.time()}
            await asyncio.to_thread(b.update_application, bk, key, {"apply": rec})
            return rec
    f = await asyncio.to_thread(b.get_file, bk, key, "resume")
    resume = (f["name"], bytes(f["data"])) if f else None
    await asyncio.to_thread(b.update_application, bk, key, {"apply": {**ap, "state": "running", "reason": "agent is filling the form", "at": time.time()}})
    ctx = await asyncio.to_thread(ctx_for, b, bk, {**job, **{k: a.get(k) for k in ("company", "title")}})
    try:
        kw = {} if runner else {"code_fn": _gmail_code}
        res = await (runner or bot.run)(apply_url=url, job={**job, "company": a.get("company"), "title": a.get("title")}, ctx=ctx,
                                        resume=resume, dry_run=dry_run, **kw)
    except Exception as e:  # noqa: BLE001 - the card shows the error; nothing was submitted unless the bot said so
        res = {"state": "failed", "reason": f"agent error: {str(e)[:160]}", "at": time.time()}
    learned, raw = res.pop("learned_pending", None), res.pop("_auto_raw", None)
    if learned and raw:                                   # autopilot answers to short questions are remembered
        bank = await asyncio.to_thread(b.doc_get, bk, "apply", "bank") or {}
        if A.remember_auto(bank, learned, raw):
            await asyncio.to_thread(b.doc_set, bk, "apply", "bank", bank)
    shot = res.pop("shot", None)
    await asyncio.to_thread(_save_shot, b, bk, key, shot)
    now = time.time()
    rec = {k: res.get(k) for k in ("state", "reason", "pending", "human", "ats", "url", "answers_used", "dry_run", "autopilot", "code_entered")}
    rec.update({"at": now, "attempts": int(ap.get("attempts", 0)) + 1, "has_shot": bool(shot) or bool(ap.get("has_shot")),
                "approved": bool(ap.get("approved")) and not dry_run, "approved_at": ap.get("approved_at")})
    if dry_run and rec["state"] == "dry_run":            # filled everything, stopped before Submit: your turn
        rec.update(state="awaiting_approval", reason="filled every field and stopped before Submit - approve to submit",
                   prepared_at=now)
    fields = {"apply": rec, "updated": now}
    hist = list(a.get("history") or [])
    if rec["state"] == "submitted":
        fields.update({"status": "applied", "applied_at": now, "applied_by": "agent"})
        hist.append({"status": "applied", "at": now, "by": "agent"})
    elif rec["state"] in ("needs_you", "needs_answer", "unverified", "closed", "failed"):
        hist.append({"event": "auto_apply", "state": rec["state"], "note": (rec.get("reason") or "")[:160], "at": now})
    fields["history"] = hist
    await asyncio.to_thread(b.update_application, bk, key, fields)
    if rec["state"] == "submitted":
        await asyncio.to_thread(b.update_job, bk, key, {"application": {"status": "applied", "ats_match": a.get("ats_match")}})
    if rec["state"] in DONE:
        await asyncio.to_thread(b.doc_set, bk, "apply_log", f"{int(now * 1000)}_{key}",
                                {"at": now, "key": key, "company": a.get("company"), "state": rec["state"]})
    return rec


async def _gmail_code(since_ts: float) -> str | None:
    """Security code emailed by the site (Greenhouse etc.), read from your Gmail."""
    from jarvis.v3 import gmail_bridge
    return await asyncio.to_thread(gmail_bridge.latest_code, since_ts)


def queue_keys(b, bk: str) -> list[str]:
    """Resume Ready applications for Auto apply all - never low-fit or ineligible ones (those need your click)."""
    from jarvis.v3 import fit
    out = []
    for a in b.list_applications(bk):
        st = (a.get("apply") or {}).get("state")
        if st in ("supervisor_hold", "supervisor_skip"):
            from jarvis.v3.apply import supervisor as SUP
            if SUP._fresh_decision(a) is not None:
                continue                           # same resume as when the supervisor judged it: stays held / skipped
        elif st in STOP_STATES:
            continue
        if a.get("status") == "resume_ready":     # (a rebuilt resume gets a fresh supervisor decision)
            j = b.get_job(bk, a["key"]) or {}
            if fit.assess(j, a)["level"] == "ok":
                out.append(a["key"])
    return out


RETRYABLE = ("needs_answer", "needs_you", "failed", "awaiting_approval", "waiting", "unverified_retry")


def retry_keys(b, bk: str) -> list[str]:
    """Applications that stopped before (a new question, a fill problem, approval) - tried again with autopilot.
    Never: submitted, closed postings, runs in progress, or low-fit / ineligible jobs."""
    from jarvis.v3 import fit
    out = []
    for a in b.list_applications(bk):
        st = (a.get("apply") or {}).get("state")
        if a.get("status") == "resume_ready" and st in RETRYABLE:
            j = b.get_job(bk, a["key"]) or {}
            if fit.assess(j, a)["level"] == "ok":
                out.append(a["key"])
    return out


def build_keys(b, bk: str) -> list[str]:
    """Analyzed jobs without a resume that pass the fit gate (low-fit / ineligible ones wait for your click)."""
    from jarvis.v3 import fit
    have = {a["key"] for a in b.list_applications(bk)}
    return [j["key"] for j in b.list_jobs(bk, limit=2000)
            if j.get("screening") == "analyzed" and j["key"] not in have and fit.assess(j)["level"] == "ok"]


# ------------------------------------------------------------------ Jarvis Fill: which saved job is this page?
def match_app(b, bk: str, url: str, title: str = "") -> dict | None:
    apps = b.list_applications(bk)
    ref = ats.parse_ats_url(url or "")
    if ref and ref.job_id:
        for a in apps:
            r2 = ats.parse_ats_url(a.get("apply_url") or "")
            if r2 and r2.job_id == ref.job_id:
                return a
    u = (url or "").split("?")[0].rstrip("/").lower()
    for a in apps:
        au = (a.get("apply_url") or "").split("?")[0].rstrip("/").lower()
        if au and (u.startswith(au) or au.startswith(u)) and len(au) > 20:
            return a
    t = (title or "").lower()
    cands = [a for a in apps if a.get("company") and a["company"].lower() in t and a.get("status") == "resume_ready"]
    return cands[0] if len(cands) == 1 else None
