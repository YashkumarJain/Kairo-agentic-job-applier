"""HTTP routes for auto-apply (cloud bot, Option A question approval) and Jarvis Fill (Option C). Owner-only."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import time
import zipfile
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from jarvis.v3 import jobqueue as Q
from jarvis.v3.apply import answers as A
from jarvis.v3.apply import runner as R

STATIC = Path(__file__).resolve().parents[3] / "static"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class AnswerIn(BaseModel):
    id: str = Field(max_length=40)
    value: str | list | bool | None = None


class AnswersIn(BaseModel):
    answers: list[AnswerIn] = Field(max_length=60)
    retry: bool = True


class RunIn(BaseModel):
    dry_run: bool = False


class GapAnswer(BaseModel):
    # module level on purpose: with `from __future__ import annotations`, models defined inside install() are not
    # resolvable by FastAPI, which then treated the body as a query parameter and answered 422 ("[object Object]")
    id: str = Field(max_length=10)
    skill: str = Field(max_length=200)
    used: bool = False
    record_id: str | None = Field(default=None, max_length=80)
    text: str = Field(default="", max_length=600)


class GapsIn(BaseModel):
    answers: list[GapAnswer] = Field(max_length=10)
    rebuild: bool = True


class ApproveIn(BaseModel):
    keys: list[str] = Field(default_factory=list, max_length=200)


class SettingsIn(BaseModel):
    auto_submit: bool | None = None
    autopilot: bool | None = None
    auto_apply_24h: bool | None = None
    supervisor: bool | None = None


class OneTimeIn(BaseModel):
    answers: dict = Field(default_factory=dict)


class FillResultIn(BaseModel):
    key: str = Field(max_length=40)
    state: str = Field(max_length=30)                 # submitted | unverified | needs_you | closed | failed
    reason: str = Field(default="", max_length=600)
    answers_used: list[dict] = Field(default_factory=list, max_length=200)
    url: str = Field(default="", max_length=3000)
    elapsed_s: float | None = None                    # how long this application took in your Chrome
    shot: str | None = Field(default=None, max_length=1_200_000)   # what the page showed when it stopped (jpeg base64)


class FillIn(BaseModel):
    url: str = Field(default="", max_length=3000)
    title: str = Field(default="", max_length=500)
    fields: list[dict] = Field(default_factory=list, max_length=400)
    key: str | None = Field(default=None, max_length=40)
    auto: bool = False                                # Kairo Fill "Apply to all": answer everything, nothing to review


def fill_script(origin: str) -> str:
    """The Jarvis Fill program for this app's address: fill engine + panel, as one self-contained function."""
    core = (STATIC / "fillcore.js").read_text(encoding="utf-8")
    glue = (STATIC / "fill-glue.js").read_text(encoding="utf-8")
    code = f"(function(){{var ORIGIN={json.dumps(origin)};\n{core}\n{glue}\n}})();"
    return re.sub(r"^\s*//[^\n]*\n", "", code, flags=re.M)


