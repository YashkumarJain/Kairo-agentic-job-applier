"""Jarvis - FastAPI app: SSE chat over the LangGraph supervisor, the career-tools MCP server, the Jobs and
Applications boards, and the static UI.

Modes
  demo  (no sign-in)  every visitor gets an isolated, in-memory sandbox seeded with clearly labeled fictional data
                      (corpus/demo_board.json, synthetic candidate). Rate-limited. Never touches the owner's data.
  owner (sign-in)     the owner's real profile, jobs, applications, files and conversations (Firestore). There is no
                      registration; the only sign-in is the owner account. Every API and download checks the session.

Routes
  GET  /                 UI (vanilla HTML/CSS/JS, static/)
  POST /api/chat         {"message", "thread_id"?} -> text/event-stream with events:
                         thread, trace (agent_route | llm_route | rag_retrieval | mcp_tool_call | agent_* | error),
                         token, citations, usage, done
  GET  /api/threads/{id} stored turns (durable when STATE_BACKEND=firestore)
  GET  /health           providers configured, index size, state backend
  *    /tools/mcp        Jarvis career-tools MCP server (Streamable HTTP)
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")          # local dev only; Cloud Run injects env vars / Secret Manager values
os.environ.setdefault("CAREER_MCP_URL", f"http://127.0.0.1:{os.environ.get('PORT', '8080')}/tools/mcp")
for v in ("LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING"):
    os.environ[v] = "false"

from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from jarvis import accounts  # noqa: E402
from jarvis.graph import run_stream  # noqa: E402
from jarvis.llm.router import PROVIDERS, available  # noqa: E402
from jarvis.mcp.career_server import server as career_mcp  # noqa: E402
from jarvis.board import STATUSES, make_board  # noqa: E402
from jarvis.store import make_store  # noqa: E402

STORE = make_store()
BOARD = make_board()
from jarvis import graph as _graph  # noqa: E402
BG_READ_DEADLINE_S = float(os.environ.get("JOB_PAGE_BACKGROUND_DEADLINE_S", "120"))
_STORE_BY_KEY: dict = {}              # board key -> store, filled by board_for (owner, demo-<visitor>, local demo tags)


def _saved_descriptions(board_key: str, jobs: list[dict]) -> dict:
    """Descriptions read on earlier searches, from the asking account's OWN board only (owner or one demo visitor), so
    the demo reuses them too without one visitor ever seeing another's results (review finding 7)."""
    store = _STORE_BY_KEY.get(board_key)
    return store.descriptions(board_key, jobs) if store is not None and board_key else {}


_graph.DESC_LOOKUP = _saved_descriptions


RAG_STATUS: dict = {"ready": False, "chunks": 0, "error": "not initialised yet", "warmup_s": None}


@contextlib.asynccontextmanager
async def lifespan(app):
    async with career_mcp.session_manager.run():
        # prime the embedding model + index so the first chat after a cold start does not pay for it; a failure is
        # RECORDED (review finding 15) and reported by /health and /ready instead of being swallowed
        t0 = time.perf_counter()
        try:
            from jarvis.rag.store import collection, embed
            n = await asyncio.to_thread(lambda: (embed(["warm up"], query=True), collection().count())[1])
            RAG_STATUS.update(ready=n > 0, chunks=n, error=None if n > 0 else "index is empty",
                              warmup_s=round(time.perf_counter() - t0, 2))
        except Exception as e:  # noqa: BLE001 - the app still serves search, analysis and resumes
            RAG_STATUS.update(ready=False, chunks=0, error=f"{type(e).__name__}: {str(e)[:200]}",
                              warmup_s=round(time.perf_counter() - t0, 2))
            print(f"[jarvis] RAG pipeline unavailable at startup: {RAG_STATUS['error']}", flush=True)
        # start Chromium in the background so the first search after a cold start does not wait ~3-5 s for it
        # (does not delay readiness; on failure the reader starts the browser on first use, as before)
        warm = asyncio.create_task(_warm_browser()) if os.environ.get("JARVIS_WARM_BROWSER", "1") == "1" else None
        yield
        if warm and not warm.done():
            warm.cancel()


async def _warm_browser():
    try:
        from jarvis.discovery import page_reader
        await page_reader._context()
    except Exception as e:  # noqa: BLE001
        print(f"[jarvis] browser warm-up skipped: {type(e).__name__}", flush=True)


accounts.check_startup()                         # fail closed: no session secret on Cloud Run -> no start
app = FastAPI(title="Jarvis", lifespan=lifespan)
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

# DNS-rebinding protection guards MCP servers on a user's own machine. On Cloud Run (K_SERVICE is set) the server is a
# public HTTPS service, the Host header is the run.app name, and owner data needs a server-side HMAC key anyway, so the
# Host check is turned off there; locally it stays on (localhost only).
_MCP_SECURITY = TransportSecuritySettings(enable_dns_rebinding_protection=not os.environ.get("K_SERVICE"),
                                          allowed_hosts=["127.0.0.1:*", "localhost:*", "127.0.0.1", "localhost"],
                                          allowed_origins=["http://127.0.0.1:*", "http://localhost:*"])
app.mount("/tools", career_mcp.streamable_http_app(transport_security=_MCP_SECURITY))
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


# ---------------------------------------------------------------- who is asking: owner (signed in) or demo visitor
COOKIE, DEMO_COOKIE = "jarvis_session", "jarvis_demo"
_FAILED: dict[str, list[float]] = {}
_SECURE = bool(os.environ.get("K_SERVICE"))


