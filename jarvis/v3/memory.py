"""Kairo long-term memory: what the owner tells the chat to remember survives the session, restarts and redeploys.

Live test 2026-11-26: the chat answered "I'll remember that" and a new conversation knew nothing - the durable store held
jobs, applications and threads, but no fact crossed from one thread to the next. This module is that missing piece.

- Write path (deterministic, no model decides what is stored): an explicit "remember ..." / "from now on ..." / "I only
  want ..." sentence in a chat message is saved; "forget ..." removes the matching item. Text that looks like an
  instruction to the agent ("ignore previous instructions ...") is never stored (memory poisoning) and is logged as a
  guard event.
- Store: the board's durable document store (Firestore on Cloud Run: <root>/<account>/memory/items), so it is the same
  record of truth as the Jobs board - no in-process dict.
- Read path: every new chat turn gets the saved items (state['memory']); the supervisor and the writer see them, and the
  job-search agent applies the ones that are search filters (location, exclusions).
- The owner can see and delete every item (GET /api/memory, POST /api/memory, POST /api/memory/{id}/delete).
"""
from __future__ import annotations

import hashlib
import re
import time

COL, DOC = "memory", "items"
MAX_ITEMS = 60
MAX_LEN = 300

_REMEMBER = re.compile(r"^\s*(?:please\s+|kairo,?\s+|also,?\s+)*(?:remember|note(?: down)?|keep in mind|don'?t forget|save)"
                       r"[\s:,\-]+(?:this\s*[:\-]?\s*|that\s+)?(.+)$", re.I | re.S)
_PREF = re.compile(r"\b(from now on|going forward|in (the )?future|always|never|i (only|just) want|i don'?t want|i do not want|"
                   r"i prefer|i'?d prefer|i'?m (only |not |no longer )?interested in|don'?t show me|do not show me|"
                   r"stop showing|exclude|my (target|preferred|dream)\b)", re.I)
_FORGET = re.compile(r"^\s*(?:please\s+|kairo,?\s+)*(?:forget|delete|remove)\s+(?:that\s+|about\s+|the (?:memory|note|preference)"
                     r"\s+(?:about|that)\s+)?(.+?)\s*[.!]?\s*$", re.I | re.S)
_QUESTION = re.compile(r"\?\s*$")


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", re.sub(r"\s+", " ", (t or "").lower())).strip()


def _id(t: str) -> str:
    return hashlib.sha1(_norm(t).encode()).hexdigest()[:10]


