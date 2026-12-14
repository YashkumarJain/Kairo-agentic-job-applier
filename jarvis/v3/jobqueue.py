"""Durable background queues (Build all resumes, Analyze all, Prepare applications, the daily 6 AM run).

Why: the old queues lived in one server process's memory. Cloud Run runs up to two copies of the server and restarts
them; the page's progress polls could land on the copy that knew nothing ("nothing to do"), and a restart lost the
whole queue - so Build all looked like it crashed and built nothing.

Now each queue is one document in the board store (Firestore in production), so every server copy sees the same queue:

  queues/<kind> = {kind, label, items: [{key, label, state, attempts, error, started, finished, result}],
                   running, stop, lease: {owner, until}, started_at, finished_at, by}

Exactly one worker runs a queue at a time (a lease, renewed every 20 s while it works). Items run ONE AT A TIME through
the same function a single click uses. A transient failure (timeout, rate limit, provider outage, server restart) is
retried up to MAX_ATTEMPTS times; anything else is marked failed with the real reason, and 'Retry failed' queues the
failed items again. If a server copy dies mid-item, the lease expires and the next status poll or the hourly scheduler
tick on any copy picks the queue up again."""
from __future__ import annotations

import asyncio
import gc
import os
import time
import traceback
import uuid

INSTANCE = uuid.uuid4().hex[:12]
LEASE_S = 75                # a worker that has not renewed its lease for this long is presumed dead
RENEW_S = 20
MAX_ATTEMPTS = 2            # tries per item before it is marked failed (a transient error gets one more try)
ITEM_TIMEOUT_S = {"build": 480, "analyze": 150, "prepare": 300, "submit": 300}
COL = "queues"

HANDLERS: dict = {}         # kind -> async handler(board, bk, item) -> dict | None  (registered by the routes)
ON_DONE: dict = {}          # kind -> fn(board, bk, summary, items) called once when the queue empties
WORKERS: dict = {}          # (bk, kind) -> asyncio.Task on this instance
TRANSIENT = ("timeout", "timed out", "rate limit", "ratelimit", "429", "503", "502", "504", "temporarily", "overloaded",
             "all providers failed", "connection", "server restarted", "first-token", "resource exhausted")


def _now() -> float:
    return time.time()


def get(b, bk: str, kind: str) -> dict:
    return b.doc_get(bk, COL, kind) or {}


def _save(b, bk: str, kind: str, q: dict) -> None:
    b.doc_set(bk, COL, kind, q)


def summary(q: dict) -> dict:
    """What the page shows: counts by state, the item in progress, and the failures with their reasons."""
    items = q.get("items") or []
    by = {}
    for it in items:
        by[it["state"]] = by.get(it["state"], 0) + 1
    cur = next((it for it in items if it["state"] == "running"), None)
    done = sum(by.get(s, 0) for s in ("done", "failed", "skipped"))
    return {"kind": q.get("kind"), "label": q.get("label"), "running": bool(q.get("running")), "stop": bool(q.get("stop")),
            "total": len(items), "done": done, "built": by.get("done", 0), "ok": by.get("done", 0), "failed": by.get("failed", 0),
            "skipped": by.get("skipped", 0), "queued": by.get("queued", 0), "by_state": by,
            "current": (cur or {}).get("label"), "current_key": (cur or {}).get("key"),
            "current_started": (cur or {}).get("started"), "started_at": q.get("started_at"), "finished_at": q.get("finished_at"),
            "errors": [f"{it.get('label')}: {it.get('error')}" for it in items if it["state"] == "failed"][:20],
            "failures": [{"key": it["key"], "label": it.get("label"), "error": it.get("error"), "attempts": it.get("attempts", 0)}
                         for it in items if it["state"] == "failed"][:50],
            "items": [{k: it.get(k) for k in ("key", "label", "state", "attempts", "error", "started", "finished")} for it in items][-200:],
            "by": q.get("by"), "lease_alive": _lease_alive(q)}