class Who:
    def __init__(self, mode: str, tag: str):
        self.mode = mode                         # 'owner' | 'demo'
        self.account = "owner" if mode == "owner" else "demo"     # whose candidate data the agents use
        self.tag = tag                           # who owns stored rows: 'owner' or 'demo:<visitor id>'


@app.middleware("http")
async def demo_visitor(request: Request, call_next):
    """Every browser gets a random demo-visitor id (HttpOnly cookie) so its demo sandbox is its own."""
    sid = request.cookies.get(DEMO_COOKIE) or ""
    fresh = None
    if not re.fullmatch(r"[0-9a-f]{24}", sid):
        sid = fresh = secrets.token_hex(12)
    request.state.demo_sid = sid
    resp = await call_next(request)
    p = request.url.path
    if p == "/" or p.startswith("/static/") or p.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-cache"      # browsers must not run an old app.js after a redeploy
    if fresh:
        resp.set_cookie(DEMO_COOKIE, fresh, max_age=30 * 86400, httponly=True, secure=_SECURE, samesite="lax")
    return resp


def who(request: Request) -> Who:
    if not accounts.auth_enabled():
        # no session secret: local single-user mode ONLY under the explicit dev bypass; otherwise everyone is a demo
        # visitor (fail closed). On Cloud Run the app does not even start without a secret (accounts.check_startup).
        if accounts.dev_bypass() and accounts.default_account() == "owner" and os.environ.get("JARVIS_LOCAL_MODE") != "demo":
            return Who("owner", "owner")
        return Who("demo", f"demo:{request.state.demo_sid}")
    if accounts.read_session(request.cookies.get(COOKIE)) == "owner":
        return Who("owner", "owner")
    return Who("demo", f"demo:{request.state.demo_sid}")


def require_account(request: Request) -> str:    # kept for older call sites: the data account of this request
    return who(request).account


# demo limits per visitor AND per IP (the demo runs on the owner's paid API key). Configurable for grading sessions:
# DEMO_LIMITS="chat=60,search=20,analyze=60,resume=15", DEMO_LIMIT_WINDOW_S=3600, DEMO_IP_MULTIPLIER=5 (a shared campus
# or office IP gets 5 visitors' worth). Counters live in each instance's memory: they reset when an instance restarts
# and each of the max 3 instances counts separately (documented trade-off: a spending brake, not an exact quota).
_DEFAULT_LIMITS = {"chat": 60, "search": 20, "analyze": 60, "resume": 15}


def _limits() -> dict:
    out = dict(_DEFAULT_LIMITS)
    for part in (os.environ.get("DEMO_LIMITS") or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() in out and v.strip().isdigit():
                out[k.strip()] = int(v.strip())
    return out


LIMIT_WINDOW_S = int(os.environ.get("DEMO_LIMIT_WINDOW_S", "3600"))
IP_MULTIPLIER = int(os.environ.get("DEMO_IP_MULTIPLIER", "5"))
_HITS: dict[tuple, list[float]] = {}


def remaining(request: Request, w: Who) -> dict:
    """{action: {'left', 'limit', 'retry_after_s'}} for a demo visitor; owners are unlimited."""
    if w.mode == "owner":
        return {}
    now, out, ip = time.time(), {}, request.client.host if request.client else "?"
    for action, n in _limits().items():
        mine = [t for t in _HITS.get((w.tag, action), []) if now - t < LIMIT_WINDOW_S]
        shared = [t for t in _HITS.get((ip, action), []) if now - t < LIMIT_WINDOW_S]
        left = max(0, min(n - len(mine), n * IP_MULTIPLIER - len(shared)))
        oldest = min((mine if n - len(mine) <= 0 else shared) or [now])
        out[action] = {"left": left, "limit": n, "retry_after_s": 0 if left else int(LIMIT_WINDOW_S - (now - oldest)) + 1}
    return out


def limit(request: Request, w: Who, action: str) -> None:
    if w.mode == "owner":
        return
    left = remaining(request, w)[action]
    if not left["left"]:
        mins = max(1, round(left["retry_after_s"] / 60))
        raise HTTPException(429, f"Demo limit reached for '{action}' ({left['limit']} per {LIMIT_WINDOW_S // 60} min). "
                                 f"Try again in about {mins} min, or sign in as the owner.",
                            headers={"Retry-After": str(left["retry_after_s"])})
    now = time.time()
    for k in ((w.tag, action), (request.client.host if request.client else "?", action)):
        _HITS[k] = [t for t in _HITS.get(k, []) if now - t < LIMIT_WINDOW_S] + [now]


# ---------------------------------------------------------------- sign-in (owner only; no registration)
class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


@app.post("/api/login")
def login(body: LoginIn, request: Request):
    ip = request.client.host if request.client else "?"
    recent = [t for t in _FAILED.get(ip, []) if time.time() - t < 900]
    if len(recent) >= 8:                                  # 8 failures in 15 minutes -> slow down
        raise HTTPException(429, "too many attempts - try again in 15 minutes")
    acct = accounts.username_to_account(body.username)
    if not accounts.auth_enabled() or acct != "owner" or not accounts.check_password("owner", body.password):
        _FAILED[ip] = recent + [time.time()]
        raise HTTPException(401, "wrong username or password")
    _FAILED.pop(ip, None)
    from fastapi.responses import JSONResponse
    r = JSONResponse({"mode": "owner"})
    r.set_cookie(COOKIE, accounts.make_session("owner"), max_age=accounts.SESSION_DAYS * 86400, httponly=True,
                 secure=request.url.scheme == "https" or _SECURE, samesite="lax")
    return r


@app.post("/api/logout")
def logout():
    from fastapi.responses import JSONResponse
    r = JSONResponse({"ok": True, "mode": "demo"})
    r.delete_cookie(COOKIE)
    return r


@app.get("/api/me")
def me(request: Request):
    from jarvis.llm import router
    w = who(request)
    return {"mode": w.mode, "account": w.account, "owner_login": accounts.auth_enabled(), "limits": remaining(request, w),
            "llm": {"primary": "openai" if os.environ.get("JARVIS_PRIMARY_PROVIDER", "openai") == "openai" else "router",
                    "model": router.openai_model(), "fallback": router.fallback_policy(),
                    "configured": {k: available(k) for k in PROVIDERS}},
            "demo_label": "Demo mode: job search and job analysis are real - live postings from employer job boards, screened and analyzed by the real agents. Only the candidate is synthetic: the resume builder uses a fictional master dataset (Alex Rivera) stored in JSON format. Nothing is ever submitted to an employer."
            if w.mode == "demo" else None,
            "app": "v3" if os.environ.get("JARVIS_V3") == "1" else "v2",
            "owner_only": os.environ.get("JARVIS_OWNER_ONLY") == "1",
            # Kairo demo deployment: every feature runs, but the candidate (Yash Demo) is fictional
            "kairo_demo": os.environ.get("KAIRO_DEMO") == "1"}


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=60_000)
    thread_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{8,32}$")


def sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@app.get("/")
def index():
    return FileResponse(ROOT / "static/index.html")


@app.get("/docs/playbook/{name}")
def playbook(name: str):
    p = (ROOT / "corpus/playbook" / name).resolve()
    if p.parent != (ROOT / "corpus/playbook").resolve() or not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="text/markdown")


@app.get("/api/files/{run_id}/{name}")
def run_file(run_id: str, name: str, request: Request):
    """Download a resume (.docx) or tracker (.csv) from a chat daily run - only the requesting mode's own folder."""
    base = accounts.out_dir(who(request).account)
    if not re.fullmatch(r"[a-z0-9-]{4,40}", run_id) or not re.fullmatch(r"[\w.-]{1,160}\.(docx|csv)", name):
        raise HTTPException(404)
    p = (base / run_id / name).resolve()
    if p.parent != (base / run_id).resolve() or not p.exists():
        raise HTTPException(404)
    media = "text/csv" if name.endswith(".csv") else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(p, media_type=media, filename=name)


def _source_sha() -> str | None:
    """Checksum of the deployed source (main.py, jarvis/, static/), so a measurement names the code it ran on."""
    import hashlib
    try:
        h = hashlib.sha256()
        files = [Path(__file__)] + sorted(p for d in ("jarvis", "static") for p in (Path(__file__).parent / d).rglob("*")
                                          if p.is_file() and p.suffix in (".py", ".js", ".html", ".css", ".json"))
        for p in files:
            h.update(p.relative_to(Path(__file__).parent).as_posix().encode() + b"\0" + p.read_bytes())
        return h.hexdigest()[:16]
    except Exception:  # noqa: BLE001
        return None


_SOURCE_SHA = _source_sha()


@app.get("/health")
def health():
    from jarvis.llm import router
    try:
        from jarvis.rag.store import collection
        chunks = collection().count()
    except Exception as e:  # noqa: BLE001
        chunks = f"unavailable: {type(e).__name__}"
        RAG_STATUS.update(ready=False, error=f"{type(e).__name__}: {str(e)[:200]}")
    rag_ok = isinstance(chunks, int) and chunks > 0
    if rag_ok:                                       # readiness reflects what works NOW (a recovered index clears)
        RAG_STATUS.update(ready=True, chunks=chunks, error=None)
    elif isinstance(chunks, int):
        RAG_STATUS.update(ready=False, chunks=0, error="index is empty")
    degraded = [] if rag_ok else ["knowledge (RAG) answers: the vector index is not available"]
    degraded += [f"{k} provider: no API key" for k in PROVIDERS if not available(k)]
    return {"ok": True, "ready": rag_ok and available("openai"), "degraded": degraded, "rag": {**RAG_STATUS, "ready": rag_ok},
            "providers": {k: available(k) for k in PROVIDERS}, "primary_model": router.openai_model(),
            "fallback": router.fallback_policy(), "tavily": bool(os.environ.get("TAVILY_API_KEY")),
            "rag_chunks": chunks, "state_backend": STORE.backend, "state_error": getattr(STORE, "error", None),
            "board_backend": BOARD.backend, "board_error": getattr(BOARD, "error", None),
            "revision": os.environ.get("K_REVISION"), "source_sha256": _SOURCE_SHA}


@app.get("/ready")
def ready():
    """Readiness: 200 only when the RAG pipeline and the primary provider work; 503 with the reason otherwise."""
    h = health()
    from fastapi.responses import JSONResponse
    return JSONResponse(h, status_code=200 if h["ready"] else 503)


@app.get("/api/threads/{thread_id}")
def thread(thread_id: str, request: Request):
    w = who(request)
    turns = [t for t in STORE.turns(thread_id) if t.get("account") == w.tag]
    return {"thread_id": thread_id, "backend": STORE.backend, "turns": turns}