def install(app, m, owner):
    """owner(request) -> (who, board, board key); raises 401 unless the owner is signed in."""

    def origin_of(request: Request) -> str:
        import os
        pub = os.environ.get("PUBLIC_URL")
        if pub:
            return pub.rstrip("/")
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        return f"{proto}://{request.headers.get('host', request.url.netloc)}"

    # ------------------------------------------------------------ fit gate (Low fit column)
    @app.get("/api/board/fit")
    async def board_fit(request: Request):
        from jarvis.v3 import fit
        w, b, bk = owner(request)

        def calc():
            apps = {a["key"]: a for a in b.list_applications(bk)}
            out = {}
            for j in b.list_jobs(bk, limit=2000):
                r = fit.assess(j, apps.get(j["key"]))
                if r["level"] != "ok":
                    out[j["key"]] = r
            return out
        return await asyncio.to_thread(calc)

    # ------------------------------------------------------------ build all resumes (durable queue, one at a time)
    OWNER = m.Who("owner", "owner")

    async def build_handler(b, bk, item):
        """One resume, built by the SAME function as the Build resume button (m._build_and_save)."""
        key = item["key"]
        j = await asyncio.to_thread(b.get_job, bk, key)
        if not j:
            return {"_state": "skipped", "_note": "the job was removed from the board"}
        if j.get("screening") == "rejected":
            return {"_state": "skipped", "_note": "rejected by the eligibility screen"}
        a = await asyncio.to_thread(b.get_application, bk, key)
        if a and not item.get("data", {}).get("rebuild"):
            return {"_state": "skipped", "_note": "already has a resume"}
        r = await m._build_and_save(OWNER, b, bk, key, j)
        return {"ats_match": r.get("ats_match"), "quality": r.get("quality"), "elapsed_s": r.get("elapsed_s")}

    Q.HANDLERS["build"] = build_handler

    async def qstatus(b, bk, kind):
        q = await asyncio.to_thread(Q.get, b, bk, kind)
        if q.get("running"):
            Q.ensure_worker(b, bk, kind)               # takes the queue over if the server copy running it died
        return Q.summary(q)

    @app.post("/api/board/build-all")
    async def build_all(request: Request):
        w, b, bk = owner(request)
        q = await asyncio.to_thread(Q.get, b, bk, "build")
        if q.get("running"):
            Q.ensure_worker(b, bk, "build")
            return Q.summary(q)
        keys = await asyncio.to_thread(R.build_keys, b, bk)
        jobs = {j["key"]: j for j in await asyncio.to_thread(b.list_jobs, bk, 2000)}
        items = [{"key": k, "label": f"{jobs.get(k, {}).get('company')} - {jobs.get(k, {}).get('title')}"} for k in keys]
        st = await asyncio.to_thread(Q.enqueue, b, bk, "build", items, "Build all resumes", "you", True)
        if items:
            Q.ensure_worker(b, bk, "build")
        return st

    @app.post("/api/board/build-all/retry")
    async def build_all_retry(request: Request):
        w, b, bk = owner(request)
        st = await asyncio.to_thread(Q.retry_failed, b, bk, "build")
        Q.ensure_worker(b, bk, "build")
        return st

    @app.post("/api/board/undo-build")
    async def undo_build(request: Request):
        """Undo Build all: delete every resume you have NOT applied with; those jobs return to Analyzed.
        Applied applications (and the Application Dashboard) are never touched."""
        w, b, bk = owner(request)
        await asyncio.to_thread(Q.stop, b, bk, "build")

        def go():
            keys = [a["key"] for a in b.list_applications(bk)
                    if a.get("status") == "resume_ready" and (a.get("apply") or {}).get("state") not in ("submitted", "unverified", "running")]
            n = b.delete_applications(bk, keys)
            for k in keys:
                b.update_job(bk, k, {"application": None})
            return {"removed": n, "keys": keys}
        return await asyncio.to_thread(go)

    @app.post("/api/board/applications/{key}/remove")
    async def remove_resume(key: str, request: Request):
        """'Remove resume' on one card: deletes that resume; the job goes back to Analyzed. Never for applied ones."""
        w, b, bk = owner(request)
        a = await asyncio.to_thread(b.get_application, bk, m._key(key))
        if not a:
            raise HTTPException(404)
        if a.get("status") != "resume_ready" or (a.get("apply") or {}).get("state") in ("submitted", "unverified", "running"):
            raise HTTPException(409, "This application was already submitted (or is being submitted) - it stays.")
        await asyncio.to_thread(b.delete_applications, bk, [key])
        await asyncio.to_thread(b.update_job, bk, key, {"application": None})
        return {"removed": 1, "key": key}

    # ------------------------------------------------------------ resume agent: gap questions (answered once, saved to master data)
    @app.get("/api/resume/records")
    async def resume_records(request: Request):
        from jarvis import accounts
        from jarvis.v3 import resume_agent as RA
        w, b, bk = owner(request)
        prof = RA.merge_facts(accounts.data("owner")["profile"], await asyncio.to_thread(b.doc_get, bk, "facts", "bank"))
        return [{"id": r["id"], "name": r["name"][:80], "group": r["group"]} for r in RA.library(prof)]

    @app.post("/api/resume/{key}/gaps")
    async def resume_gaps(key: str, body: GapsIn, request: Request):
        """Yes + where + one true sentence -> a verified bullet on that record (master data). No -> never asked again."""
        from jarvis import accounts
        from jarvis.v3 import resume_agent as RA
        w, b, bk = owner(request)
        a = await asyncio.to_thread(b.get_application, bk, m._key(key))
        if not a:
            raise HTTPException(404)
        recs = {r["id"] for r in RA.library(accounts.data("owner")["profile"])}
        bank = await asyncio.to_thread(b.doc_get, bk, "facts", "bank") or {}
        items, no = list(bank.get("items") or []), list(bank.get("no") or [])
        added = 0
        for x in body.answers:
            if x.used:
                if x.record_id not in recs or len(x.text.split()) < 4:
                    raise HTTPException(422, f"For '{x.skill[:60]}': pick where you did it and write one true sentence (4+ words).")
                items.append({"skill": x.skill, "record_id": x.record_id, "text": x.text.strip(), "job": key, "at": time.time()})
                added += 1
            elif x.skill not in no:
                no.append(x.skill)
        await asyncio.to_thread(b.doc_set, bk, "facts", "bank", {"items": items, "no": no})
        ag = {**(a.get("agent") or {}), "gap_questions": []}
        await asyncio.to_thread(b.update_application, bk, key, {"agent": ag})
        if body.rebuild and added:
            await asyncio.to_thread(Q.enqueue, b, bk, "build", [{"key": key, "label": f"{a.get('company')} - {a.get('title')} (rebuild)",
                                                                 "data": {"rebuild": True}}], "Rebuild resume")
            Q.ensure_worker(b, bk, "build")
        return {"saved": added, "declined": len([x for x in body.answers if not x.used]), "rebuilding": bool(body.rebuild and added)}

    @app.get("/api/board/build-all")
    async def build_all_status(request: Request):
        w, b, bk = owner(request)
        return await qstatus(b, bk, "build")

    @app.post("/api/board/build-all/stop")
    async def build_all_stop(request: Request):
        w, b, bk = owner(request)
        return await asyncio.to_thread(Q.stop, b, bk, "build")

    # ------------------------------------------------------------ auto apply: prepare -> YOUR approval -> submit
    # Nothing is ever submitted without your approval. 'Prepare' fills the form and stops before Submit (screenshot +
    # every answer on the card). You approve one card, or a batch, and only then the agent submits.
    async def prepare_handler(b, bk, item):
        rec = await R.apply_one(b, bk, item["key"], dry_run=True)
        return {"_state": "done", "_note": rec.get("state"), "state": rec.get("state")}

    async def submit_handler(b, bk, item):
        auto = bool((item.get("data") or {}).get("fresh"))
        if not auto:                                     # a 24-Hour job queued another way still counts as one
            from jarvis.v3 import fresh as _F
            auto = (await asyncio.to_thread(R.settings, b, bk))["auto_apply_24h"] and \
                _F.is_fresh(await asyncio.to_thread(b.get_job, bk, item["key"]) or {})
        rec = await R.apply_one(b, bk, item["key"], auto=auto)
        st = rec.get("state")
        if st == "waiting":
            return {"_state": "skipped", "_note": rec.get("reason"), "state": st}
        return {"_state": "done", "_note": st, "state": st}

    Q.HANDLERS["prepare"] = prepare_handler
    Q.HANDLERS["submit"] = submit_handler

    def _label(a):
        return f"{a.get('company')} - {a.get('title')}"

    # ------------------------------------------------------------ Kairo 2026-11-09: apply without asking (owner's choice)
    @app.get("/api/apply/settings")
    async def apply_settings(request: Request):
        w, b, bk = owner(request)
        st = await asyncio.to_thread(R.settings, b, bk)
        one = await asyncio.to_thread(R.one_time, b, bk)
        return {**st, "one_time": {k: v for k, v in one.items() if not k.startswith("_")}, "daily_limit": R.DAILY,
                "one_time_confirmed": bool((await asyncio.to_thread(b.doc_get, bk, "apply", "one_time") or {}).get("_confirmed"))}

    @app.post("/api/apply/settings")
    async def apply_settings_set(body: SettingsIn, request: Request):
        w, b, bk = owner(request)
        cur = await asyncio.to_thread(b.doc_get, bk, "apply", "settings") or {}
        cur.update({k: v for k, v in body.model_dump().items() if v is not None})
        await asyncio.to_thread(b.doc_set, bk, "apply", "settings", cur)
        return await asyncio.to_thread(R.settings, b, bk)

    @app.post("/api/apply/one-time")
    async def apply_one_time(body: OneTimeIn, request: Request):
        w, b, bk = owner(request)
        allowed = {k for k, _ in A.CATEGORIES}
        clean = {k: (str(v)[:200] if not isinstance(v, bool) else v) for k, v in body.answers.items() if k in allowed}
        await asyncio.to_thread(b.doc_set, bk, "apply", "one_time", {**clean, "_confirmed": True, "_at": time.time()})
        return {"saved": len(clean)}

    @app.post("/api/apply/apply-all")
    async def apply_all_now(request: Request):
        """Apply to every good-fit Resume Ready job now. With auto-submit on (default) the agent fills, answers new
        questions from your records and SUBMITS; with it off this prepares them for your approval."""
        w, b, bk = owner(request)
        st = await asyncio.to_thread(R.settings, b, bk)
        keys = list(dict.fromkeys(await asyncio.to_thread(R.queue_keys, b, bk) + await asyncio.to_thread(R.retry_keys, b, bk)))
        apps = {a["key"]: a for a in await asyncio.to_thread(b.list_applications, bk)}
        kind = "submit" if st["auto_submit"] else "prepare"
        q = await asyncio.to_thread(Q.enqueue, b, bk, kind, [{"key": k, "label": _label(apps[k])} for k in keys if k in apps],
                                    "Apply to all" if kind == "submit" else "Prepare applications")
        Q.ensure_worker(b, bk, kind)
        return {**q, "mode": kind}

    @app.get("/api/apply/apply-all")
    async def apply_all_status(request: Request):
        w, b, bk = owner(request)
        st = await asyncio.to_thread(R.settings, b, bk)
        kind = "submit" if st["auto_submit"] else "prepare"
        return {**(await qstatus(b, bk, kind)), "mode": kind}

    @app.post("/api/apply/apply-all/stop")
    async def apply_all_stop(request: Request):
        w, b, bk = owner(request)
        await asyncio.to_thread(Q.stop, b, bk, "prepare")
        return await asyncio.to_thread(Q.stop, b, bk, "submit")

    @app.post("/api/apply/prepare-all")
    async def prepare_all(request: Request):
        """Fill every Resume Ready (good-fit) application and stop before Submit - for your approval."""
        w, b, bk = owner(request)
        keys = await asyncio.to_thread(R.queue_keys, b, bk)
        apps = {a["key"]: a for a in await asyncio.to_thread(b.list_applications, bk)}
        st = await asyncio.to_thread(Q.enqueue, b, bk, "prepare", [{"key": k, "label": _label(apps[k])} for k in keys],
                                     "Prepare applications")
        Q.ensure_worker(b, bk, "prepare")
        return st

    @app.get("/api/apply/prepare-all")
    async def prepare_all_status(request: Request):
        w, b, bk = owner(request)
        return await qstatus(b, bk, "prepare")

    @app.post("/api/apply/prepare-all/stop")
    async def prepare_all_stop(request: Request):
        w, b, bk = owner(request)
        return await asyncio.to_thread(Q.stop, b, bk, "prepare")

    @app.post("/api/apply/approve")
    async def apply_approve(body: ApproveIn, request: Request):
        """Your approval for one or many applications: only these are submitted (30 a day, one per company per week)."""
        w, b, bk = owner(request)
        now, items = time.time(), []
        for k in body.keys:
            a = await asyncio.to_thread(b.get_application, bk, m._key(k))
            if not a or a.get("status") != "resume_ready" or (a.get("apply") or {}).get("state") in ("submitted", "unverified", "running"):
                continue
            ap = {**(a.get("apply") or {}), "approved": True, "approved_at": now, "approved_by": "you",
                  "state": "queued", "reason": "approved by you - submitting"}
            await asyncio.to_thread(b.update_application, bk, k, {"apply": ap, "updated": now})
            items.append({"key": k, "label": _label(a)})
        st = await asyncio.to_thread(Q.enqueue, b, bk, "submit", items, "Submit approved applications")
        Q.ensure_worker(b, bk, "submit")
        return {**st, "approved": len(items)}

    @app.post("/api/apply/{key}/unapprove")
    async def apply_unapprove(key: str, request: Request):
        w, b, bk = owner(request)
        a = await asyncio.to_thread(b.get_application, bk, m._key(key))
        if not a:
            raise HTTPException(404)
        ap = a.get("apply") or {}
        if ap.get("state") in ("submitted", "unverified", "running"):
            raise HTTPException(409, "already being submitted")
        ap.update(approved=False, state="awaiting_approval" if ap.get("has_shot") else (ap.get("state") or None), reason="approval withdrawn")
        await asyncio.to_thread(b.update_application, bk, key, {"apply": ap})
        return {"ok": True}

    @app.get("/api/apply/all")
    async def apply_all_status(request: Request):
        w, b, bk = owner(request)
        p, s_ = await qstatus(b, bk, "prepare"), await qstatus(b, bk, "submit")
        apps = await asyncio.to_thread(b.list_applications, bk)
        awaiting = [a["key"] for a in apps if a.get("status") == "resume_ready" and (a.get("apply") or {}).get("state") == "awaiting_approval"]
        return {"prepare": p, "submit": s_, "awaiting": awaiting, "daily_limit": R.DAILY,
                "running": p["running"] or s_["running"], "total": p["total"] + s_["total"], "done": p["done"] + s_["done"]}

    @app.post("/api/apply/all/stop")
    async def apply_all_stop(request: Request):
        w, b, bk = owner(request)
        await asyncio.to_thread(Q.stop, b, bk, "prepare")
        return await asyncio.to_thread(Q.stop, b, bk, "submit")

    @app.post("/api/apply/{key}/run")
    async def apply_run(key: str, body: RunIn, request: Request):
        """One job. dry_run=true (Prepare / Test fill) fills everything and stops before Submit. A real submit needs your
        approval first - this endpoint never submits an unapproved application."""
        w, b, bk = owner(request)
        m._key(key)
        a = await asyncio.to_thread(b.get_application, bk, key)
        if not a:
            raise HTTPException(404, "build the resume first")
        if not body.dry_run and not (a.get("apply") or {}).get("approved"):
            raise HTTPException(409, "approve this application first - nothing is submitted without your approval")
        kind = "prepare" if body.dry_run else "submit"
        await asyncio.to_thread(Q.enqueue, b, bk, kind, [{"key": key, "label": _label(a)}], "Prepare applications" if body.dry_run else "Submit approved applications")
        Q.ensure_worker(b, bk, kind)
        return {"queued": True, "key": key, "dry_run": body.dry_run}

    @app.get("/api/apply/{key}/shot")
    async def apply_shot(key: str, request: Request):
        w, b, bk = owner(request)
        d = await asyncio.to_thread(b.doc_get, bk, "apply_shots", m._key(key))
        if not d:
            raise HTTPException(404)
        return Response(base64.b64decode(d["b64"]), media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})

    # ------------------------------------------------------------ Option A: answer new questions once, then retry
    @app.post("/api/apply/{key}/answers")
    async def apply_answers(key: str, body: AnswersIn, request: Request):
        w, b, bk = owner(request)
        a = await asyncio.to_thread(b.get_application, bk, m._key(key))
        if not a:
            raise HTTPException(404)
        ap = a.get("apply") or {}
        pend = {p["id"]: p for p in ap.get("pending") or []}
        bank = await asyncio.to_thread(b.doc_get, bk, "apply", "bank") or {}
        saved, missing = 0, []
        given = {x.id: x.value for x in body.answers}
        for pid, p in pend.items():
            v = given.get(pid)
            if v in (None, "", []):
                if p.get("required"):
                    missing.append(p["label"][:80])
                continue
            A.learn(bank, p, v, check=(str(v).lower() in ("yes", "true")) if p.get("kind") == "checkbox" else None, by="you")
            saved += 1
        if missing:
            raise HTTPException(422, "Answer every required question: " + "; ".join(missing[:4]))
        await asyncio.to_thread(b.doc_set, bk, "apply", "bank", bank)
        rec = {**ap, "state": "queued", "reason": f"{saved} answer(s) saved - the agent will retry", "pending": [], "at": time.time()}
        await asyncio.to_thread(b.update_application, bk, key, {"apply": rec, "updated": time.time()})
        if body.retry:
            kind = "submit" if ap.get("approved") else "prepare"     # never submits without your approval
            await asyncio.to_thread(Q.enqueue, b, bk, kind, [{"key": key, "label": _label(a)}], "Prepare applications")
            Q.ensure_worker(b, bk, kind)
        return {"saved": saved, "apply": rec}

    @app.get("/api/apply/bank")
    async def apply_bank(request: Request):
        w, b, bk = owner(request)
        return {"std": {k: v for k, v in R.std_answers().items() if not k.startswith("_")},
                "learned": await asyncio.to_thread(b.doc_get, bk, "apply", "bank") or {}}

    @app.post("/api/apply/{key}/mark-applied")
    async def apply_mark(key: str, request: Request):
        w, b, bk = owner(request)
        return await _mark(b, bk, m._key(key), "you (Kairo Fill)")

    async def _mark(b, bk, key, by):
        a = await asyncio.to_thread(b.get_application, bk, key)
        if not a:
            raise HTTPException(404)
        now = time.time()
        if a.get("status") in ("applied", "oa", "interview", "offer"):
            return {"ok": True, "key": key, "already": True}
        ap = {**(a.get("apply") or {}), "state": "submitted_by_you" if "Chrome" not in by else "submitted",
              "reason": "you submitted it with Kairo Fill" if "Chrome" not in by else "submitted by Kairo in your Chrome", "at": now, "pending": []}
        await asyncio.to_thread(b.update_application, bk, key, {
            "status": "applied", "applied_at": now, "applied_by": "kairo-chrome" if "Chrome" in by else "you", "apply": ap, "updated": now,
            "history": (a.get("history") or []) + [{"status": "applied", "at": now, "by": by}]})
        await asyncio.to_thread(b.update_job, bk, key, {"application": {"status": "applied", "ats_match": a.get("ats_match")}})
        await asyncio.to_thread(b.doc_set, bk, "apply_log", f"{int(now * 1000)}_{key}", {"at": now, "key": key, "company": a.get("company"), "state": "submitted", "by": "kairo-chrome" if "Chrome" in by else "you"})
        return {"ok": True, "key": key, "company": a.get("company"), "title": a.get("title")}

    # ------------------------------------------------------------ Option C: Jarvis Fill (bookmark on Android, extension on laptop)
    @app.post("/api/fill/resolve")
    async def fill_resolve(body: FillIn, request: Request):
        w, b, bk = owner(request)
        a = await asyncio.to_thread(R.match_app, b, bk, body.url, body.title)
        job = (await asyncio.to_thread(b.get_job, bk, a["key"]) or {}) if a else {}
        if a:
            job = {**job, "company": a.get("company"), "title": a.get("title")}
        else:
            t = body.title or ""
            job = {"company": None, "title": t[:120], "description": ""}
        fields = [f for f in body.fields if isinstance(f, dict) and f.get("id")][:400]
        ctx = await asyncio.to_thread(R.ctx_for, b, bk, job, True)
        res = A.resolve(fields, ctx)
        review = []
        if body.auto or ctx.autopilot:
            # autopilot: every new question (required or optional) and every essay is answered from your records
            optional_q = [{"id": x["id"], "label": x["label"], "kind": next((f.get("kind") for f in fields if f["id"] == x["id"]), "text"),
                           "options": next((f.get("options") or [] for f in fields if f["id"] == x["id"]), []), "required": False,
                           "key": A.norm_label(x["label"], job.get("company")), "category": None, "why": "optional"}
                          for x in res["skipped"] if x.get("why", "").startswith("optional, no saved") and x.get("label")]
            ap = await A.autopilot_answers(res["pending"] + optional_q, res["essays"], ctx)
            res["answers"] += ap["answers"]
            review += [a["id"] for a in ap["answers"]]
            if ap["answers"]:
                bank = await asyncio.to_thread(b.doc_get, bk, "apply", "bank") or {}
                if A.remember_auto(bank, res["pending"] + optional_q, ap["answers"]):
                    await asyncio.to_thread(b.doc_set, bk, "apply", "bank", bank)
            res["pending"] = [p for p in ap["still"] if p.get("required")]
            res["essays"] = []
        # you are at the keyboard: every essay and new question is filled with a draft and outlined in blue for you to read
        drafts = await A.draft_essays(res["essays"], ctx) if res["essays"] else {}
        out = [{k: v for k, v in x.items() if k in ("id", "value", "option", "options", "check", "search")} for x in res["answers"] if not x.get("file")]
        for e in res["essays"]:
            t = (drafts.get(e["id"]) or {}).get("text")
            if t:
                out.append({"id": e["id"], "value": t})
                review.append(e["id"])
        if res["pending"]:
            await A.draft_pending(res["pending"], ctx)
        unresolved = []
        for p in res["pending"]:
            if p.get("draft"):
                out.append({"id": p["id"], "value": p["draft"], "option": p["draft"] if p.get("options") else None})
                review.append(p["id"])
            else:
                unresolved.append({"id": p["id"], "label": p["label"][:200]})
        unresolved += [{"id": h["id"], "label": h["label"][:200], "reason": h["reason"]} for h in res["human"] if not h["reason"].startswith("the site needs")]
        files = [x for x in res["answers"] if x.get("file") == "resume"]
        note = ""
        if files:
            f = await asyncio.to_thread(b.get_file, bk, a["key"], "resume") if a else None
            if f:
                b64 = base64.b64encode(bytes(f["data"])).decode()
                for x in files:
                    out.append({"id": x["id"], "file": {"name": f["name"], "b64": b64, "mime": DOCX}})
            else:
                unresolved += [{"id": x["id"], "label": "Resume upload"} for x in files]
                note = "No tailored resume matched this page - attach one yourself." if not a else "Build the resume for this job first."
        return {"job": {"key": a["key"], "company": a.get("company"), "title": a.get("title")} if a else None,
                "answers": out, "review": review, "unresolved": unresolved, "note": note,
                "can_submit": bool(a) and not unresolved and not res["human"]}

    # ------------------------------------------------------------ Kairo Fill "Apply to all" (runs in YOUR Chrome)
    @app.get("/api/fill/queue")
    async def fill_queue(request: Request, limit: int = 0):
        """Jobs for the extension to apply to, within today's limit (30) and one per company per week.
        Phase 1 (2026-11-10): Workday is left out until Workday mode exists; each job comes with the direct form URL."""
        w, b, bk = owner(request)
        from jarvis.v3.apply import bot as _B
        from jarvis.v3 import practice as _P
        from jarvis.discovery.ats import parse_ats_url
        keys = list(dict.fromkeys(await asyncio.to_thread(R.queue_keys, b, bk) + await asyncio.to_thread(R.retry_keys, b, bk)))
        from jarvis.v3 import fresh as _F
        jobs_by = {k: (await asyncio.to_thread(b.get_job, bk, k) or {}) for k in keys}
        keys.sort(key=lambda k: not _F.is_fresh(jobs_by[k]))          # 24-Hour Jobs first: timing matters there
        cand, used = [], set()
        for k in keys:
            a = await asyncio.to_thread(b.get_application, bk, k)
            if not a or not a.get("apply_url") or R._co(a.get("company")) in used:
                continue
            ref = parse_ats_url(a["apply_url"])
            if (ref and ref.kind == "workday") or "myworkdayjobs" in a["apply_url"]:
                continue                                               # Workday: phase 2
            from jarvis.v3 import guard as G
            ok_site, why_site = G.site_allowed(a["apply_url"], a.get("company"))
            if not ok_site:                                            # Kairo guard: the browser only acts on ATS / employer sites
                await asyncio.to_thread(G.log, b, bk, "browser_site", [{"kind": "site_blocked", "text": why_site}], k, "not sent to the extension")
                continue
            ok, why = await asyncio.to_thread(R.limits_ok, b, bk, a.get("company"))
            if not ok:
                if "daily limit" in why:
                    break
                continue
            used.add(R._co(a.get("company")))
            cand.append(a)
            if len(cand) >= (min(limit, R.DAILY) if limit > 0 else R.DAILY) * 2:
                break                                                  # spare ones in case the supervisor holds some
        st0 = await asyncio.to_thread(R.settings, b, bk)
        if st0["supervisor"]:                                          # the supervising agent decides (approved ones skip it)
            from jarvis.v3.apply import supervisor as SUP
            sem = asyncio.Semaphore(4)

            async def judge(a):
                if (a.get("apply") or {}).get("approved"):
                    return {"decision": "apply"}
                async with sem:
                    return await SUP.gate(b, bk, a["key"])
            ds = await asyncio.gather(*[judge(a) for a in cand])
            cand = [a for a, d in zip(cand, ds) if d.get("decision") == "apply"]
        cap = min(limit, R.DAILY) if limit > 0 else R.DAILY
        out = []
        for a in cand[:cap]:
            kind, form, _ = _B.form_target(a.get("apply_url"), a.get("company"))
            if kind == "greenhouse" and "/embed/" in (form or "") and parse_ats_url(a["apply_url"]) and parse_ats_url(a["apply_url"]).token:
                form = a["apply_url"]                                  # the board page has the same form, with its own styling
            from jarvis.v3 import guard as G
            out.append({"key": a["key"], "company": a.get("company"), "title": a.get("title"), "url": form or a.get("apply_url"),
                        "posting": a.get("apply_url"), "ats": kind or "site", "fresh": _F.is_fresh(jobs_by.get(a["key"]) or {}),
                        "allowed": G.allowed_hosts(form or a.get("apply_url"), a.get("company")),
                        # demo deployment: the fictional candidate submits only on the practice employer site
                        "submit": (not _P.enabled()) or kind == "practice"})
        st = await asyncio.to_thread(R.settings, b, bk)
        return {"jobs": out, "auto_submit": st["auto_submit"], "daily_limit": R.DAILY}

    @app.post("/api/fill/result")
    async def fill_result(body: FillResultIn, request: Request):
        """What happened in your Chrome for one job: submitted, or why it stopped (shown on the card)."""
        w, b, bk = owner(request)
        key = m._key(body.key)
        a = await asyncio.to_thread(b.get_application, bk, key)
        if not a:
            raise HTTPException(404)
        now = time.time()
        if body.shot:
            await asyncio.to_thread(R._save_shot, b, bk, key, body.shot)
        await asyncio.to_thread(b.doc_set, bk, "chrome_runs", f"{int(now * 1000)}_{key}",
                                {"at": now, "key": key, "company": a.get("company"), "state": body.state,
                                 "reason": body.reason[:300], "elapsed_s": body.elapsed_s, "url": body.url[:500]})
        if body.state == "submitted":
            out = await _mark(b, bk, key, "Kairo (your Chrome)")
            if body.shot:
                await asyncio.to_thread(b.update_application, bk, key, {"apply": {**((await asyncio.to_thread(b.get_application, bk, key)) or {}).get("apply", {}), "has_shot": True, "elapsed_s": body.elapsed_s}})
            return out
        st = body.state if body.state in ("needs_you", "closed", "failed", "unverified") else "needs_you"
        ap = {**(a.get("apply") or {}), "state": st, "reason": f"Kairo Fill (your Chrome): {body.reason}"[:600], "at": now,
              "answers_used": body.answers_used[:120] or (a.get("apply") or {}).get("answers_used"), "ats": "chrome",
              "has_shot": bool(body.shot) or bool((a.get("apply") or {}).get("has_shot")), "elapsed_s": body.elapsed_s}
        await asyncio.to_thread(b.update_application, bk, key, {"apply": ap, "updated": now,
                                "history": (a.get("history") or []) + [{"event": "chrome_apply", "state": st, "note": body.reason[:160], "at": now}]})
        if st == "unverified":
            await asyncio.to_thread(b.doc_set, bk, "apply_log", f"{int(now * 1000)}_{key}", {"at": now, "key": key, "company": a.get("company"), "state": "unverified"})
        return {"ok": True, "state": st}

    @app.get("/api/guard/events")
    async def guard_events(request: Request):
        """Every guardrail decision (what was removed or blocked, where, why) - evidence for the evaluation report."""
        w, b, bk = owner(request)
        rows = sorted(await asyncio.to_thread(b.doc_list, bk, "guard_events"), key=lambda r: -(r.get("at") or 0))[:200]
        jobs = [j for j in await asyncio.to_thread(b.list_jobs, bk, 2000) if j.get("guard")]
        return {"events": rows, "jobs_cleaned": len(jobs)}

    @app.get("/api/fill/runs")
    async def fill_runs(request: Request):
        """The last Kairo Fill results from your Chrome: submitted / stopped, why, and how long each took."""
        w, b, bk = owner(request)
        rows = sorted(await asyncio.to_thread(b.doc_list, bk, "chrome_runs"), key=lambda r: -(r.get("at") or 0))[:100]
        done = [r for r in rows if r.get("elapsed_s")]
        return {"runs": rows, "submitted": sum(r.get("state") == "submitted" for r in rows),
                "avg_minutes": round(sum(r["elapsed_s"] for r in done) / len(done) / 60, 1) if done else None}

    @app.post("/api/fill/code")
    async def fill_code(request: Request, since: float = 0):
        """The security code a site just emailed you (read from Gmail), for Kairo Fill to type in."""
        owner(request)
        return {"code": await R._gmail_code(since or time.time() - 300)}

    @app.post("/api/fill/mark-applied")
    async def fill_mark(body: FillIn, request: Request):
        w, b, bk = owner(request)
        key = body.key
        if not key:
            a = await asyncio.to_thread(R.match_app, b, bk, body.url, body.title)
            if not a:
                raise HTTPException(404, "This page does not match a job with a resume in Jarvis - mark it on the Resume page instead.")
            key = a["key"]
        return await _mark(b, bk, m._key(key), "you (Kairo Fill)")

    @app.get("/fill", response_class=HTMLResponse)
    async def fill_page():
        return HTMLResponse((STATIC / "fill.html").read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})

    @app.get("/fill/install", response_class=HTMLResponse)
    async def fill_install(request: Request):
        code = fill_script(origin_of(request))
        bm = "javascript:" + _encode(code)
        page = (STATIC / "fill-install.html").read_text(encoding="utf-8")
        return HTMLResponse(page.replace("__BOOKMARKLET_JSON__", json.dumps(bm)).replace("__ORIGIN__", origin_of(request)),
                            headers={"Cache-Control": "no-store"})

    @app.get("/fill/jarvis-fill-extension.zip")
    async def fill_extension(request: Request):
        """Kairo Fill for Chrome: 'Fill this page' plus 'Apply to all prepared jobs' (runs in your own browser)."""
        origin = origin_of(request)
        ext = STATIC / "ext"
        core = (STATIC / "fillcore.js").read_text(encoding="utf-8")
        core_js = ("window.JarvisFillCore = (window.JarvisFillCore && window.JarvisFillCore.version === '2') ? window.JarvisFillCore : "
                   "(function(){\n" + core + "\nreturn JarvisFillCore;})();\n")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("kairo-fill/manifest.json", json.dumps({
                "manifest_version": 3, "name": "Kairo Fill (Demo)" if os.environ.get("KAIRO_DEMO") == "1" else "Kairo Fill", "version": "2.1",
                "description": "Fills and submits your prepared Kairo job applications in your own Chrome, one at a time.",
                "permissions": ["tabs", "scripting", "storage", "notifications", "alarms"], "host_permissions": ["<all_urls>"],
                "icons": {"128": "icon.png"},
                "action": {"default_title": "Kairo Fill", "default_popup": "popup.html", "default_icon": {"128": "icon.png"}},
                "background": {"service_worker": "background.js"}}, indent=2))
            z.writestr("kairo-fill/icon.png", (ext / "icon.png").read_bytes())
            z.writestr("kairo-fill/background.js", (ext / "background.js").read_text(encoding="utf-8").replace("__ORIGIN__", origin))
            z.writestr("kairo-fill/popup.html", (ext / "popup.html").read_text(encoding="utf-8"))
            z.writestr("kairo-fill/popup.js", (ext / "popup.js").read_text(encoding="utf-8"))
            z.writestr("kairo-fill/core.js", core_js)
            z.writestr("kairo-fill/fill.js", fill_script(origin))
            z.writestr("kairo-fill/README.txt", f"Kairo Fill for {origin}\n1. Unzip.\n2. chrome://extensions -> Developer mode on -> "
                       "Load unpacked -> choose the kairo-fill folder (remove the old Jarvis Fill first).\n3. Sign in to Kairo in this Chrome.\n"
                       "4. Click the Kairo Fill icon -> 'Apply to all prepared jobs'. Keep Chrome open; it applies one job at a time.\n"
                       "   Jobs it cannot finish stay open in a tab, and the reason shows on the job card in Kairo.\n")
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="kairo-fill-extension.zip"', "Cache-Control": "no-store"})

    @app.get("/fill/kairo-fill-extension.zip")
    async def fill_extension2(request: Request):
        return await fill_extension(request)


def _encode(code: str) -> str:
    from urllib.parse import quote
    return quote(code, safe="(){}[];,=!+-*/<>?:._~'\"&|^$@ ")