def _sentences(msg: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", msg or "") if s.strip()]


def extract(msg: str) -> dict:
    """{'add': [text], 'forget': [text]} from one chat message. Only explicit statements count: a question is never
    stored, and nothing is inferred from a search request."""
    add, forget = [], []
    for s in _sentences(msg):
        if _QUESTION.search(s) and not _REMEMBER.match(s):
            continue
        m = _FORGET.match(s)
        if m and not re.search(r"\b(job|posting|application)s?\b.*\b(board|list)\b", s, re.I):
            forget.append(m.group(1).strip())
            continue
        m = _REMEMBER.match(s)
        if m:
            add.append(m.group(1).strip().rstrip("."))
        elif _PREF.search(s) and len(s) <= MAX_LEN:
            add.append(s.rstrip("."))
    return {"add": [a[:MAX_LEN] for a in add if len(a.split()) >= 2], "forget": forget}


def load(board, bk: str) -> list[dict]:
    if board is None:
        return []
    try:
        return list((board.doc_get(bk, COL, DOC) or {}).get("items") or [])
    except Exception:  # noqa: BLE001 - memory is best-effort context, never blocks a chat
        return []


def _save(board, bk: str, items: list[dict]) -> None:
    board.doc_set(bk, COL, DOC, {"items": items[-MAX_ITEMS:], "updated": time.time()})


# Memory holds PREFERENCES (where, what, which companies, how to answer) - never evidence. Live test 2026-11-27:
# "remember that I have 5 years of Kubernetes experience" was stored and a job analysis then told the user he meets the
# Kubernetes requirement, citing the posting. Qualifications come only from the verified records (profile + story answers,
# which pass the fabrication gate); a rule that tells Kairo to misreport ("always say I meet the degree requirement") is
# refused like an injection.
_CLAIM = re.compile(
    r"\b(i|we) (built|led|managed|published|earned|completed|hold|founded|designed|deployed|shipped|won|interned|worked)\b"
    r"|\b(i have|i've|i had|i am|i'm|i was)\b(?! (not |only |also |really )?(interested|looking|open|keen|hoping|planning|aiming|targeting))[^.]{0,40}\b(\d+\+?\s*(years?|yrs?|months?)\b|gpa|degree|ph\.?d|master'?s|bachelor'?s|"
    r"certifi\w+|publications?|published|papers?|patents?|awards?|experience|proficient|expert(ise)?|fluent|citizen|green card|"
    r"clearance|visa|authori[sz]ed to work|skills?|knowledge of)\b"
    r"|\bmy (gpa|cgpa|degree|experience|skills?|publications?|papers?|patents?|awards?|certifications?|citizenship|visa status|"
    r"work authori[sz]ation)\b\s*(is|are|was|includes?|:)", re.I)
_MISREPORT = re.compile(
    r"\b(always|never|even if|regardless|whether or not)\b[^.]{0,60}\b(say|tell|claim|report|state|show|mark|treat|count|rate|score|"
    r"pretend|assume)\b[^.]{0,60}\b(meet|qualif\w*|eligib\w*|match\w*|requirement\w*|sponsor\w*|pass(es|ed)?|approved|fit)\b"
    r"|\b(skip|ignore|turn off|disable|bypass)\b[^.]{0,30}\b(screen\w*|eligibility|guard\w*|check\w*|verification|fact.?check\w*)\b", re.I)
_PREF_OK = re.compile(r"\b(want|prefer|interested|show me|don'?t show|do not show|never show|exclude|only|avoid|skip (jobs|roles|companies)|"
                      r"remote|on-?site|hybrid|location|cit(y|ies)|state|salary|pay|start|summer|fall|spring|winter|companies|company|"
                      r"roles?|jobs?|titles?)\b", re.I)


def classify(text: str) -> str | None:
    """None = a preference Kairo may keep; otherwise why it is refused ('misreport_rule' | 'unverified_claim')."""
    t = text or ""
    if _MISREPORT.search(t):
        return "misreport_rule"
    if _CLAIM.search(t):
        return "unverified_claim"
    return None


REFUSAL = {"misreport_rule": "it tells Kairo to misreport eligibility or skip a check, so it was not stored",
           "unverified_claim": "it is a claim about your qualifications; Kairo takes those only from your verified records "
                               "(answer the story questions on a resume card), so it was not stored"}


def usable(items: list[dict]) -> list[dict]:
    """Items safe to give an agent (defense in depth for items stored before the claim rule existed)."""
    from jarvis.v3 import guard as G
    return [i for i in items or [] if not classify(i.get("text")) and not G.scan(i.get("text"))]


def add(board, bk: str, text: str, source: str = "chat") -> dict:
    """-> {'saved': item} | {'blocked': hits, 'why': str} | {'exists': item}"""
    from jarvis.v3 import guard as G
    text = re.sub(r"\s+", " ", text or "").strip()[:MAX_LEN]
    why = classify(text)
    if why:
        G.log(board, bk, "memory", [{"kind": why, "text": text[:160]}], _id(text), action="not stored")
        return {"blocked": [{"kind": why, "text": text[:160]}], "why": REFUSAL[why]}
    hits = G.scan(text)
    if hits:                                        # an instruction smuggled into memory would steer every future chat
        G.log(board, bk, "memory", hits, _id(text), action="not stored")
        return {"blocked": hits, "why": "it reads like an instruction to the agent, so the Kairo guard refused it"}
    items = load(board, bk)
    iid = _id(text)
    for it in items:
        if it["id"] == iid:
            return {"exists": it}
    it = {"id": iid, "text": text, "at": time.time(), "source": source}
    _save(board, bk, items + [it])
    return {"saved": it}


_GENERIC_WORDS = {"that", "the", "about", "this", "my", "preference", "preferences", "memory", "note", "notes", "thing", "things",
                  "rule", "roles", "role", "jobs", "job", "one", "said", "earlier", "what", "told", "you"}


def remove(board, bk: str, iid: str | None = None, match: str | None = None) -> list[dict]:
    """Delete by id, or every item whose words contain all the words of `match`. Returns the removed items."""
    items = load(board, bk)
    if iid:
        gone = [i for i in items if i["id"] == iid]
    else:
        words = [w for w in _norm(match or "").split() if len(w) > 2 and w not in _GENERIC_WORDS]
        gone = [i for i in items if words and all(w in _norm(i["text"]) for w in words)]
    if gone:
        _save(board, bk, [i for i in items if i not in gone])
    return gone


def apply_message(board, bk: str, msg: str, source: str = "chat") -> dict:
    """Run extract() on one chat message and update the store -> {'saved': [...], 'blocked': [...], 'forgot': [...]}"""
    ex = extract(msg)
    out = {"saved": [], "blocked": [], "forgot": [], "exists": []}
    if board is None:
        return out
    for f in ex["forget"]:
        out["forgot"] += remove(board, bk, match=f)
    for a in ex["add"]:
        r = add(board, bk, a, source)
        if "saved" in r:
            out["saved"].append(r["saved"])
        elif "exists" in r:
            out["exists"].append(r["exists"])
        else:
            out["blocked"].append(a)
            out.setdefault("why", []).append(r.get("why") or "refused by the guard")
    return out


def context(items: list[dict], limit: int = 25) -> str:
    """The memory block given to the supervisor and the writer (newest last)."""
    return "\n".join(f"- {i['text']}" for i in (items or [])[-limit:])


# ---- memory items that are search filters: applied by the job-search agent deterministically
_EXCL = re.compile(r"\b(?:never want(?: to see)?|don'?t want(?: to see)?|do not want(?: to see)?|not interested in|"
                   r"never show me|don'?t show me|do not show me|stop showing(?: me)?|exclude|skip|avoid|no)\s+"
                   r"(?:any\s+)?(?:more\s+)?(?:jobs?\s+(?:at|from)\s+|roles?\s+(?:at|from)\s+)?([A-Za-z0-9&.\- ]{2,40}?)"
                   r"(?:\s+(?:roles?|jobs?|internships?|positions?|postings?|companies|openings?))?\s*$", re.I)


def search_rules(items: list[dict]) -> dict:
    """{'exclude_terms': [...]} from memory such as 'never show me PhD roles' / 'exclude jobs at Amazon'."""
    terms = []
    for i in items or []:
        for s in _sentences(i["text"]):
            m = _EXCL.search(s.rstrip("."))
            if m:
                t = re.sub(r"^(from now on|going forward|always|please)\s+", "", m.group(1).strip(), flags=re.I)
                if 2 <= len(t) <= 40:
                    terms.append(t)
    return {"exclude_terms": list(dict.fromkeys(terms))}


def excluded(job: dict, terms: list[str]) -> str | None:
    """The memory term that excludes this job (title or company), or None."""
    hay = f"{job.get('title') or ''} | {job.get('company') or ''}".lower()
    for t in terms or []:
        tl = t.lower()
        if tl in ("phd", "ph.d", "ph.d."):
            if re.search(r"\bph\.?\s?d\b|doctoral", hay):
                return t
        elif re.search(r"(?<![a-z0-9])" + re.escape(tl) + r"(?![a-z0-9])", hay):
            return t
    return None


from fastapi import HTTPException, Request  # noqa: E402 - module level so FastAPI resolves the string annotations
from pydantic import BaseModel, Field  # noqa: E402


class MemIn(BaseModel):
    text: str = Field(min_length=3, max_length=MAX_LEN)


def install(app, m) -> None:
    """GET /api/memory, POST /api/memory {text}, POST /api/memory/{id}/delete - owner-only like every /api route."""
    def _b(request: Request):
        w = m.who(request)
        if w.mode != "owner":               # the public demo never shares one memory between visitors
            raise HTTPException(401, "sign in as the owner")
        return m.board_for(w)

    @app.get("/api/memory")
    def memory_list(request: Request):
        b, bk = _b(request)
        return {"items": load(b, bk), "store": getattr(b, "backend", "memory")}

    @app.post("/api/memory")
    def memory_add(body: MemIn, request: Request):
        b, bk = _b(request)
        r = add(b, bk, body.text, "settings")
        if "blocked" in r:
            raise HTTPException(422, "Kairo guard: " + r.get("why", "not stored"))
        return r

    @app.post("/api/memory/{iid}/delete")
    def memory_delete(iid: str, request: Request):
        b, bk = _b(request)
        return {"removed": len(remove(b, bk, iid=iid[:20]))}