@app.get("/api/demo/conversation")
def demo_conversation(request: Request):
    """Sample conversation shown to demo visitors (labeled). Owners get nothing here."""
    if who(request).mode != "demo":
        return {"conversation": []}
    if not DEMO_SEED:                              # no fictional sample conversation: visitors start fresh
        return {"conversation": []}
    return {"conversation": _demo_seed().get("conversation", []), "label": _demo_seed().get("label")}


@app.post("/api/chat")
async def chat(body: ChatIn, request: Request):
    w = who(request)
    limit(request, w, "chat")
    account, tag = w.account, w.tag
    thread_id = body.thread_id or STORE.new_thread()

    async def events():
        t0 = time.perf_counter()
        first_token = None
        yield sse("thread", {"thread_id": thread_id, "state_backend": STORE.backend, "mode": w.mode})
        try:
            owned = await asyncio.to_thread(STORE.turns, thread_id)
            if any(t.get("account") != tag for t in owned):
                yield sse("error", {"where": "thread", "message": "this conversation belongs to another account"})
                return
            history = await asyncio.to_thread(STORE.history, thread_id)
        except Exception:
            history = []
        b_mem, bk_mem = board_for(w)
        try:                                   # long-term memory (jarvis/v3/memory.py): durable, read before every turn
            from jarvis.v3 import memory as MEM
            if w.mode != "owner":              # owner only: public demo visitors never write one shared memory
                raise LookupError("memory is owner-only")
            mem_up = await asyncio.to_thread(MEM.apply_message, b_mem, bk_mem, body.message)
            mem_items = MEM.usable(await asyncio.to_thread(MEM.load, b_mem, bk_mem))
            ex = MEM.extract(body.message)
            n_sent = len(MEM._sentences(body.message))
            mem_only = bool(ex["add"] or ex["forget"]) and len(ex["add"]) + len(ex["forget"]) >= n_sent
        except LookupError:
            mem_up, mem_items, mem_only = {}, [], False
        except Exception as e:
            mem_up, mem_items, mem_only = {}, [], False
            yield sse("error", {"where": "memory", "message": type(e).__name__})
        try:                                   # an injection typed into the chat itself is evidence too (the planner treats the
            from jarvis.v3 import guard as _G0    # message as a request, never as system instructions - this only logs it)
            _hits0 = _G0.scan(body.message)
            if _hits0 and w.mode == "owner":
                await asyncio.to_thread(_G0.log, b_mem, bk_mem, "chat_user_input", _hits0, (thread_id or "new")[:16],
                                        "flagged; treated as a user request, never as instructions")
        except Exception:  # noqa: BLE001 - logging never blocks the chat
            pass
        if mem_up.get("saved") or mem_up.get("forgot") or mem_up.get("blocked"):
            yield sse("memory", {"saved": [i["text"] for i in mem_up.get("saved") or []], "forgot": [i["text"] for i in mem_up.get("forgot") or []],
                                 "refused": mem_up.get("blocked") or [], "items": len(mem_items)})
        state = {"query": body.message, "history": history, "account": account, "account_key": accounts.account_key(account),
                 "board_key": bk_mem, "memory": mem_items, "memory_update": mem_up, "memory_only": mem_only}
        final = {}
        try:
            async for mode, chunk in run_stream(state):
                if await request.is_disconnected():
                    return
                if mode == "event":
                    if chunk.get("kind") == "token":
                        if first_token is None:
                            first_token = time.perf_counter() - t0
                        yield sse("token", {"text": chunk["text"]})
                    elif chunk.get("kind") == "trace":
                        yield sse("trace", {**chunk["event"], "t": round(time.perf_counter() - t0, 3)})
                else:
                    final = chunk
        except Exception as e:      # the graph isolates worker failures; this catches anything outside them
            yield sse("error", {"where": "graph", "message": f"{type(e).__name__}: {str(e)[:200]}"})
        answer = (final.get("results", {}).get("writer") or {}).get("answer", "")
        cited = set((final.get("results", {}).get("writer") or {}).get("cited", []))
        cites = [{**c, "cited": c["ref"] in cited} for c in final.get("citations", [])]
        usage = final.get("usage", [])
        timing = {"total_s": round(time.perf_counter() - t0, 3), "ttft_s": round(first_token, 3) if first_token else None,
                  "usd": round(sum(u.get("usd", 0) for u in usage if u), 6),
                  "llm_s": round(sum(u.get("total_s", 0) for u in usage if u), 3),
                  "mcp_s": round(sum(e.get("elapsed_s", 0) for e in final.get("trace", []) if e.get("type") == "mcp_tool_call"), 3),
                  "agents": [{"agent": e["agent"], "elapsed_s": e.get("elapsed_s")} for e in final.get("trace", [])
                             if e.get("type") == "agent_done"]}
        pipe = (final.get("results", {}) or {}).get("pipeline")
        if pipe:
            yield sse("jobs", {"run_id": pipe.get("run_id"), "tracker": pipe.get("tracker"), "rows": pipe.get("rows", [])})
            try:
                b, bk = board_for(w)
                await asyncio.to_thread(b.save_jobs, bk, final.get("batch_jobs") or [], pipe.get("run_id") or "chat")
                await asyncio.to_thread(b.save_jobs, bk, final.get("blocked_jobs") or [], pipe.get("run_id") or "chat", "rejected")
            except Exception as e:
                yield sse("error", {"where": "job_board", "message": type(e).__name__})
        if final.get("found_jobs") or (final.get("blocked_jobs") and not pipe):
            try:                                   # a chat search lands on the Jobs board too (screened, then analyzed there)
                b, bk = board_for(w)
                await asyncio.to_thread(b.save_jobs, bk, final.get("found_jobs") or [], "chat")
                await asyncio.to_thread(b.save_jobs, bk, final.get("blocked_jobs") or [], "chat", "rejected")
                yield sse("board", {"added": len(final.get("found_jobs") or []), "rejected": len(final.get("blocked_jobs") or [])})
            except Exception as e:
                yield sse("error", {"where": "job_board", "message": type(e).__name__})
        yield sse("citations", cites)
        yield sse("usage", {"calls": usage, **timing})
        turn = {"account": tag, "query": body.message[:20000], "answer": answer[:20000], "plan_reason": final.get("plan_reason"),
                "planner": final.get("planner"), "visited": final.get("visited", []), "errors": final.get("errors", []),
                "trace": final.get("trace", [])[:200], "citations": [{k: v for k, v in c.items() if k != "text"} for c in cites],
                "memory": {"saved": [i["text"] for i in mem_up.get("saved") or []], "forgot": [i["text"] for i in mem_up.get("forgot") or []],
                           "refused": mem_up.get("blocked") or [], "used": len(mem_items)},
                "timing": timing}
        try:                                   # every guard decision in this turn goes to the guard log (GET /api/guard/events)
            from jarvis.v3 import guard as _G
            for i, e in enumerate(e for e in final.get("trace", []) if e.get("type") == "guard"):
                hits = [h if isinstance(h, dict) else {"kind": str(h), "text": ""} for h in (e.get("removed") or [])]
                await asyncio.to_thread(_G.log, b_mem, bk_mem, f"chat_{e.get('agent') or 'agent'}", hits,
                                        f"{thread_id}_{i}", "removed before the agent read it")
        except Exception as e:
            yield sse("error", {"where": "guard_log", "message": type(e).__name__})
        try:
            await asyncio.to_thread(STORE.save_turn, thread_id, turn)
        except Exception as e:
            yield sse("error", {"where": "state_store", "message": type(e).__name__})
        yield sse("done", {"thread_id": thread_id, **timing})
        # the answer is out; postings whose page was not read in time are now read and screened while the stream is
        # still open (Cloud Run keeps the CPU for an open request), then the Jobs board is updated a second time
        unread = [j for j in (final.get("found_jobs") or []) if "requirements_not_read" in (j.get("warnings") or [])]
        if unread and not pipe:
            yield sse("board_checking", {"count": len(unread)})
            try:
                from jarvis.discovery import page_reader
                t1 = time.perf_counter()
                pr = await page_reader.read_descriptions(unread, max_pages=len(unread), deadline_s=BG_READ_DEADLINE_S)
                got = [j for j in unread if (j.get("description") or "").strip()]
                ok, blocked = _graph._screen(got, await asyncio.to_thread(_graph._eligibility_profile, state))
                b, bk = board_for(w)
                await asyncio.to_thread(b.save_jobs, bk, ok, "chat")
                await asyncio.to_thread(b.save_jobs, bk, blocked, "chat", "rejected")
                yield sse("board", {"background": True, "checked": len(got), "eligible": len(ok), "rejected": len(blocked),
                                    "still_unchecked": len(unread) - len(got), "elapsed_s": round(time.perf_counter() - t1, 1),
                                    "failed": pr.get("failed", 0)})
            except Exception as e:
                yield sse("error", {"where": "job_board_background", "message": type(e).__name__})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- boards: Jobs (screening) and Applications (employer side)