def _lease_alive(q: dict) -> bool:
    return bool((q.get("lease") or {}).get("until", 0) > _now())


def enqueue(b, bk: str, kind: str, items: list[dict], label: str = "", by: str = "you", replace: bool = False,
            front: bool = False) -> dict:
    """Add items ({key, label}) to the queue; keys already queued or running are not added twice. A finished queue
    starts fresh. Returns the summary."""
    q = get(b, bk, kind)
    finished = not q.get("running")
    old = [] if (replace or finished) else list(q.get("items") or [])
    have = {it["key"] for it in old if it["state"] in ("queued", "running")}
    new = [{"key": it["key"], "label": (it.get("label") or it["key"])[:140], "state": "queued", "attempts": 0, "error": None,
            "started": None, "finished": None, **({"data": it["data"]} if it.get("data") else {})}
           for it in items if it["key"] not in have]
    if front and new:                        # time-critical items (24-Hour Jobs) go before everything still waiting
        i = next((n for n, it in enumerate(old) if it["state"] == "queued"), len(old))
        merged = old[:i] + new + old[i:]
    else:
        merged = old + new
    q = {"kind": kind, "label": label or q.get("label") or kind, "items": merged,
         "running": bool(merged) and any(it["state"] in ("queued", "running") for it in merged),
         "stop": False, "lease": q.get("lease") if not finished else {}, "by": by,
         "started_at": q.get("started_at") if not finished else _now(), "finished_at": None}
    if not q["running"]:
        q["finished_at"] = _now()
    _save(b, bk, kind, q)
    return summary(q)


def stop(b, bk: str, kind: str) -> dict:
    q = get(b, bk, kind)
    if not q:
        return summary({})
    q["stop"] = True
    for it in q.get("items") or []:
        if it["state"] == "queued":
            it.update(state="skipped", error="stopped by you", finished=_now())
    if not any(it["state"] == "running" for it in q.get("items") or []):
        q.update(running=False, finished_at=_now(), lease={})
    _save(b, bk, kind, q)
    return summary(q)


def retry_failed(b, bk: str, kind: str) -> dict:
    q = get(b, bk, kind)
    n = 0
    for it in q.get("items") or []:
        if it["state"] in ("failed", "skipped"):
            it.update(state="queued", attempts=0, error=None, started=None, finished=None)
            n += 1
    if n:
        q.update(running=True, stop=False, finished_at=None)
        if not q.get("started_at"):
            q["started_at"] = _now()
        _save(b, bk, kind, q)
    return {**summary(q), "requeued": n}


