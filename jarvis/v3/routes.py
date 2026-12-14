"""v3 HTTP routes, installed by main.py when JARVIS_V3=1. Every route is owner-only."""
from __future__ import annotations

import asyncio
import base64
import os
import secrets
import threading
import time

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from jarvis.v3 import fresh, housekeeping, intake, jobqueue as Q, mail

_RUNNERS: dict = {}          # background tasks kept so they are not garbage-collected


class UploadFile_(BaseModel):
    name: str = Field(default="upload", max_length=200)
    mime: str = Field(max_length=80)
    data_b64: str = Field(max_length=12_000_000)


class UploadIn(BaseModel):
    """One file (name/mime/data_b64) or several (files=[...]); up to 10 images or PDFs in one go."""
    name: str = Field(default="upload", max_length=200)
    mime: str = Field(default="", max_length=80)
    data_b64: str = Field(default="", max_length=12_000_000)
    files: list[UploadFile_] = Field(default_factory=list, max_length=10)


class PauseIn(BaseModel):
    paused: bool


class MoveIn(BaseModel):
    status: str = Field(max_length=20)                 # applied | oa | interview | rejected | offer
    stage: str | None = Field(default=None, max_length=20)     # for rejected: the stage it was rejected at
    note: str | None = Field(default=None, max_length=1000)


class SayIn(BaseModel):
    text: str = Field(max_length=1200)


class LinkIn(BaseModel):
    url: str = Field(max_length=2000)


OPEN_PATHS = ("/api/login", "/api/logout", "/api/me", "/api/cron/tick", "/api/mail/callback")
OWNER = None                 # set in install(): the owner identity used by background work


def blocked(path: str, is_owner: bool) -> bool:
    """Owner-only app: every API route needs the owner session, except sign-in, the scheduler tick (its own secret)
    and the Microsoft sign-in callback (checked by its one-time state). /tools/mcp is not gated here: the agents call
    it in-process, and owner data behind it already needs the server-side owner key (accounts.verify_account)."""
    return path.startswith("/api/") and not path.startswith(OPEN_PATHS) and not is_owner