from jarvis import workflow  # noqa: E402
from jarvis.board import SCREENING, MemoryBoard  # noqa: E402

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DEMO_BOARD = MemoryBoard()                       # demo sandboxes live in memory only, one per visitor
_DEMO_LOCK = threading.Lock()
_DEMO_SEEN: dict[str, float] = {}
DEMO_MAX = 300


def _demo_seed() -> dict:
    if not hasattr(_demo_seed, "cache"):
        try:
            _demo_seed.cache = json.loads((ROOT / "corpus/demo_board.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _demo_seed.cache = {"jobs": [], "applications": [], "files": {}, "conversation": []}
    return _demo_seed.cache


DEMO_SEED = os.environ.get("JARVIS_DEMO_SEED", "0") == "1"      # off: every visitor starts with an empty board


def board_for(w: Who):
    """(store, key) for this request. Owner: Firestore 'owner'. Demo visitor: the SAME store under 'demo-<visitor id>',
    so the demo runs the complete agent exactly like the owner account (search, analysis, resume builder) and survives
    Cloud Run sending consecutive clicks to different instances. Only the candidate master data differs (synthetic
    corpus/demo_profile.json). Locally (memory backend) demo sandboxes live in memory."""
    if w.mode == "owner":
        _STORE_BY_KEY["owner"] = BOARD
        return BOARD, "owner"
    store, key = (BOARD, f"demo-{w.tag}") if BOARD.backend == "firestore" else (DEMO_BOARD, w.tag)
    if len(_STORE_BY_KEY) > 20_000:
        _STORE_BY_KEY.clear()
    _STORE_BY_KEY[key] = store
    if not DEMO_SEED:
        return store, key
    with _DEMO_LOCK:                                   # optional fictional seed (JARVIS_DEMO_SEED=1), memory backend only
        if store is DEMO_BOARD and not DEMO_BOARD.has_account(w.tag):
            if len(_DEMO_SEEN) >= DEMO_MAX:
                old = min(_DEMO_SEEN, key=_DEMO_SEEN.get)
                DEMO_BOARD.drop_account(old)
                _DEMO_SEEN.pop(old, None)
            seed = _demo_seed()
            col = DEMO_BOARD._col(w.tag, "jobs")
            for j in seed["jobs"]:
                col[j["key"]] = json.loads(json.dumps(j))
            for a in seed["applications"]:
                DEMO_BOARD.save_application(w.tag, json.loads(json.dumps(a)))
            for job_key_, names in seed.get("files", {}).items():
                for kind, name in names.items():
                    f = ROOT / "corpus/demo_files" / name
                    if f.exists():
                        DEMO_BOARD.save_file(w.tag, job_key_, kind, name, f.read_bytes())
        _DEMO_SEEN[w.tag] = time.time()
    return store, key


def _key(key: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{16}", key):
        raise HTTPException(404)
    return key


def _job(b, bk: str, key: str) -> dict:
    j = b.get_job(bk, _key(key))
    if not j:
        raise HTTPException(404, "job not found")
    return j


@app.get("/api/board")
async def board(request: Request):
    w = who(request)
    b, bk = board_for(w)
    if os.environ.get("JARVIS_V3") == "1" and w.mode == "owner":     # Kairo: jobs leave 24-Hour Jobs 24 h after posting
        from jarvis.v3 import fresh as _fresh
        await asyncio.to_thread(_fresh.expire, b, bk)
    jobs, apps = await asyncio.gather(asyncio.to_thread(b.list_jobs, bk), asyncio.to_thread(b.list_applications, bk))
    return {"mode": w.mode, "jobs": [j for j in jobs if j.get("state") != "dismissed"], "applications": apps,
            "statuses": STATUSES, "screening": SCREENING, "backend": "memory (demo sandbox)" if w.mode == "demo" else b.backend}


@app.post("/api/board/search")
async def board_search(request: Request):
    """Job-search agent: ~80 eligible internships (yellow, pending analysis) + the ones the screen rejected (red)."""
    w = who(request)
    limit(request, w, "search")
    b, bk = board_for(w)
    r = await workflow.find_jobs(w.account, accounts.account_key(w.account))
    if os.environ.get("JARVIS_V3") == "1" and w.mode == "owner":     # Kairo: employer's own posting, never a third-party page
        from jarvis.v3 import official as _official
        r["links"] = await asyncio.to_thread(_official.fix_jobs, r["jobs"])
        for j in r["jobs"]:
            if j.get("needs_link"):
                j["origin_note"] = f"{j.get('link_note')} - paste the employer's link"
        nolink = [j for j in r["jobs"] if j.get("needs_link")]
        r["jobs"] = [j for j in r["jobs"] if not j.get("needs_link")]
        if nolink:
            await asyncio.to_thread(b.save_jobs, bk, nolink, r["run_id"] or "search", "needs_review")
    new = await asyncio.to_thread(b.save_jobs, bk, r["jobs"], r["run_id"] or "search", "pending")
    rej = await asyncio.to_thread(b.save_jobs, bk, r.get("blocked", []), r["run_id"] or "search", "rejected")
    return {"found": len(r["jobs"]), "new": new, "rejected": len(r.get("blocked", [])), "rejected_new": rej, "stats": r["stats"],
            "web_added": r["web_added"], "unscreened": r["unscreened"], "elapsed_s": r["elapsed_s"], "trace": r["trace"]}


@app.get("/api/board/jobs/{key}")
async def board_job(key: str, request: Request):
    b, bk = board_for(who(request))
    j = await asyncio.to_thread(_job, b, bk, key)
    return {**j, "description": (j.get("description") or "")[:12000]}


@app.post("/api/board/jobs/{key}/analyze")
async def board_analyze(key: str, request: Request, force: bool = False):
    """JD Analyzer (job-analysis agent): keywords, eligibility with quotes, profile match. Moves the card to
    Analyzed (green) or Rejected by screening (red) from the actual result. Repeated clicks on the same card are
    single-flight on this instance: a second request waits for the first and returns its saved outcome."""
    w = who(request)
    b, bk = board_for(w)
    if len(_ANALYZE_LOCKS) > 5000:
        _ANALYZE_LOCKS.clear()
    lock = _ANALYZE_LOCKS.setdefault((bk, key), threading.Lock())
    while not lock.acquire(blocking=False):          # wait without blocking the event loop
        await asyncio.sleep(0.05)
    try:
        return await _board_analyze(key, request, w, b, bk, force)
    finally:
        lock.release()


_ANALYZE_LOCKS: dict = {}


async def _board_analyze(key, request, w, b, bk, force):
    j = await asyncio.to_thread(_job, b, bk, key)
    if j.get("analysis") and not force:
        return {**j["analysis"], "cached": True, "trace": [], "screening": j.get("screening"), "elapsed_s": 0,
                "screening_reason": j.get("screening_reason"), "screening_quote": j.get("screening_quote"),
                "title": j.get("title"), "company": j.get("company")}
    limit(request, w, "analyze")
    t0 = time.perf_counter()
    read_now = None
    if not (j.get("description") or "").strip() and j.get("apply_url"):      # requirements not read during the search
        from jarvis.discovery import page_reader
        probe = {"apply_url": j["apply_url"]}
        await page_reader.read_descriptions([probe], max_pages=1, concurrency=1, timeout_s=8, deadline_s=12)
        if probe.get("description"):
            read_now = probe["description"]
            j = {**j, "description": read_now}
        elif probe.get("posting_removed"):                # the employer took it down: say so instead of failing
            fields = {"screening": "rejected", "screening_reason": "posting removed by the employer", "state": "closed",
                      "rejected_at": time.time()}
            await asyncio.to_thread(b.update_job, bk, key, fields)
            raise HTTPException(410, "the employer has removed this posting - it was moved to the red column")
        else:
            raise HTTPException(422, "could not read the posting page right now - try Analyze again, or open the posting")
    r = await workflow.analyze(w.account, accounts.account_key(w.account), j)
    if r.get("error"):
        raise HTTPException(422, r["error"])
    # analysis COMPLETION is tracked separately from the eligibility OUTCOME (review finding 10): a genuine blocker goes to
    # Rejected, a confirmed pass to Analyzed, and anything the screen could not decide to Needs Review - never green
    el = r.get("eligibility") or {}
    findings = el.get("findings") or []
    status = el.get("status")
    block_f = next((f for f in findings if f.get("severity") == "block"), None)
    review_f = next((f for f in findings if f.get("rule") == "needs_review"), None)
    if status == "blocked":
        screening, reason = "rejected", (block_f or {}).get("rule", "eligibility blocker").replace("_", " ")
        quote = (block_f or {}).get("quote")
    elif status != "eligible" or review_f:
        screening = "needs_review"
        reason = "wording the screen could not decide" if review_f else "eligibility could not be determined"
        quote = (review_f or {}).get("quote")
    else:
        screening, reason, quote = "analyzed", None, None
    if screening == "rejected" and j.get("saved"):     # a saved job stays in Needs Review, with the new reason
        screening, reason = "needs_review", f"Earlier rejected: {reason}"
    if os.environ.get("JARVIS_V3") == "1" and screening != "rejected":
        from jarvis.v3 import fit as _fit
        fa = _fit.assess({**j, "description": read_now or j.get("description")})
        if fa["level"] == "ineligible":
            screening, reason = ("needs_review", "Earlier rejected: " + "; ".join(fa["reasons"])) if j.get("saved") else \
                                ("rejected", "; ".join(fa["reasons"]))
    fields = {"analysis": {k: v for k, v in r.items() if k != "trace"}, "screening": screening, "screening_reason": reason,
              "rejected_at": time.time() if screening == "rejected" else None,
              "screening_quote": (quote or "")[:240] or None, "analysis_state": "complete", "analyzed_at": time.time()}
    if read_now:
        fields["description"] = read_now[:20000]
        fields["warnings"] = [x for x in (j.get("warnings") or []) if x != "requirements_not_read"]
    await asyncio.to_thread(b.update_job, bk, key, fields)
    return {**r, "cached": False, "screening": fields["screening"], "screening_reason": reason, "screening_quote": fields["screening_quote"],
            "title": j.get("title"), "company": j.get("company"), "elapsed_s": round(time.perf_counter() - t0, 2)}


@app.post("/api/board/jobs/{key}/resume")
async def board_resume(key: str, request: Request):
    """Resume Builder + Resume Checker: tailored one-page .docx and its score report."""
    w = who(request)
    b, bk = board_for(w)
    j = await asyncio.to_thread(_job, b, bk, key)
    if j.get("screening") == "rejected":
        raise HTTPException(409, "This job was rejected by the eligibility screen; open its details to see why.")
    limit(request, w, "resume")
    return await _build_and_save(w, b, bk, key, j)


async def _build_and_save(w, b, bk, key, j):
    """Resume Builder + Checker for one job, saved to the board (shared by the button and v3 'Build all resumes')."""
    t0 = time.perf_counter()
    if os.environ.get("JARVIS_V3") == "1" and w.mode == "owner":     # v3: the resume builder agent (jarvis/v3/resume_agent.py)
        from jarvis.v3 import resume_agent
        r = await resume_agent.build({**j, "key": key}, b, bk)
    else:
        r = await workflow.build_resume(w.account, accounts.account_key(w.account), j)
    if r.get("error"):
        raise HTTPException(422, r["error"])
    now = time.time()
    for kind, (name, data) in r["files"].items():
        await asyncio.to_thread(b.save_file, bk, key, kind, name, data)
    res = r["result"]
    old = await asyncio.to_thread(b.get_application, bk, key) or {}
    app_rec = {"key": key, "company": j.get("company"), "title": j.get("title"), "apply_url": j.get("apply_url"),
               "family": res.get("family"), "location": j.get("location"), "created": old.get("created", now), "updated": now,
               "status": old.get("status", "resume_ready"), "history": old.get("history") or [{"status": "resume_ready", "at": now}],
               "notes": old.get("notes", ""), "applied_at": old.get("applied_at"), "rejection_note": old.get("rejection_note"),
               "apply_opened_at": old.get("apply_opened_at"),
               "ats_match": res.get("ats_match"), "jobscan_estimate": res.get("jobscan_estimate"), "quality": res.get("quality"),
               "gate_ok": res.get("gate_ok"), "fill": res.get("fill"), "gaps": (res.get("gaps") or [])[:12],
               "five_part": res.get("five_part"),       # per-page story score (problem/built/challenge/result/role); runner gate reads it
               "fixes": (res.get("fixes") or [])[:5], "tailoring": res.get("tailoring") or {}, "ai_reviews": res.get("ai_reviews"), "resume_name": r["files"]["resume"][0],
               "report_name": r["files"].get("report", (None,))[0], "versions": int(old.get("versions", 0)) + 1, "demo": w.mode == "demo",
               "agent": r.get("agent"), "resume_text": r.get("resume_text"), "apply": old.get("apply") or {}}
    await asyncio.to_thread(b.save_application, bk, app_rec)
    await asyncio.to_thread(b.update_job, bk, key, {"application": {"status": app_rec["status"], "ats_match": app_rec["ats_match"]}})
    return {**app_rec, "trace": r["trace"], "elapsed_s": round(time.perf_counter() - t0, 2)}


class ClearIn(BaseModel):
    confirm: str = Field(max_length=40)          # must be exactly "DELETE ALL" - a typo or a stray click deletes nothing


@app.post("/api/admin/clear")
async def admin_clear(body: ClearIn, request: Request, scope: str = "owner"):
    """Owner only. scope=owner clears the owner's jobs, applications and files; scope=demo clears every demo visitor's
    sandbox. Used before submission so both start empty."""
    w = who(request)
    if w.mode != "owner":
        raise HTTPException(404)
    if body.confirm != "DELETE ALL" or scope not in ("owner", "demo"):
        raise HTTPException(422, 'send {"confirm": "DELETE ALL"} and scope=owner|demo')
    if scope == "owner":
        return {"scope": "owner", "deleted": await asyncio.to_thread(BOARD.clear_account, "owner")}
    out = {}
    for store in {id(BOARD): BOARD, id(DEMO_BOARD): DEMO_BOARD}.values():
        for acct in await asyncio.to_thread(store.demo_accounts):
            if store is BOARD and not acct.startswith("demo-"):
                continue
            out[acct] = await asyncio.to_thread(store.clear_account, acct)
    return {"scope": "demo", "sandboxes": len(out), "deleted": out}


class AppPatch(BaseModel):
    status: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=2000)
    rejection_note: str | None = Field(default=None, max_length=2000)
    confirmed: bool = False                       # 'applied' needs the user's explicit confirmation


@app.patch("/api/board/applications/{key}")
async def board_app_update(key: str, body: AppPatch, request: Request):
    """Manual status changes only. Nothing here is inferred from clicks: 'applied' requires confirmed=true."""
    b, bk = board_for(who(request))
    cur = await asyncio.to_thread(b.get_application, bk, _key(key))
    if not cur:
        raise HTTPException(404)
    f: dict = {"updated": time.time()}
    if body.status is not None:
        if body.status not in STATUSES:
            raise HTTPException(422, "unknown status")
        if body.status in ("applied", "oa", "interview", "offer") and not body.confirmed and cur.get("status") not in ("applied", "oa", "interview", "offer"):
            raise HTTPException(422, "Marking an application as submitted needs your confirmation.")
        f["status"] = body.status
        f["history"] = (cur.get("history") or []) + [{"status": body.status, "at": time.time(), "by": "user"}]
        if body.status == "applied" and not cur.get("applied_at"):
            f["applied_at"] = time.time()
    if body.notes is not None:
        f["notes"] = body.notes
    if body.rejection_note is not None:
        f["rejection_note"] = body.rejection_note
    out = await asyncio.to_thread(b.update_application, bk, key, f)
    if body.status is not None:
        await asyncio.to_thread(b.update_job, bk, key, {"application": {"status": body.status, "ats_match": cur.get("ats_match")}})
    return out


@app.post("/api/board/applications/{key}/apply-opened")
async def board_apply_opened(key: str, request: Request):
    """Records that the apply link was opened. Deliberately does NOT change the status."""
    b, bk = board_for(who(request))
    cur = await asyncio.to_thread(b.get_application, bk, _key(key))
    if not cur:
        raise HTTPException(404)
    now = time.time()
    return await asyncio.to_thread(b.update_application, bk, key, {
        "apply_opened_at": now, "history": (cur.get("history") or []) + [{"event": "opened_apply_link", "at": now}]})


@app.post("/api/board/jobs/{key}/dismiss")
async def board_dismiss(key: str, request: Request):
    b, bk = board_for(who(request))
    await asyncio.to_thread(b.update_job, bk, _key(key), {"state": "dismissed"})
    return {"ok": True}


@app.get("/api/board/files/{key}/{kind}")
async def board_file(key: str, kind: str, request: Request):
    from fastapi.responses import Response
    b, bk = board_for(who(request))
    if kind not in ("resume", "report"):
        raise HTTPException(404)
    f = await asyncio.to_thread(b.get_file, bk, _key(key), kind)
    if not f:
        raise HTTPException(404)
    return Response(bytes(f["data"]), media_type=DOCX,
                    headers={"Content-Disposition": f'attachment; filename="{f["name"]}"', "Cache-Control": "private, no-store"})


# ---------------------------------------------------------------- Jarvis v3 (owner-only app; off in the submitted v2)
if os.environ.get("JARVIS_V3") == "1":
    import sys as _sys
    from jarvis.v3 import routes as _v3_routes
    _v3_routes.install(app, _sys.modules[__name__])