def _leaf(e: BaseException) -> BaseException:
    """The real error inside an ExceptionGroup ('unhandled errors in a TaskGroup' says nothing useful)."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return e


def _transient(err: str) -> bool:
    e = (err or "").lower()
    return any(t in e for t in TRANSIENT)


def _patch_item(b, bk: str, kind: str, key: str, **fields) -> dict:
    """Re-read, change one item, save - so a Stop or Retry clicked meanwhile is not overwritten."""
    q = get(b, bk, kind)
    for it in q.get("items") or []:
        if it["key"] == key:
            it.update(fields)
            break
    _save(b, bk, kind, q)
    return q


def _take_lease(b, bk: str, kind: str) -> dict | None:
    q = get(b, bk, kind)
    if not q.get("running") or q.get("stop"):
        return None
    lease = q.get("lease") or {}
    if lease.get("owner") not in (None, INSTANCE) and lease.get("until", 0) > _now():
        return None                                   # another server copy is working on it
    for it in q.get("items") or []:                   # an item left 'running' by a dead worker goes back to the queue
        if it["state"] == "running":                  # (this instance has no live worker either, or we'd not be here)
            if it.get("attempts", 0) >= MAX_ATTEMPTS:
                it.update(state="failed", error="the server restarted twice while working on this - press Retry failed",
                          finished=_now())
            else:
                it.update(state="queued", error="server restarted - trying again")
    q["lease"] = {"owner": INSTANCE, "until": _now() + LEASE_S}
    _save(b, bk, kind, q)
    return q


def _renew(b, bk: str, kind: str) -> None:
    q = get(b, bk, kind)
    if (q.get("lease") or {}).get("owner") == INSTANCE:
        q["lease"]["until"] = _now() + LEASE_S
        _save(b, bk, kind, q)


async def _work(b, bk: str, kind: str) -> None:
    handler = HANDLERS[kind]
    q = await asyncio.to_thread(_take_lease, b, bk, kind)
    if not q:
        return

    async def renewer():
        while True:
            await asyncio.sleep(RENEW_S)
            await asyncio.to_thread(_renew, b, bk, kind)

    ren = asyncio.create_task(renewer())
    try:
        while True:
            q = await asyncio.to_thread(get, b, bk, kind)
            if q.get("stop"):
                break
            nxt = next((it for it in q.get("items") or [] if it["state"] == "queued"), None)
            if not nxt:
                break
            attempts = int(nxt.get("attempts", 0)) + 1
            await asyncio.to_thread(_patch_item, b, bk, kind, nxt["key"], state="running", attempts=attempts,
                                    started=_now(), error=None)
            try:
                res = await asyncio.wait_for(handler(b, bk, nxt), ITEM_TIMEOUT_S.get(kind, 480))
                state = (res or {}).get("_state") or "done"
                await asyncio.to_thread(_patch_item, b, bk, kind, nxt["key"], state=state, finished=_now(),
                                        error=(res or {}).get("_note"),
                                        result={k: v for k, v in (res or {}).items() if not k.startswith("_")} or None)
            except Exception as e0:  # noqa: BLE001 - the card and the queue show the real reason
                e = _leaf(e0)
                err = "took too long (timed out)" if isinstance(e, asyncio.TimeoutError) else \
                    (f"{type(e).__name__}: " if type(e).__name__ not in ("RuntimeError", "HTTPException", "Exception") else "") + \
                    (str(getattr(e, "detail", "") or e)[:300] or type(e).__name__)
                if not isinstance(e, asyncio.TimeoutError) and os.environ.get("KAIRO_DEBUG"):
                    traceback.print_exc()
                again = _transient(err) and attempts < MAX_ATTEMPTS
                await asyncio.to_thread(_patch_item, b, bk, kind, nxt["key"], state="queued" if again else "failed",
                                        error=("retrying: " + err) if again else err, finished=None if again else _now())
            gc.collect()                              # one resume build allocates a lot; free it before the next
    finally:
        ren.cancel()
        q = await asyncio.to_thread(get, b, bk, kind)
        if (q.get("lease") or {}).get("owner") == INSTANCE:
            left = any(it["state"] in ("queued",) for it in q.get("items") or []) and not q.get("stop")
            q["lease"] = {}
            if not left:
                for it in q.get("items") or []:
                    if it["state"] == "running":          # stopped mid-way: that one item finished on its own
                        it["state"] = "done"
                q.update(running=False, finished_at=_now())
            await asyncio.to_thread(_save, b, bk, kind, q)
            if not left and kind in ON_DONE:
                try:
                    await asyncio.to_thread(ON_DONE[kind], b, bk, summary(q), q.get("items") or [])
                except Exception:  # noqa: BLE001
                    traceback.print_exc()


def ensure_worker(b, bk: str, kind: str) -> bool:
    """Start (or take over) the worker for this queue on this instance if the queue has work and nobody holds it.
    Cheap to call on every status poll."""
    if kind not in HANDLERS:
        return False
    t = WORKERS.get((bk, kind))
    if t and not t.done():
        return True
    q = get(b, bk, kind)
    if not q.get("running") or q.get("stop") or _lease_alive(q) and (q.get("lease") or {}).get("owner") != INSTANCE:
        return False
    WORKERS[(bk, kind)] = asyncio.get_running_loop().create_task(_work(b, bk, kind))
    return True