def install(app, m):
    """m = the main module (who, board_for, _board_analyze, _ANALYZE_LOCKS, BOARD)."""

    def owner(request: Request):
        w = m.who(request)
        if w.mode != "owner":
            raise HTTPException(401, "sign in as the owner")
        return w, *m.board_for(w)

    if os.environ.get("JARVIS_OWNER_ONLY") == "1":

        def _is_owner(request) -> bool:
            # runs as the OUTERMOST middleware (before demo_visitor sets request.state.demo_sid), so never call m.who()
            acc = m.accounts
            if not acc.auth_enabled():
                return acc.dev_bypass() and acc.default_account() == "owner" and os.environ.get("JARVIS_LOCAL_MODE") != "demo"
            return acc.read_session(request.cookies.get(m.COOKIE)) == "owner"

        @app.middleware("http")
        async def owner_only(request: Request, call_next):
            path = request.url.path
            if path.startswith("/api/") and blocked(path, _is_owner(request)):
                return JSONResponse({"detail": "Kairo is owner-only - sign in"}, status_code=401)
            return await call_next(request)

    from jarvis.v3.apply import routes as _apply_routes
    _apply_routes.install(app, m, owner)
    from jarvis.v3 import practice as _practice          # demo deployment only (KAIRO_DEMO=1): practice employer site
    _practice.install(app, m)
    from jarvis.v3 import memory as _memory              # long-term memory: list / add / delete what Kairo remembers
    _memory.install(app, m)

    async def analyze_one(w, b, bk, key):
        lock = m._ANALYZE_LOCKS.setdefault((bk, key), threading.Lock())
        while not lock.acquire(blocking=False):
            await asyncio.sleep(0.05)
        try:
            return await m._board_analyze(key, None, w, b, bk, False)
        finally:
            lock.release()

    # ------------------------------------------------------------ save / link / upload
    @app.post("/api/board/jobs/{key}/save")
    async def save_job(key: str, request: Request):
        w, b, bk = owner(request)
        r = await asyncio.to_thread(housekeeping.save_job, b, bk, key)
        if not r:
            raise HTTPException(404, "job not found")
        return {"key": key, "screening": r.get("screening"), "screening_reason": r.get("screening_reason"), "saved": True}

    @app.post("/api/board/jobs/{key}/link")
    async def add_link(key: str, body: LinkIn, request: Request):
        w, b, bk = owner(request)
        if not body.url.lower().startswith(("http://", "https://")):
            raise HTTPException(422, "paste the full posting link (https://...)")
        j = await asyncio.to_thread(b.get_job, bk, key)
        if not j:
            raise HTTPException(404, "job not found")
        chk = await asyncio.to_thread(intake.check_link, body.url, j.get("company") or "", j.get("title") or "")
        if not chk["ok"]:                                   # automatic official-link check before anything else
            raise HTTPException(422, f"That link did not pass the check: {chk['why']}.")
        body.url = chk.get("url") or body.url
        await asyncio.to_thread(b.update_job, bk, key, {"apply_url": body.url, "needs_link": False, "screening": "pending",
                                                         "screening_reason": None, "description": "", "analysis": None,
                                                         "warnings": ["requirements_not_read"]})
        return await analyze_one(w, b, bk, key)

    @app.post("/api/board/upload")
    async def upload(body: UploadIn, request: Request):
        """Screenshots / images / PDFs of job posts - several at once; every PDF page is read (scanned pages too).
        Each job's official posting is looked up and its link checked automatically (it must open, still be live and
        name the same company and role); jobs whose official link cannot be confirmed go to Needs Review."""
        w, b, bk = owner(request)
        files = list(body.files) or ([UploadFile_(name=body.name, mime=body.mime, data_b64=body.data_b64)] if body.data_b64 else [])
        if not files:
            raise HTTPException(422, "no file received")
        t0 = time.perf_counter()
        found, errors, models, pages = [], [], set(), 0
        for f in files:
            try:
                data = base64.b64decode(f.data_b64.split(",")[-1], validate=False)
            except Exception:  # noqa: BLE001
                errors.append(f"{f.name}: could not read the file")
                continue
            ex = await intake.extract_jobs(data, f.mime.lower())
            pages += int(ex.get("pages") or 1)
            if ex["error"]:
                errors.append(f"{f.name}: {ex['error']}")
                continue
            models.add(ex["model"])
            found += [{**j, "_file": f.name} for j in ex["jobs"]]
        found = intake.dedupe(found)
        if not found and errors:
            raise HTTPException(422, "; ".join(errors)[:600])
        ready, need = await asyncio.to_thread(intake.to_board_jobs, found)
        run = "upload-" + time.strftime("%Y%m%d%H%M%S")
        if ready:
            await asyncio.to_thread(b.save_jobs, bk, ready, run, "pending")
        if need:
            await asyncio.to_thread(b.save_jobs, bk, need, run, "needs_review")
            from jarvis.board import job_key
            for j in need:                                    # the reason shown on the card
                await asyncio.to_thread(b.update_job, bk, job_key(j["company"], j["title"]),
                                        {"screening_reason": j.get("link_note") or "From your upload: official posting not found - paste its link"})
        if ready:                                            # analyze the new pending ones straight away (durable queue)
            from jarvis.board import job_key
            await asyncio.to_thread(Q.enqueue, b, bk, "analyze", [{"key": job_key(j["company"], j["title"]),
                                                                  "label": f"{j['company']} - {j['title']}"} for j in ready], "Analyze uploads")
            Q.ensure_worker(b, bk, "analyze")
        return {"found": len(found), "files": len(files), "pages": pages, "added_pending": len(ready), "needs_link": len(need),
                "model": ", ".join(sorted(m_ for m_ in models if m_)), "errors": errors,
                "jobs": [{"company": j["company"], "title": j["title"], "official": j in ready, "link_check": j.get("link_check"),
                          "file": j.get("_file")} for j in ready + need],
                "elapsed_s": round(time.perf_counter() - t0, 1)}

    # ------------------------------------------------------------ analyze all (durable queue on the server)
    global OWNER
    OWNER = m.Who("owner", "owner")

    def pending_keys(b, bk):
        return [j for j in b.list_jobs(bk, limit=2000)
                if (j.get("screening") or "pending") == "pending" and not j.get("needs_link") and not j.get("application")]

    async def analyze_handler(b, bk, item):
        try:
            r = await analyze_one(OWNER, b, bk, item["key"])
        except HTTPException as e:
            if e.status_code == 410:
                return {"_state": "done", "_note": "posting removed - moved to Rejected", "screening": "rejected"}
            if e.status_code == 404:
                return {"_state": "skipped", "_note": "the job was removed from the board"}
            raise RuntimeError(e.detail) from e
        return {"screening": r.get("screening"), "_note": r.get("screening")}

    Q.HANDLERS["analyze"] = analyze_handler

    async def qsum(b, bk, kind):
        q = await asyncio.to_thread(Q.get, b, bk, kind)
        if q.get("running"):
            Q.ensure_worker(b, bk, kind)
        return Q.summary(q)

    @app.post("/api/board/analyze-all")
    async def analyze_all(request: Request):
        w, b, bk = owner(request)
        q = await asyncio.to_thread(Q.get, b, bk, "analyze")
        if q.get("running"):
            Q.ensure_worker(b, bk, "analyze")
            return Q.summary(q)
        jobs = await asyncio.to_thread(pending_keys, b, bk)
        st = await asyncio.to_thread(Q.enqueue, b, bk, "analyze", [{"key": j["key"], "label": f"{j.get('company')} - {j.get('title')}"}
                                                                   for j in jobs], "Analyze all", "you", True)
        Q.ensure_worker(b, bk, "analyze")
        return st

    @app.get("/api/board/analyze-all")
    async def analyze_all_status(request: Request):
        w, b, bk = owner(request)
        return await qsum(b, bk, "analyze")

    @app.post("/api/board/analyze-all/stop")
    async def analyze_all_stop(request: Request):
        w, b, bk = owner(request)
        return await asyncio.to_thread(Q.stop, b, bk, "analyze")

    @app.post("/api/board/analyze-all/retry")
    async def analyze_all_retry(request: Request):
        w, b, bk = owner(request)
        st = await asyncio.to_thread(Q.retry_failed, b, bk, "analyze")
        Q.ensure_worker(b, bk, "analyze")
        return st

    # ------------------------------------------------------------ 24-Hour Jobs + the daily 6 AM run
    async def daily_handler(b, bk, item):
        """One fresh job: analyze, then build its tailored resume - the same functions as the two buttons."""
        from jarvis import accounts
        from jarvis.llm import router
        from jarvis.v3 import fit
        key = item["key"]
        with router.meter() as mt:
            j = await asyncio.to_thread(b.get_job, bk, key)
            if not j:
                return {"_state": "skipped", "_note": "the job was removed from the board", "cost": mt.as_dict()}
            built, note = False, None
            try:
                if not j.get("analysis"):
                    await analyze_one(OWNER, b, bk, key)
                    j = await asyncio.to_thread(b.get_job, bk, key)
                a = await asyncio.to_thread(b.get_application, bk, key)
                if j.get("screening") != "analyzed":
                    note = f"not built: {j.get('screening')} ({j.get('screening_reason') or 'see the card'})"
                elif fit.assess(j, a)["level"] != "ok":
                    note = "not built: low fit - " + "; ".join(fit.assess(j, a)["reasons"])[:160]
                elif not a:
                    await m._build_and_save(OWNER, b, bk, key, j)
                    built = True
                from jarvis.v3.apply import runner as _R
                st = await asyncio.to_thread(_R.settings, b, bk)
                if (built or a) and (st["auto_apply_24h"] or st["auto_submit"]) and j.get("screening") == "analyzed" \
                        and fit.assess(j, await asyncio.to_thread(b.get_application, bk, key))["level"] == "ok":
                    # 24-Hour Jobs: applied right after the resume is built, ahead of everything else waiting (timing matters).
                    # The supervising agent decides apply / skip / hold inside apply_one; no approval from you.
                    fresh24 = bool(st["auto_apply_24h"])
                    await asyncio.to_thread(Q.enqueue, b, bk, "submit", [{"key": key, "label": item.get("label") or key,
                                            **({"data": {"fresh": True}} if fresh24 else {})}], "Apply to all", "daily run", False, fresh24)
                    Q.ensure_worker(b, bk, "submit")
                await asyncio.to_thread(b.update_job, bk, key, {"fresh_error": None})
            except HTTPException as e:
                await asyncio.to_thread(b.update_job, bk, key, {"fresh_error": str(e.detail)[:200]})
                raise RuntimeError(e.detail) from e
            except Exception as e:  # noqa: BLE001
                await asyncio.to_thread(b.update_job, bk, key, {"fresh_error": f"{type(e).__name__}: {str(e)[:160]}"})
                raise
        return {"built": built, "_note": note, "cost": mt.as_dict()}

    Q.HANDLERS["daily"] = daily_handler
    Q.ON_DONE["daily"] = fresh.finish_run

    async def start_daily(b, bk, by):
        from jarvis import accounts
        prof = accounts.data("owner")["profile"]
        _RUNNERS[("daily", bk)] = asyncio.create_task(fresh.run_daily(b, bk, prof, by=by))

    @app.get("/api/fresh")
    async def fresh_list(request: Request):
        w, b, bk = owner(request)
        await asyncio.to_thread(fresh.expire, b, bk)
        jobs = await asyncio.to_thread(fresh.fresh_jobs, b, bk)
        q = await qsum(b, bk, "daily")
        cur = {it["key"]: it for it in q.get("items") or []}
        for j in jobs:
            it = cur.get(j["key"])
            if it and it["state"] == "running":
                j["stage"] = "analyzing" if not j.get("screening") or j["screening"] == "pending" else "building"
                j["working_since"] = it.get("started")
            elif it and it["state"] == "failed":
                j["stage"], j["error"] = "attention", it.get("error")
            elif it and it["state"] == "queued" and j["stage"] != "ready":
                j["queued"] = True
        return {"jobs": jobs, "daily": await asyncio.to_thread(fresh.public_state, b, bk), "queue": q, "now": time.time()}

    @app.get("/api/daily")
    async def daily_status(request: Request):
        w, b, bk = owner(request)
        return {**await asyncio.to_thread(fresh.public_state, b, bk), "queue": await qsum(b, bk, "daily")}

    @app.post("/api/daily/run")
    async def daily_run_now(request: Request):
        w, b, bk = owner(request)
        st = await asyncio.to_thread(fresh.get_state, b, bk)
        if st.get("running") and time.time() - float((st.get("last_run") or {}).get("started") or 0) < 900:
            raise HTTPException(409, "a daily run is already searching")
        await start_daily(b, bk, "you (Run now)")
        return {"started": True}

    @app.post("/api/daily/pause")
    async def daily_pause(body: PauseIn, request: Request):
        w, b, bk = owner(request)
        await asyncio.to_thread(fresh.set_state, b, bk, paused=body.paused)
        return await asyncio.to_thread(fresh.public_state, b, bk)

    @app.post("/api/daily/retry")
    async def daily_retry(request: Request):
        w, b, bk = owner(request)
        st = await asyncio.to_thread(Q.retry_failed, b, bk, "daily")
        Q.ensure_worker(b, bk, "daily")
        return st

    # ------------------------------------------------------------ Kairo: replace third-party links already on the board
    def fix_board_links(b, bk, limit_n: int = 60) -> dict:
        from jarvis.board import job_key  # noqa: F401
        from jarvis.v3 import official
        jobs = [j for j in b.list_jobs(bk, limit=2000) if j.get("apply_url") and official.is_third_party(j["apply_url"])][:limit_n]
        rows = [{"key": j["key"], "company": j.get("company"), "title": j.get("title"), "apply_url": j.get("apply_url")} for j in jobs]
        out = official.fix_jobs(rows)
        for r in rows:
            fields = {"apply_url": r.get("apply_url")}
            if r.get("needs_link"):
                fields.update(needs_link=True, origin_note=f"{r.get('link_note')} - paste the employer's link")
            b.update_job(bk, r["key"], fields)
            a = b.get_application(bk, r["key"])
            if a:
                b.update_application(bk, r["key"], {"apply_url": r.get("apply_url")})
        return out

    @app.post("/api/board/fix-links")
    async def fix_links(request: Request):
        w, b, bk = owner(request)
        return await asyncio.to_thread(fix_board_links, b, bk)

    # ------------------------------------------------------------ voice ("Hey Kairo"): ElevenLabs, key stays on the server
    @app.get("/api/voice/config")
    async def voice_config(request: Request):
        owner(request)
        from jarvis.v3 import voice
        return voice.config()

    @app.post("/api/voice/stt")
    async def voice_stt(request: Request):
        """Your recorded command (audio/webm or similar, max 4 MB) -> text, by ElevenLabs Scribe."""
        owner(request)
        from jarvis.v3 import voice
        data = await request.body()
        if not data or len(data) > 4_000_000:
            raise HTTPException(422, "no audio, or the recording is too long")
        try:
            return await voice.transcribe(data, request.headers.get("content-type") or "audio/webm")
        except RuntimeError as e:
            raise HTTPException(502, str(e))

    @app.post("/api/voice/say")
    async def voice_say(body: SayIn, request: Request):
        """Kairo's spoken reply (ElevenLabs Flash, mp3). The page falls back to the browser's voice if this fails."""
        owner(request)
        from fastapi.responses import Response
        from jarvis.v3 import voice
        try:
            audio = await voice.speak(body.text)
        except RuntimeError as e:
            raise HTTPException(502, str(e))
        return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------ scheduler tick (Cloud Scheduler, hourly)
    @app.post("/api/cron/tick")
    async def cron_tick(request: Request):
        secret = os.environ.get("CRON_SECRET", "")
        if not secret or not secrets.compare_digest(request.headers.get("x-cron-secret", ""), secret):
            raise HTTPException(403, "bad cron secret")
        b, bk = m.BOARD, "owner"
        out = {"cleanup": await asyncio.to_thread(housekeeping.cleanup_rejected, b, bk),
               "moved_after_24h": await asyncio.to_thread(fresh.expire, b, bk)}
        st = await asyncio.to_thread(fresh.get_state, b, bk)
        if st.get("running") and time.time() - float((st.get("last_run") or {}).get("started") or 0) > 1800:
            await asyncio.to_thread(fresh.set_state, b, bk, running=False)          # a search cut off by a restart
            st["running"] = False
        if fresh.due(st, time.time()):
            await start_daily(b, bk, "schedule (6 AM PT)")
            out["daily_run"] = "started"
        if mail.configured() and await asyncio.to_thread(mail.connected, b, bk):
            try:
                out["mail"] = await mail.sync(b, bk)
            except Exception as e:  # noqa: BLE001
                out["mail_error"] = f"{type(e).__name__}: {str(e)[:200]}"
            out["reviews_started"] = await kick_reviews(b, bk)
        # approved applications that waited for the daily limit are submitted on a later tick (never unapproved ones)
        from jarvis.v3.apply import runner as _R
        auto = (await asyncio.to_thread(_R.settings, b, bk))["auto_submit"]
        waiting = [a for a in await asyncio.to_thread(b.list_applications, bk)
                   if a.get("status") == "resume_ready" and ((a.get("apply") or {}).get("approved") or auto)
                   and (a.get("apply") or {}).get("state") in ("waiting", "queued")]
        if waiting:
            await asyncio.to_thread(Q.enqueue, b, bk, "submit", [{"key": a["key"], "label": f"{a.get('company')} - {a.get('title')}"}
                                                                 for a in waiting], "Submit approved applications", "scheduler")
            out["approved_resumed"] = len(waiting)
        try:
            out["links_fixed"] = await asyncio.to_thread(fix_board_links, b, bk, 25)
        except Exception as e:  # noqa: BLE001
            out["links_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        out["queues"] = {k: Q.ensure_worker(b, bk, k) for k in ("build", "analyze", "prepare", "submit", "daily")}
        return out

    # ------------------------------------------------------------ email agent
    def redirect_uri(request: Request) -> str:
        base = os.environ.get("PUBLIC_URL") or str(request.base_url).rstrip("/")
        return base.rstrip("/") + "/api/mail/callback"

    @app.get("/api/mail/status")
    async def mail_status(request: Request):
        w, b, bk = owner(request)
        tok = await asyncio.to_thread(b.doc_get, bk, "mail", "token")
        st = await asyncio.to_thread(b.doc_get, bk, "mail", "state") or {}
        return {"configured": mail.configured(), "connected": mail.gmail_mode() or bool(tok and tok.get("refresh_token")), "mailbox": mail.mailbox(),
                "via": "gmail" if mail.gmail_mode() else "microsoft",
                "last_sync": st.get("last_sync"), "last_result": st.get("last_result"), "sync_hours": mail.SYNC_HOURS}

    @app.get("/api/mail/connect")
    async def mail_connect(request: Request):
        w, b, bk = owner(request)
        if not mail.configured():
            raise HTTPException(503, "Microsoft app is not configured yet (MS_CLIENT_ID / MS_CLIENT_SECRET)")
        state = secrets.token_urlsafe(24)
        await asyncio.to_thread(b.doc_set, bk, "mail", "oauth_state", {"state": state, "at": time.time()})
        return RedirectResponse(mail.auth_url(redirect_uri(request), state))

    @app.get("/api/mail/callback")
    async def mail_callback(request: Request, code: str = "", state: str = "", error: str = ""):
        saved = await asyncio.to_thread(m.BOARD.doc_get, "owner", "mail", "oauth_state") or {}
        if error or not code or not saved.get("state") or not secrets.compare_digest(state, saved["state"]) or time.time() - saved.get("at", 0) > 900:
            return RedirectResponse("/?mail=failed")
        t = await asyncio.to_thread(mail.exchange_code, code, redirect_uri(request))
        tok = {"access_token": t["access_token"], "refresh_token": t.get("refresh_token"), "expires_at": time.time() + int(t.get("expires_in", 3600))}
        await asyncio.to_thread(m.BOARD.doc_set, "owner", "mail", "token", tok)
        who = (await asyncio.to_thread(mail.Graph(m.BOARD, "owner").me))
        if who != mail.mailbox():                               # only this mailbox may be connected
            await asyncio.to_thread(m.BOARD.doc_set, "owner", "mail", "token", {})
            return RedirectResponse("/?mail=wrong_account")
        return RedirectResponse("/?mail=connected")

    @app.post("/api/mail/sync")
    async def mail_sync(request: Request):
        w, b, bk = owner(request)
        try:
            r = await mail.sync(b, bk, force=True)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        r["reviews_started"] = await kick_reviews(b, bk)
        return r

    # ------------------------------------------------------------ Kairo: move a card yourself + rejection review
    from jarvis.v3 import rejection as RJ
    DASH = ("applied", "oa", "interview", "rejected", "offer")

    async def kick_reviews(b, bk, limit_n: int = 5) -> int:
        """Rejection reviews for cards that just moved to Rejected (background, a few at a time)."""
        apps = [a for a in await asyncio.to_thread(b.list_applications, bk) if a.get("review_pending")][:limit_n]

        async def go():
            for a in apps:
                evs = [e for e in await asyncio.to_thread(b.doc_list, bk, "mail_events") if e.get("app_key") == a["key"] and e.get("to") == "rejected" and not e.get("undone")]
                try:
                    await RJ.run_and_save(b, bk, a["key"], max(evs, key=lambda e: e.get("at", 0)) if evs else None)
                except Exception as e:  # noqa: BLE001 - the card keeps a button to try again
                    await asyncio.to_thread(b.update_application, bk, a["key"], {"review_pending": False,
                                            "rejection_review": {"at": time.time(), "error": f"{type(e).__name__}: {str(e)[:160]}"}})
        if apps:
            _RUNNERS[("reviews", bk, time.time())] = asyncio.create_task(go())
        return len(apps)

    @app.post("/api/board/applications/{key}/move")
    async def move_card(key: str, body: MoveIn, request: Request):
        """Move an Application Dashboard card yourself (e.g. a rejection that came to another mailbox). Recorded like an
        email move, so 'Undo this move' works; a move to Rejected starts the rejection review."""
        w, b, bk = owner(request)
        a = await asyncio.to_thread(b.get_application, bk, m._key(key))
        if not a:
            raise HTTPException(404)
        if body.status not in DASH:
            raise HTTPException(422, "move to applied, oa, interview, rejected or offer")
        if a.get("status") not in DASH:
            raise HTTPException(409, "only applications you have applied to are on the Application Dashboard")
        now, frm = time.time(), a.get("status")
        if frm == body.status:
            return {"ok": True, "unchanged": True}
        eid = f"manual-{int(now * 1000)}-{key}"
        ev = {"id": eid, "app_key": key, "company": a.get("company"), "title": a.get("title"), "from": frm, "to": body.status,
              "kind": "manual", "summary": f"Moved by you{': ' + body.note if body.note else ''}", "links": [], "subject": "Moved by you",
              "sender": "you", "received": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "web_link": None, "event_time": None,
              "deadline": None, "calendar_ids": [], "calendar_error": None, "body": body.note or "", "at": now, "undone": False}
        await asyncio.to_thread(b.doc_set, bk, "mail_events", eid, ev)
        fields = {"status": body.status, "updated": now,
                  "history": (a.get("history") or []) + [{"at": now, "status": body.status, "by": "user", "email": (body.note or "")[:120]}]}
        if body.status == "rejected":
            fields.update(rejected_stage=body.stage if body.stage in DASH[:3] else frm, review_pending=True,
                          rejection_note=body.note or a.get("rejection_note"))
        await asyncio.to_thread(b.update_application, bk, key, fields)
        await asyncio.to_thread(b.update_job, bk, key, {"application": {"status": body.status, "ats_match": a.get("ats_match")}})
        started = await kick_reviews(b, bk) if body.status == "rejected" else 0
        return {"ok": True, "event": ev, "review_started": bool(started)}

    @app.post("/api/board/applications/{key}/review")
    async def rejection_review(key: str, request: Request):
        """Run (or re-run) the rejection review now and return it."""
        w, b, bk = owner(request)
        a = await asyncio.to_thread(b.get_application, bk, m._key(key))
        if not a:
            raise HTTPException(404)
        evs = [e for e in await asyncio.to_thread(b.doc_list, bk, "mail_events") if e.get("app_key") == key and e.get("to") == "rejected" and not e.get("undone")]
        return await RJ.run_and_save(b, bk, key, max(evs, key=lambda e: e.get("at", 0)) if evs else None)

    @app.get("/api/mail/events")
    async def mail_events(request: Request):
        w, b, bk = owner(request)
        evs = await asyncio.to_thread(b.doc_list, bk, "mail_events")
        return {"events": sorted(evs, key=lambda e: e.get("at", 0), reverse=True)[:300]}

    @app.post("/api/mail/undo/{event_id}")
    async def mail_undo(event_id: str, request: Request):
        w, b, bk = owner(request)
        try:
            return await asyncio.to_thread(mail.undo, b, bk, event_id)
        except ValueError as e:
            raise HTTPException(409, str(e))
