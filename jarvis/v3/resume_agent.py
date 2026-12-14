"""Jarvis v3 resume builder agent.

Replaces "rank projects by role family, keep the top 7" with an agent that works from THIS posting:
  1. JD report     - an LLM reads the posting (plus the JD analyzer's findings) and lists must-haves, nice-to-haves,
                     hard skills, domain terms and hard filters (covers terms the fixed skill list does not know).
  2. Retrieval     - every verified bullet in the master data (all experience + all projects) is scored against the
                     requirements: LLM match band (direct / transferable / adjacent) 45 %, meaning similarity with the
                     local embedding model 35 %, keyword hits 20 %.
  3. Requirement map - requirement -> the bullets that prove it, or a gap.
  4. Plan          - experience and projects ordered by that score; the summary features the most relevant verified
                     bullets; the header uses the posting's title only for in-scope roles.
  5. Write         - the existing verified pipeline: compose (one page, your template), OpenAI + Gemini rewording with
                     cross fact-check, zero-fabrication gate, checker scores, NVIDIA + Groq independent reviews.
  6. Self-check    - if a requirement with DIRECT evidence did not make the page, those bullets are boosted and the page
                     is recomposed once.
  7. Report        - requirement coverage, old builder vs agent, projects chosen, wording changes, overlap with your
                     other resumes, and gap questions (asked once; true answers are saved to your master data)."""
from __future__ import annotations

import asyncio
import copy
import json
import math
import re
import time
import uuid
from functools import lru_cache
from pathlib import Path

from jarvis import accounts
from jarvis.resume import role_framing as rf
from jarvis.resume.compose import page_entries

BAND = {"direct": 1.0, "transferable": 0.75, "adjacent": 0.5}

REPORT_PROMPT = """You analyze a job posting for a resume writer. Return JSON only:
{"function": "<what the role does, 1 line>", "domain": "<industry/domain>",
 "must_have": ["<requirement phrased as a capability, max 10>"], "nice_to_have": ["<max 6>"],
 "hard_skills": ["<tools, languages, platforms, methods named in the posting, exact spelling, max 25>"],
 "domain_terms": ["<domain vocabulary a recruiter scans for, max 10>"], "hard_filters": ["<degree, location, authorization, duration>"]}
Use the posting's own words. Do not invent requirements."""

MATCH_PROMPT = """You match a candidate's VERIFIED resume bullets to job requirements. For each requirement pick up to 3
bullet ids that prove it and a band: "direct" (same skill/tool/outcome), "transferable" (same capability, other context),
"adjacent" (related tools or problem space), or "gap" (nothing honest fits). Be strict - never stretch a bullet.
Return JSON only: {"map": [{"req": "<requirement>", "band": "direct|transferable|adjacent|gap", "bullets": ["<id>"], "why": "<short>"}]}"""


# ------------------------------------------------------------------ master data (+ facts you confirmed in the app)
def merge_facts(profile: dict, facts: dict | None) -> dict:
    """Gap answers you confirmed become verified bullets on the record you named (verification: user_stated)."""
    p = copy.deepcopy(profile)
    recs = {r["id"]: r for g in ("experience", "projects") for r in p.get(g, [])}
    for i, f in enumerate((facts or {}).get("items") or []):
        r = recs.get(f.get("record_id"))
        if r is None or not (f.get("text") or "").strip():
            continue
        part = (f.get("skill") or "").split(":", 1)[0]
        r.setdefault("bullets", []).append({"id": f"{r['id']}.user{i + 1}", "text": f["text"].strip().rstrip(".") + ".",
                                            "status": "completed", "verification": "user_stated", "resume_ok": True,
                                            **({"story_part": part} if part in ("problem", "built", "challenge", "result", "role") else {})})
    return p


def library(profile: dict) -> list[dict]:
    out = []
    for g in ("experience", "projects"):
        for r in profile.get(g, []):
            if r.get("visibility", "resume_ok") != "resume_ok":
                continue
            bl = [{"id": b["id"], "text": b["text"]} for b in r.get("bullets", []) if rf.bullet_usable(b)]
            if bl:
                out.append({"id": r["id"], "group": g, "name": r.get("name") or f"{r.get('title')} - {r.get('organization')}",
                            "tech": r.get("tech") or [], "bullets": bl})
    return out


# ------------------------------------------------------------------ step 1: JD report
def _json(text: str) -> dict:
    try:
        return json.loads(re.search(r"\{.*\}", text or "", re.S).group(0))
    except Exception:  # noqa: BLE001
        return {}


async def jd_report(job: dict, complete=None) -> dict:
    from jarvis.analysis.keywords import extract_job_keywords
    from jarvis.llm import router
    complete = complete or router.complete
    jd = (job.get("description") or "")[:14000]
    rep = {}
    try:
        r = await complete("grounded", [{"role": "system", "content": REPORT_PROMPT},
                                        {"role": "user", "content": f"TITLE: {job.get('title')}\nCOMPANY: {job.get('company')}\n\n{jd}"}],
                           max_tokens=1400, temperature=0, json_mode=True)
        rep = _json(r.get("text"))
    except Exception:  # noqa: BLE001
        rep = {}
    kws = extract_job_keywords(jd, job.get("title") or "")
    lex = [k["skill"] for k in kws if k["kind"] == "hard" and not k.get("boilerplate_only")]
    an = job.get("analysis") or {}
    an_sk = [k.get("skill") for k in (an.get("have") or []) + (an.get("missing") or []) if isinstance(k, dict)]
    rep.setdefault("must_have", [])
    rep.setdefault("nice_to_have", [])
    rep["hard_skills"] = list(dict.fromkeys([*(rep.get("hard_skills") or []), *an_sk, *lex]))[:40]
    rep["domain_terms"] = list(dict.fromkeys(rep.get("domain_terms") or []))[:12]
    if not rep["must_have"]:                         # LLM unavailable: requirements = the posting's hard skills
        rep["must_have"] = rep["hard_skills"][:10]
        rep["llm"] = False
    else:
        rep["llm"] = True
    return rep


# ------------------------------------------------------------------ step 2: retrieval
@lru_cache(maxsize=1)
def _embedder():
    try:
        from jarvis.rag.store import embedder as e  # noqa: PLC0415
        return e()
    except Exception:  # noqa: BLE001
        try:
            import os
            from fastembed import TextEmbedding
            return TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=os.environ.get("EMBED_CACHE_DIR") or None)
        except Exception:  # noqa: BLE001
            return None


def _embed(texts: list[str]):
    e = _embedder()
    if e is None or not texts:
        return None
    return [list(v) for v in e.embed(texts)]


def _cos(a, b) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def semantic_scores(reqs: list[str], bullets: list[dict], role: str = "") -> dict:
    vr, vb = _embed(reqs), _embed([b["text"] for b in bullets])
    if not vr or not vb:
        return {}
    vf = (_embed([role]) or [None])[0] if role else None
    raw = {b["id"]: (0.5 * max(_cos(v, r) for r in vr) + 0.5 * _cos(v, vf)) if vf else max(_cos(v, r) for r in vr)
           for b, v in zip(bullets, vb)}
    lo, hi = min(raw.values()), max(raw.values())
    return {k: (v - lo) / (hi - lo) if hi > lo else 0.0 for k, v in raw.items()}


def keyword_scores(terms: list[str], bullets: list[dict]) -> dict:
    pats = [re.compile(rf"(?<![a-z0-9]){re.escape(t.lower())}(?![a-z0-9])") for t in terms if t and len(t) > 1]
    raw = {b["id"]: sum(1 for p in pats if p.search(b["text"].lower())) for b in bullets}
    hi = max(raw.values() or [0])
    return {k: v / hi if hi else 0.0 for k, v in raw.items()}


async def match_map(reqs: list[str], lib: list[dict], complete=None) -> list[dict]:
    from jarvis.llm import router
    complete = complete or router.complete
    ids = {b["id"] for r in lib for b in r["bullets"]}
    compact = "\n".join(f"[{b['id']}] ({r['name'][:40]}) {b['text'][:220]}" for r in lib for b in r["bullets"])
    try:
        r = await complete("grounded", [{"role": "system", "content": MATCH_PROMPT},
                                        {"role": "user", "content": f"REQUIREMENTS:\n{json.dumps(reqs)}\n\nBULLETS:\n{compact[:30000]}"}],
                           max_tokens=2500, temperature=0, json_mode=True)
        got = _json(r.get("text")).get("map") or []
    except Exception:  # noqa: BLE001
        got = []
    out = []
    for m in got:
        band = (m.get("band") or "gap").lower()
        bl = [b for b in (m.get("bullets") or []) if b in ids][:3]
        out.append({"req": str(m.get("req") or "")[:200], "band": band if bl and band in BAND else "gap", "bullets": bl,
                    "why": str(m.get("why") or "")[:200]})
    return out


def rank(lib: list[dict], rep: dict, mp: list[dict], sem: dict, kw: dict, prior: dict | None = None) -> tuple[dict, dict]:
    llm = {}
    for m in mp:
        for b in m["bullets"]:
            llm[b] = max(llm.get(b, 0.0), BAND.get(m["band"], 0.0))
    has_llm = bool(llm)
    bscore = {}
    for r in lib:
        for b in r["bullets"]:
            s = 0.45 * llm.get(b["id"], 0.0) + 0.35 * sem.get(b["id"], 0.0) + 0.20 * kw.get(b["id"], 0.0)
            if not has_llm:                           # LLM unavailable: meaning + keywords only
                s = 0.6 * sem.get(b["id"], 0.0) + 0.4 * kw.get(b["id"], 0.0)
            bscore[b["id"]] = round(s, 4)
    terms = [t.lower() for t in rep.get("hard_skills", []) + rep.get("domain_terms", [])]
    rscore, raw_kw = {}, {}
    for r in lib:
        txt = (" ".join(r["tech"]) + " " + r["name"] + " " + " ".join(b["text"] for b in r["bullets"])).lower()
        raw_kw[r["id"]] = sum(1 for t in terms if t and re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", txt))
    hi = max(raw_kw.values() or [0]) or 1
    for r in lib:
        top = sorted((bscore[b["id"]] for b in r["bullets"]), reverse=True)[:3]
        rel = sum(top) / max(len(top), 1)
        # record = relevance of its best bullets (50 %) + how many of the posting's terms it covers (30 %)
        #          + the role-family prior learned from your past resumes (20 %, so a strong relevant project is not lost)
        rscore[r["id"]] = round(0.5 * rel + 0.3 * raw_kw[r["id"]] / hi + 0.2 * (prior or {}).get(r["id"], 0.0), 4)
    return bscore, rscore


def family_prior(job_title: str, profile: dict, evidence: dict, variants: dict) -> dict:
    fam = rf.family_of(job_title) or "swe"
    p = rf.plan(fam, profile, evidence, variants=variants, max_projects=60)
    out = {}
    for order in (p["experience_order"], p["project_order"]):
        for i, rid in enumerate(order):
            out[rid] = 1.0 - i / max(len(order), 1)
    return out


# ------------------------------------------------------------------ step 4: plan for compose()
def plan(lib: list[dict], bscore: dict, rscore: dict, rep: dict, mp: list[dict], profile: dict, boost: set | None = None,
         sel: dict | None = None, adjust: dict | None = None) -> dict:
    sel = sel or {}
    pick = {rid: 1.0 - i * 0.12 for i, rid in enumerate(sel.get("projects") or [])}
    pick.update({rid: 0.6 - i * 0.1 for i, rid in enumerate(sel.get("experience_first") or [])})
    final = {k: v + 0.6 * pick.get(k, 0.0) for k, v in rscore.items()}      # the recruiter-style pick outweighs raw scores
    exp = sorted((r for r in lib if r["group"] == "experience"), key=lambda r: -final[r["id"]])
    proj = sorted((r for r in lib if r["group"] == "projects"), key=lambda r: -final[r["id"]])
    cited = {}
    for m in mp:                       # bullets the requirement map cites as evidence must win page space
        for i, bid in enumerate(m["bullets"]):
            w = {"direct": 22.0, "transferable": 12.0, "adjacent": 5.0}.get(m["band"], 0.0) - 4.0 * i
            cited[bid] = max(cited.get(bid, 0.0), w)
    bonus = {k: round(14.0 * v + cited.get(k, 0.0) + (25.0 if k in (boost or set()) else 0.0), 2) for k, v in bscore.items()}
    # near-duplicates: a bullet that repeats a stronger bullet of the same record (same facts, other words) is pushed out
    for r in lib:
        kept = []
        for b_ in sorted(r["bullets"], key=lambda x: -bonus.get(x["id"], 0)):
            w = _words(b_["text"])
            if any(len(w & k) / max(min(len(w), len(k)), 1) > 0.55 for k in kept):
                bonus[b_["id"]] = bonus.get(b_["id"], 0) - 40.0
            else:
                kept.append(w)
    current = {r["id"] for r in profile.get("experience", []) if not r.get("end") and r.get("employment_type") != "volunteer"}
    for r in lib:
        for b_ in r["bullets"]:
            t = b_["text"]
            if re.search(r"\d", t):
                bonus[b_["id"]] = bonus.get(b_["id"], 0) + 6.0            # numbers beat adjectives
            if re.search(r"\bassignment\b|\bhomework\b|\bcourse project\b", t, re.I):
                bonus[b_["id"]] = bonus.get(b_["id"], 0) - 35.0           # reads as coursework
            if r["id"] in current:
                bonus[b_["id"]] = bonus.get(b_["id"], 0) + 10.0           # what you do now is always considered
    for k, v in (adjust or {}).items():                                    # the critic's swaps
        bonus[k] = bonus.get(k, 0) + v
    # filler with no evidence for this posting (bootcamps, attendance) never takes a line
    for r in lib:
        for b_ in r["bullets"]:
            if re.search(r"\bbootcamp\b|\battended\b|\bcompleted a .{0,30}(course|workshop)", b_["text"], re.I):
                bonus[b_["id"]] = bonus.get(b_["id"], 0) - 30.0
    rec_bonus = {k: round(10.0 * v, 2) for k, v in final.items()}
    clauses = [(t, w) if w else t for t, w in sel.get("summary") or []] or summary_clauses(lib, bscore, rep, profile)
    # page budget: when the posting is mostly technical, one long role must not crowd out the projects that prove it
    tech = sum(1 for m in mp if m["band"] != "gap" and any(b.startswith("proj.") for b in m["bullets"]))
    caps = {"lead_cap": 4, "exp_cap": 3, "proj_cap": 5, "proj_base": 100, "proj_min": 4, "strong_projects": 2} if tech >= max(2, len([m for m in mp if m["band"] != "gap"]) // 3) else {}
    return {"caps": caps, "n_proj": 4, "experience_order": [r["id"] for r in exp], "project_order": [r["id"] for r in proj], "bullet_bonus": bonus,
            "record_bonus": rec_bonus, "keywords": [t for t in rep.get("hard_skills", []) + rep.get("domain_terms", []) if t][:40],
            "summary_clauses": clauses}


def summary_clauses(lib: list[dict], bscore: dict, rep: dict, profile: dict, title: str = "") -> list:
    """Candidates: your hand-curated achievement clauses (every family) + the 8 highest-scoring bullets. They compete on
    meaning similarity to what this role does and its first must-haves; the best two from different sources win."""
    from jarvis.resume.compose import SUMMARY_FACTS, _where
    rec_of = {b["id"]: r for r in lib for b in r["bullets"]}
    text_of = {b["id"]: b["text"] for r in lib for b in r["bullets"]}
    cands = []
    for fam_clauses in SUMMARY_FACTS.values():
        for cl in fam_clauses:
            if cl not in [c[0] for c in cands]:
                cands.append((cl, None, "curated:" + cl[:20]))
    for bid in sorted(bscore, key=lambda k: -bscore[k])[:8]:
        if len(text_of[bid].split()) <= 30:
            r = rec_of[bid]
            cands.append((text_of[bid], _where(r["group"], {"id": r["id"]}, profile), r["id"]))
    target = f"{title} {rep.get('function') or ''}. " + "; ".join((rep.get("must_have") or [])[:4])
    vt, vc = _embed([target]), _embed([c[0] for c in cands])
    if vt and vc:
        scored = sorted(zip(cands, vc), key=lambda x: -_cos(x[1], vt[0]))
        order = [c for c, _ in scored]
    else:
        order = cands[len([c for c in cands if c[1] is None]):]          # no embeddings: the top bullets as ranked
    out, used = [], set()
    for text, where, src in order:
        key = src.split(":")[0] if src.startswith("curated") else src
        if src in used or (key == "curated" and sum(1 for o in out if o[2] == "curated") >= 1):
            continue
        out.append((text, where, "curated" if src.startswith("curated") else src))
        used.add(src)
        if len(out) == 2:
            break
    return [(t, w) if w else t for t, w, _ in out]


SELECT_PROMPT = """You are a senior technical recruiter choosing what goes on a ONE-page resume for this job.
You may only SELECT from the candidate's verified items below - never write new text.
Pick: "projects": the 4-5 project ids that best prove fit for THIS role, best first;
"experience_first": the experience ids to emphasize, best first;
"summary": exactly 2 summary clause ids that would most convince this hiring manager (prefer real work over class projects
when the role is customer-facing; prefer technical depth when the role is engineering).
Return JSON only: {"projects": [...], "experience_first": [...], "summary": [...], "why": "<2 sentences>"}"""


async def llm_select(job: dict, rep: dict, lib: list[dict], cands: list[tuple], bscore: dict, complete=None) -> dict:
    from jarvis.llm import router
    complete = complete or router.complete
    recs = []
    for r in lib:
        best = sorted(r["bullets"], key=lambda b: -bscore.get(b["id"], 0))[:2]
        recs.append(f"[{r['id']}] ({r['group']}) {r['name'][:60]} | tech: {', '.join(r['tech'][:8])} | " + " / ".join(b["text"][:150] for b in best))
    cl = "\n".join(f"[s{i}] {c[0][:260]}" for i, c in enumerate(cands))
    msg = (f"JOB: {job.get('title')} at {job.get('company')}\nWHAT THE ROLE DOES: {rep.get('function')}\nMUST-HAVES: {json.dumps(rep.get('must_have')[:8])}\n\n"
           f"VERIFIED RECORDS:\n" + "\n".join(recs) + f"\n\nSUMMARY CLAUSE CANDIDATES:\n{cl}")
    try:
        r = await complete("grounded", [{"role": "system", "content": SELECT_PROMPT}, {"role": "user", "content": msg[:28000]}],
                           max_tokens=700, temperature=0, json_mode=True)
        got = _json(r.get("text"))
    except Exception:  # noqa: BLE001
        got = {}
    ids = {x["id"] for x in lib}
    summ = []
    for sid in got.get("summary") or []:
        m = re.fullmatch(r"s(\d+)", str(sid))
        if m and int(m.group(1)) < len(cands):
            summ.append(cands[int(m.group(1))])
    return {"projects": [x for x in got.get("projects") or [] if x in ids][:6],
            "experience_first": [x for x in got.get("experience_first") or [] if x in ids],
            "summary": summ[:2], "why": str(got.get("why") or "")[:400]}


def clause_candidates(lib: list[dict], bscore: dict, profile: dict) -> list[tuple]:
    from jarvis.resume.compose import SUMMARY_FACTS, _where
    rec_of = {b["id"]: r for r in lib for b in r["bullets"]}
    text_of = {b["id"]: b["text"] for r in lib for b in r["bullets"]}
    out, seen = [], set()
    for fam_clauses in SUMMARY_FACTS.values():
        for cl in fam_clauses:
            if cl not in seen:
                out.append((cl, None)); seen.add(cl)
    for bid in sorted(bscore, key=lambda k: -bscore[k])[:10]:
        if len(text_of[bid].split()) <= 30 and text_of[bid] not in seen:
            r = rec_of[bid]
            out.append((text_of[bid], _where(r["group"], {"id": r["id"]}, profile))); seen.add(text_of[bid])
    return out


def on_page_ids(c: dict, rendered: dict | None = None) -> set:
    """Source ids of the bullets that made the rendered page (the renderer drops the lowest-priority ones to fit)."""
    dropped = set()
    for d in (rendered or {}).get("dropped_bullets") or []:
        dropped.add((d.get("text") if isinstance(d, dict) else str(d)).strip().lower())
    out = set()
    for g in ("experience", "projects"):
        for e in c["doc"].get(g, []):
            for b in e.get("bullets", []):
                if (b.get("text") or "").strip().lower() not in dropped:
                    out |= set(b.get("source_ids") or [])
    return out


def coverage(mp: list[dict], ids: set) -> list[dict]:
    rows = []
    for m in mp:
        hit = [b for b in m["bullets"] if b in ids]
        rows.append({**m, "on_page": bool(hit), "shown": hit})
    return rows


def _words(t: str) -> set:
    return set(re.findall(r"[a-z0-9+#]{3,}", (t or "").lower()))


def overlap(a: str, b: str) -> int:
    la = {re.sub(r"\W+", " ", x.lower()).strip() for x in (a or "").splitlines() if len(x.strip()) > 25}
    lb = {re.sub(r"\W+", " ", x.lower()).strip() for x in (b or "").splitlines() if len(x.strip()) > 25}
    return round(100 * len(la & lb) / max(len(la), 1)) if la else 0


# ------------------------------------------------------------------ the agent run
async def build(job: dict, board=None, bk: str = "owner", complete=None, tailor=True, review=True, out_root: Path | None = None) -> dict:
    from jarvis.resume.agent import review_step, tailor_step
    from jarvis.resume.compose import compose, compose_docx
    from jarvis.resume.docx_render import docx_text
    from jarvis.v3 import fit
    t0 = time.perf_counter()
    trace = [{"type": "route", "agent": "resume", "note": "Resume builder agent: JD report -> retrieval over all records -> requirement map -> plan -> verified writing -> self-check"}]
    d = accounts.data("owner")
    facts = board.doc_get(bk, "facts", "bank") if board else None
    profile = merge_facts(d["profile"], facts)
    evidence, variants, style = d.get("evidence") or {}, d.get("variants") or {}, d.get("style")
    title, company = job.get("title") or "", job.get("company") or ""
    jd = (job.get("description") or "")[:58000]

    rep = await jd_report(job, complete)
    trace.append({"type": "agent_done", "agent": "jd_report", "note": f"{len(rep['must_have'])} must-haves, {len(rep['hard_skills'])} skills"})
    lib = library(profile)
    bullets = [b for r in lib for b in r["bullets"]]
    reqs = (rep["must_have"] + rep["nice_to_have"])[:14]
    mp_task = asyncio.create_task(match_map(reqs, lib, complete))
    role = f"{title}. {rep.get('function') or ''} {rep.get('domain') or ''}"
    sem = await asyncio.to_thread(semantic_scores, reqs + rep.get("domain_terms", [])[:4], bullets, role)
    kw = keyword_scores(rep["hard_skills"] + rep["domain_terms"], bullets)
    mp = await mp_task
    from jarvis.resume.builder import merged_evidence
    prior = family_prior(title, profile, merged_evidence(profile, evidence), variants)
    bscore, rscore = rank(lib, rep, mp, sem, kw, prior)
    trace.append({"type": "agent_done", "agent": "retrieval", "note": f"scored {len(bullets)} bullets in {len(lib)} records; "
                  f"{sum(1 for m in mp if m['band'] != 'gap')} of {len(mp)} requirements have evidence"})

    in_scope = fit.assess(job)["level"] == "ok"
    sel = await llm_select(job, rep, lib, clause_candidates(lib, bscore, profile), bscore, complete)
    trace.append({"type": "agent_done", "agent": "selection", "note": f"picked {len(sel['projects'])} projects - {sel['why'][:160]}"})
    pl = plan(lib, bscore, rscore, rep, mp, profile, sel=sel)
    jd_for_compose = jd + ("\n\nKey requirements: " + "; ".join(reqs) if reqs else "")

    def _compose(p):
        return compose(jd_for_compose, title, profile, evidence=evidence, variants=variants, agent=p)
    c = await asyncio.to_thread(_compose, pl)
    # ---- self-check: a requirement with direct evidence must be on the page
    out_dir = (out_root or accounts.out_dir("owner")) / ("agent-" + uuid.uuid4().hex[:10])
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "probe").mkdir(exist_ok=True)
    probe = await asyncio.to_thread(lambda: compose_docx(jd_for_compose, title, company, profile, out_dir / "probe", style=style, composed=copy.deepcopy(c),
                                                         evidence=evidence, variants=variants)) if c["gate"]["ok"] else {}
    missing_direct = [m for m in coverage(mp, on_page_ids(c, probe)) if m["band"] == "direct" and not m["on_page"]]
    retried = False
    if missing_direct:
        boost = {b for m in missing_direct for b in m["bullets"][:1]}
        c2 = await asyncio.to_thread(_compose, plan(lib, bscore, rscore, rep, mp, profile, boost=boost, sel=sel))
        if c2["gate"]["ok"]:
            c, retried = c2, True
    trace.append({"type": "agent_done", "agent": "self_check", "note": f"{len(missing_direct)} direct-evidence requirement(s) were off the page"
                  + ("; recomposed with them boosted" if retried else "")})
    # ---- write (existing verified pipeline)
    if tailor and c["gate"]["ok"]:
        c["tailoring"] = await tailor_step(c, jd_for_compose, title, profile, evidence)
    fam = c.get("family") or "swe"
    c = polish(c, profile, rep, fam)
    n_round = [0]

    def _render(cc):
        n_round[0] += 1
        d = out_dir / f"r{n_round[0]}"
        d.mkdir(exist_ok=True)
        return compose_docx(jd_for_compose, title, company, profile, d, style=style, composed=cc, evidence=evidence, variants=variants)
    r = await asyncio.to_thread(_render, c)
    if not r.get("path"):
        return {"error": r.get("error") or "resume could not be built", "trace": trace}
    # ---- critic loop: a recruiter-style review proposes swaps among VERIFIED bullets; keep a revision only if it scores higher
    text_of = {b["id"]: b["text"] for b in bullets}
    rank_ids = sorted(bscore, key=lambda k: -pl["bullet_bonus"].get(k, 0))
    adjust, rounds, crit = {}, [], None
    for rnd in range(3):
        if time.perf_counter() - t0 > 170:
            break
        page = await asyncio.to_thread(docx_text, Path(r["path"]))
        ids_on = on_page_ids(c, r)
        on_list = [(i, text_of[i]) for i in ids_on if i in text_of]
        off_list = [(i, text_of[i]) for i in rank_ids if i not in ids_on and i in text_of][:25]
        cr = await critic(job, rep, page, on_list, off_list, complete, entries=page_entries(c, profile, r))
        if crit is not None and cr["score"] is not None and crit["score"] is not None and cr["score"] < crit["score"]:
            c, r = prev_c, prev_r                          # the revision scored lower: keep the earlier page
            rounds.append({"round": rnd, "score": cr["score"], "kept": False})
            break
        rounds.append({"round": rnd, "score": cr["score"], "drop": len(cr["drop"]), "add": len(cr["add"]), "issues": cr["issues"], "kept": True})
        crit = cr
        if rnd == 2 or not (cr["drop"] or cr["add"]):
            break
        for i in cr["drop"]:
            adjust[i] = adjust.get(i, 0) - 60.0
        for i in cr["add"]:
            adjust[i] = adjust.get(i, 0) + 60.0
        tailored = {tuple(b.get("source_ids") or []): b["text"] for g in ("experience", "projects") for e in c["doc"].get(g, []) for b in e["bullets"]}
        c2 = await asyncio.to_thread(_compose, plan(lib, bscore, rscore, rep, mp, profile, sel=sel, adjust=adjust))
        if not c2["gate"]["ok"]:
            break
        for g in ("experience", "projects"):                # keep the wording already tailored and fact-checked
            for e in c2["doc"].get(g, []):
                for b in e["bullets"]:
                    b["text"] = tailored.get(tuple(b.get("source_ids") or []), b["text"])
        c2["tailoring"] = c.get("tailoring")
        c2 = polish(c2, profile, rep, fam)
        r2 = await asyncio.to_thread(_render, c2)
        if not r2.get("path"):
            break
        prev_c, prev_r, c, r = c, r, c2, r2
    trace.append({"type": "agent_done", "agent": "critic", "note": " -> ".join(str(x.get("score")) for x in rounds) + " (recruiter-style score per round)"})
    # ---- ATS pass: proven soft skills, proven missing hard skills, evidence summary - kept only if the score rises
    page = await asyncio.to_thread(docx_text, Path(r["path"]))
    c_ats, ats_rep = ats_boost(c, profile, jd_for_compose, title, page)
    if c_ats is not c:
        r_ats = await asyncio.to_thread(_render, c_ats)
        if r_ats.get("path") and (r_ats.get("ats_match") or 0) > (r.get("ats_match") or 0) and r_ats["gate"]["ok"]:
            ats_rep["after"], ats_rep["kept"] = r_ats.get("ats_match"), True
            c, r = c_ats, r_ats
        else:
            ats_rep["after"], ats_rep["kept"] = r_ats.get("ats_match"), False
    trace.append({"type": "agent_done", "agent": "ats_pass", "note": f"ATS {ats_rep['before']} -> {ats_rep.get('after', ats_rep['before'])}; "
                  f"added soft {ats_rep['added_soft']}, hard {ats_rep['added_hard']}, summary {ats_rep['summary']}"})
    ai = await review_step(r["path"], jd, r.get("report_path"), c.get("tailoring")) if review else None
    text = await asyncio.to_thread(docx_text, Path(r["path"]))
    # ---- report
    cov = coverage(mp, on_page_ids(c, r))
    base = await asyncio.to_thread(lambda: compose(jd, title, profile, evidence=evidence, variants=variants))   # the old builder's choice
    old_proj = [e["id"] for e in base["doc"]["projects"]][:4]
    new_proj = [e["id"] for e in c["doc"]["projects"] if e["id"] in on_page_proj(c, r)][:6]
    names = {x["id"]: x["name"] for x in lib}
    terms = [t for t in rep["hard_skills"] + rep["domain_terms"] if t]
    lib_text = " ".join(b["text"] for b in bullets).lower()
    covered = [t for t in terms if t.lower() in text.lower()]
    provable = [t for t in terms if t.lower() in lib_text]
    others = []
    if board:
        for a in board.list_applications(bk):
            if a.get("resume_text") and a.get("key") != job.get("key"):
                others.append((overlap(text, a["resume_text"]), a.get("company"), a.get("title")))
    worst = max(others) if others else (0, None, None)
    gaps = [m for m in cov if m["band"] == "gap"]
    known = {(x.get("skill") or "").lower() for x in (facts or {}).get("items") or []} | {s.lower() for s in (facts or {}).get("no") or []}
    logistics = re.compile(r"travel|clearance|citizen|authori[sz]|visa|sponsor|degree|bachelor|master|phd|gpa|relocat|on-?site|"
                           r"in[- ]person|hybrid|eligib|background check|years of experience|graduat|enrolled|available|"
                           r"\b(b\.?s|m\.?s|b\.?a|ph\.?d|bsc|msc)\b|pursuing|undergrad|student|major in|currently in school|"
                           r"returning to school|work authori[sz]ation|start date|summer 20\d\d", re.I)
    gap_q = [{"id": f"g{i}", "skill": m["req"][:120], "requirement": m["req"][:200]} for i, m in enumerate(gaps)
             if m["req"].lower() not in known and not logistics.search(m["req"])][:5]
    # owner's five-point rule: score every entry on the final page; ask one question per missing problem / result / role
    ents = page_entries(c, profile, r)
    fp = five_part(ents, (crit or {}).get("entries"))
    from jarvis.resume.bullet_parts import questions as story_questions
    miss = {e["id"]: set(e["missing"]) for e in fp["entries"]}
    story_q = [q for q in story_questions(ents, known, limit=8) if q["part"] in miss.get(q["record_id"], set())][:5]
    gap_q = gap_q + story_q
    agent = {"requirements": [{"req": m["req"], "band": m["band"], "on_page": m["on_page"], "why": m["why"],
                               "evidence": [next((b["text"] for b in bullets if b["id"] == x), "")[:200] for x in (m["shown"] or m["bullets"])[:1]]}
                              for m in cov],
             "covered_reqs": sum(1 for m in cov if m["on_page"]), "total_reqs": len(cov),
             "keywords_on_resume": len(covered), "keywords_total": len(terms), "keywords_provable": len(provable),
             "missing_provable": [t for t in provable if t not in covered][:12],
             "projects": [names.get(p, p) for p in new_proj], "old_builder_projects": [names.get(p, p) for p in old_proj],
             "self_check_retry": retried, "max_overlap": {"pct": worst[0], "company": worst[1], "title": worst[2]},
             "in_scope": in_scope, "llm_report": rep.get("llm"), "selection_why": sel.get("why"), "critic": rounds, "function": rep.get("function"), "domain": rep.get("domain"),
             "gap_questions": gap_q, "five_part": fp, "ats_pass": ats_rep, "elapsed_s": round(time.perf_counter() - t0, 1)}
    trace.append({"type": "agent_done", "agent": "resume_checker", "note": f"ATS {r.get('ats_match')} / quality {r.get('quality')} · "
                  f"{agent['covered_reqs']}/{agent['total_reqs']} requirements shown · overlap with other resumes {worst[0]}%"})
    files = {"resume": (Path(r["path"]).name, Path(r["path"]).read_bytes())}
    if r.get("report_path") and Path(r["report_path"]).exists():
        files["report"] = (Path(r["report_path"]).name, Path(r["report_path"]).read_bytes())
    result = {k: r.get(k) for k in ("family", "gate_ok", "ats_match", "jobscan_estimate", "quality", "fill")}
    result.update({"five_part": {k: fp[k] for k in ("avg", "min", "ok", "min_required")},
                   "five_part_ok": fp["ok"]})          # resume is 'ready' only when every entry answers >= 4 of 5
    result.update({"gate_ok": r["gate"]["ok"], "gaps": [g["skill"] for g in r.get("gaps", [])],
                   "fixes": [f.get("fix") for f in r.get("fixes") or []], "ai_reviews": ai,
                   "tailoring": {k: (r.get("tailoring") or {}).get(k) for k in ("tried", "changed", "rejected", "changes", "model", "judge", "note", "writers")}})
    return {"result": result, "files": files, "trace": trace, "agent": agent, "resume_text": text[:8000]}


def on_page_proj(c: dict, rendered: dict) -> set:
    ids = on_page_ids(c, rendered)
    return {e["id"] for e in c["doc"].get("projects", []) if any(set(b.get("source_ids") or []) & ids for b in e.get("bullets", []))}


# ================================================================== polish rules (what a recruiter-minded reviewer applies)
VAGUE_SKILLS = {"ai", "agents", "databases", "database", "evaluation", "consulting", "integration", "integrations", "prototyping",
                "security", "data warehouse", "customer-facing", "stakeholder management", "apis", "api", "automation",
                "artificial intelligence", "software development", "web applications", "application development",
                "communication", "collaboration", "leadership", "teamwork", "problem solving", "analytics", "research",
                "testing", "documentation", "workflows", "workflow", "debugging", "cloud computing", "big data", "algorithms",
                "operating systems", "data structures", "machine learning", "deep learning", "generative ai"}
PRESENT_TO_PAST = {"build": "Built", "builds": "Built", "building": "Built", "deploy": "Deployed", "deploys": "Deployed",
                   "use": "Used", "uses": "Used", "route": "Routed", "routes": "Routed", "evaluate": "Evaluated",
                   "evaluates": "Evaluated", "develop": "Developed", "developing": "Developed", "develops": "Developed",
                   "implement": "Implemented", "implements": "Implemented", "add": "Added", "adds": "Added",
                   "design": "Designed", "designs": "Designed", "create": "Created", "integrate": "Integrated",
                   "integrates": "Integrated", "extract": "Extracted", "serve": "Served", "run": "Ran", "runs": "Ran",
                   "train": "Trained", "test": "Tested", "automate": "Automated", "analyze": "Analyzed", "compare": "Compared",
                   "represent": "Represented", "distinguish": "Distinguished", "validate": "Validated", "screen": "Screened"}
HEDGES = [(re.compile(r"\ba reported\s+", re.I), ""), (re.compile(r"\breported\s+(?=\d)", re.I), "")]
SWE_LIKE = {"swe", "ai", "fullstack", "quant"}


def past_tense(text: str) -> str:
    """'Deploy the …' -> 'Deployed the …'; in-progress projects are written as completed work done so far."""
    m = re.match(r"^(\w+)(\b.*)$", text.strip(), re.S)
    if not m:
        return text
    w = m.group(1)
    new = PRESENT_TO_PAST.get(w.lower())
    out = (new + m.group(2)) if new else text.strip()
    for pat, rep in HEDGES:
        out = pat.sub(rep, out)
    return out


def concrete_skills(skills: list[str], page_tech: list[str]) -> list[str]:
    """Only named tools / languages / platforms: vague words out; tools from the records shown on the page added."""
    out, seen = [], set()
    for s in list(skills) + list(page_tech):
        base = re.sub(r"\s*\(.*\)$", "", s).strip()
        k = base.lower()
        if not base or k in VAGUE_SKILLS or k in seen or len(base) > 32:
            continue
        seen.add(k)
        out.append(s)
    return out[:34]


SKILL_BUCKETS = [
    ("Languages", r"^(python|java|javascript|typescript|c\+\+|c|c#|go|rust|sql|php|dart|kotlin|swift|r|html|css|bash|scala)$"),
    ("AI and LLM", r"llm|large language|rag|langgraph|langchain|mcp|openai|gemini|groq|nvidia|nim|ollama|whisper|ragas|embedding|"
                   r"chroma|qdrant|pinecone|vector|hugging|pytorch|tensorflow|scikit|keras|nltk|opencv|bert|transformer|crewai|adk|vertex"),
    ("Cloud and Backend", r"cloud|gcp|aws|azure|fastapi|flask|django|node|express|spring|docker|kubernetes|firebase|firestore|"
                          r"supabase|sse|rest|graphql|kafka|redis|linux|git"),
    ("Data and Databases", r"postgres|mysql|sqlite|mongo|bigquery|pandas|numpy|spark|pyspark|hive|power bi|tableau|excel|"
                           r"sap|labware|archibus|data"),
    ("Frontend and Mobile", r"react|next|flutter|android|vue|angular|tailwind|three"),
]


def group_concrete(skills: list[str]) -> list[tuple[str, list[str]]]:
    out = {g: [] for g, _ in SKILL_BUCKETS}
    out["Tools and Platforms"] = []
    for s_ in skills:
        k = re.sub(r"\s*\(.*\)$", "", s_).lower()
        for g, pat in SKILL_BUCKETS:
            if re.search(pat, k):
                out[g].append(s_)
                break
        else:
            out["Tools and Platforms"].append(s_)
    return [(g, v[:12]) for g, v in out.items() if v]


def stack_line(rec: dict, terms: list[str], n: int = 6) -> str:
    """'Python, LangGraph, FastAPI, …' - the record's own tech list, the posting's terms first."""
    tech = [t for t in rec.get("tech") or [] if t and len(t) <= 24]
    low = [t.lower() for t in terms]
    tech.sort(key=lambda t: (0 if any(t.lower() in x or x in t.lower() for x in low) else 1))
    return ", ".join(tech[:n])


def polish(c: dict, profile: dict, rep: dict, fam: str) -> dict:
    """Apply the recruiter rules to a composed page (all text stays verified record text)."""
    recs = {r["id"]: r for g in ("experience", "projects") for r in profile.get(g, [])}
    terms = rep.get("hard_skills", []) + rep.get("domain_terms", [])
    doc = c["doc"]
    for g in ("experience", "projects"):
        for e in doc.get(g, []):
            for b in e.get("bullets", []):
                b["text"] = past_tense(b["text"])
    current = {r["id"] for r in profile.get("experience", []) if not r.get("end") and r.get("employment_type") != "volunteer"}
    for e in doc.get("experience", []):
        if e["id"] in current and e.get("bullets"):
            e["min"] = max(e.get("min", 0), 1)            # the job you hold now always shows at least one line
    doc["stacks"] = {e["id"]: stack_line(recs.get(e["id"], {}), terms) for e in doc.get("projects", []) if recs.get(e["id"], {}).get("tech")}
    page_tech = [t for e in doc.get("projects", []) for t in (recs.get(e["id"], {}).get("tech") or [])]
    page_tech += [t for e in doc.get("experience", []) for t in (recs.get(e["id"], {}).get("tech") or [])]
    sk = concrete_skills(doc.get("skills") or [], page_tech)
    low = {x.lower() for x in sk}
    sk = [x for x in sk if not (x.lower() == "google cloud" and "google cloud run" in low)]   # no near-duplicates
    doc["skills"] = sk
    doc["skill_groups"] = group_concrete(sk)
    doc["soft_skills"] = []
    doc["skills_heading"] = "Technical Skills"
    # awards, hackathons and publications are evidence: they compete with weak bullets instead of being dropped first
    ps = sorted(b.get("p", 0) for g in ("experience", "projects") for e in doc.get(g, []) for b in e.get("bullets", []))
    q = (lambda f: ps[int(f * (len(ps) - 1))] if ps else 0)                               # noqa: E731
    pri = {"Awards": q(0.45), "Hackathons": q(0.35), "Publications": q(0.40), "Certifications": -1e6}
    doc["extras"] = [{**x, "p": pri.get(x["label"], x.get("p", 0))} for x in doc.get("extras") or [] if x["label"] != "Certifications"]
    # header: the role title only; summary only where it adds evidence (FDE / data roles), never the "Hands-on with" list
    c["tagline"] = c.get("title") or c.get("tagline", "").split("|")[0].strip()
    summ = c.get("summary") or ""
    sents = [x for x in re.split(r"(?<=\.)\s+(?=[A-Z])", summ.strip()) if x and not x.startswith("Hands-on with")]
    c["_summary_evidence"] = " ".join(sents[1:] or sents)
    c["summary"] = "" if fam in SWE_LIKE else c["_summary_evidence"]
    return c


# ================================================================== ATS pass (Kairo, 2026-11-05)
# Diagnosis on real builds: hard skills were ~fully covered, but the ATS score lost up to 20 points on SOFT skills (the
# polish rule printed no soft skills at all) and 5 on the missing summary. The pass below adds only what the master data
# proves: a "Professional Skills" line with the posting's soft skills that the records show, posting hard skills that are
# in the records but not on the page, and (if still short) the evidence summary. Nothing is invented.
ATS_TARGET = 85
SOFT_EVIDENCE = {
    "Communication": r"stakeholder|requirement session|present|taught|client|communicat",
    "Verbal and written communication skills": r"(authored|documented|wrote|paper).*(present|taught|stakeholder)|(present|taught|stakeholder).*(authored|documented|paper)",
    "Leadership": r"\bled\b|leader|\blead\b|coordinator",
    "Mentorship": r"mentor|taught|instructor",
    "Analytical": r"analy[sz]",
    "Problem-solving skills": r"root-cause|root cause|resolv|debug|troubleshoot",
    "Organizational skills": r"coordinat|organi[sz]|planned|schedul",
    "Client interaction": r"client",
    "Conduct research": r"research|published|paper",
    "Collaboration": r"collaborat|co-?develop|co-?author|co-?built|team|stakeholder",
    "Teamwork": r"team|co-?develop|co-?author|co-?built",
    "Attention to detail": r"validation|audit|test script|discrepanc|traceab",
    "Ownership": r"end to end|end-to-end|built|deployed|owned",
    "Creative": r"hackathon|designed",
    "Curiosity": r"research|explor",
    "Willingness to learn": r"curriculum|course|completed a",
    "Professionalism": r"consultant|client",
    "Confidentiality": r"21 cfr|gxp|privacy|confidential|audit",
    "Entrepreneurial": r"hackathon|startup|founder",
    "Adaptability": r"pharmaceutical.*(hospital|campus)|(hospital|campus).*pharmaceutical",
    "Time management": r"deadline|four days|four-day|weekly|month-long",
}


def profile_text(profile: dict) -> str:
    parts = []
    for g in ("experience", "projects", "leadership", "recognition", "publications"):
        for r in profile.get(g) or []:
            parts += [str(r.get(k) or "") for k in ("title", "name", "role", "organization", "subtitle", "objective")]
            parts += [(b.get("text") if isinstance(b, dict) else str(b)) or "" for b in r.get("bullets") or []]
            parts += [str(t) for t in r.get("tech") or []]
    sk = profile.get("skills")
    if isinstance(sk, dict):
        for v in sk.values():
            parts += [str(x.get("name") if isinstance(x, dict) else x) for x in (v if isinstance(v, list) else [v])]
    elif isinstance(sk, list):
        parts += [str(x.get("name") if isinstance(x, dict) else x) for x in sk]
    return " \n".join(parts).lower()


def soft_proven(missing_soft: list[str], ptext: str) -> list[str]:
    """A soft skill goes on the page only when the records show it AND use the word itself: the checker flags a skill
    line the records never name as stuffing (live test 2026-11-26: 'Professional Skills: Communication' was added here,
    then the checker asked to remove it as unsupported)."""
    return [s for s in missing_soft if SOFT_EVIDENCE.get(s) and re.search(SOFT_EVIDENCE[s], ptext, re.I)
            and re.search(re.escape(s.split()[0].lower()[:7]), ptext.lower())]


def hard_proven(missing_hard: list[str], ptext: str) -> list[str]:
    out = []
    for h in missing_hard:
        k = re.sub(r"\s*\(.*\)$", "", h).strip().lower()
        if k and re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", ptext):
            out.append(h)
    return out


def _years(start: str | None, end: str | None) -> int:
    try:
        y1, m1 = map(int, (start or "")[:7].split("-"))
        y2, m2 = map(int, (end or "")[:7].split("-"))
        return max(0, round(((y2 - y1) * 12 + (m2 - m1)) / 12))
    except ValueError:
        return 0


NUM = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def fact_summary(profile: dict, matched_hard: list[str], added_hard: list[str]) -> str:
    """One plain sentence from verified facts only: degree + school, the longest full-time role, and the posting's hard
    skills that are already on the page (proven by the records)."""
    edu = next((e for e in profile.get("education") or [] if e.get("end_is_expected")), (profile.get("education") or [{}])[0])
    jobs = [e for e in profile.get("experience") or [] if e.get("employment_type") == "full-time" and e.get("end")]
    job = max(jobs, key=lambda e: _years(e.get("start"), e.get("end")), default=None)
    deg = edu.get("short") or edu.get("degree")
    school = edu.get("short_institution") or ("USC" if "southern california" in (edu.get("institution") or "").lower() else edu.get("institution"))
    if not deg or not school:
        return ""
    s = f"{deg} student at {school}"
    if job and _years(job.get("start"), job.get("end")):
        n = _years(job.get("start"), job.get("end"))
        org = "EY" if "ernst" in (job.get("organization") or "").lower() else job.get("organization")
        s += f" with {NUM.get(n, n)} year{'s' if n != 1 else ''} as a {job.get('title')} at {org}"
    generic = {"ai", "artificial intelligence", "machine learning", "deep learning", "computer science", "robotics", "data",
               "research", "software engineering", "software development", "engineering", "analytics", "data science",
               "data analysis", "computer vision", "natural language processing", "nlp", "automation", "testing", "cloud"}
    tools = []
    for t in matched_hard + added_hard:
        k = re.sub(r"\s*\(.*\)$", "", t).strip().lower()
        if len(t) <= 24 and k not in generic and k not in VAGUE_SKILLS and any(re.search(pat, k) for _, pat in SKILL_BUCKETS[:3] + SKILL_BUCKETS[4:]) \
                and t not in tools:
            tools.append(t)
    tools = tools[:5]
    if tools:
        s += f"; builds with {', '.join(tools[:-1]) + ' and ' + tools[-1] if len(tools) > 1 else tools[0]}"
    return s + "."


def ats_boost(c: dict, profile: dict, jd: str, title: str, page_text: str) -> tuple[dict, dict]:
    """(new composed page or c, report). Adds only proven keywords; the caller re-renders and keeps it if ATS rises."""
    import copy
    from jarvis.resume.ats_score import ats_score
    a = ats_score(page_text, jd, title)
    rep = {"before": a["score"], "added_soft": [], "added_hard": [], "summary": False, "unprovable_hard": [], "unprovable_soft": []}
    if a["score"] >= ATS_TARGET:
        return c, rep
    ptext = profile_text(profile)
    soft = soft_proven(a["missing_soft"], ptext)
    hard = hard_proven(a["missing_hard"], ptext)
    rep.update(added_soft=soft[:8], added_hard=hard[:8], unprovable_hard=[h for h in a["missing_hard"] if h not in hard][:10],
               unprovable_soft=[x for x in a["missing_soft"] if x not in soft][:10])
    c2 = copy.deepcopy(c)
    doc = c2["doc"]
    if soft:
        doc["soft_skills"] = soft[:8]
    if hard:
        sk = list(doc.get("skills") or []) + [h for h in hard if h.lower() not in {x.lower() for x in doc.get("skills") or []}]
        doc["skills"] = sk
        doc["skill_groups"] = group_concrete(sk)
    if not a["tips_detail"].get("summary"):
        line = fact_summary(profile, a.get("matched_hard") or [], hard)
        if line:
            c2["summary"] = line
            rep["summary"] = True
    changed = bool(soft or hard or rep["summary"])
    return (c2 if changed else c), rep


# ================================================================== critic loop (reviews the page like a recruiter)
CRITIC_PROMPT = """You are a demanding technical recruiter reviewing a ONE-page resume for the job below.
Score it 0-100 for how convincingly it proves fit in a 7-second skim. Then propose at most 6 swaps that would most raise
the score, choosing ONLY from the ids given: "drop" ids of on-page bullets that are weak, duplicated, off-topic or filler;
"add" ids of off-page bullets that prove a requirement better. Never invent text.
Also list "issues" (max 5, short).
Then judge every ENTRY listed under ENTRIES ON THE PAGE on the owner's five-point rule - across its bullets, does it say:
problem (what problem was solved / why the work existed), built (what exactly was built, with which technologies or
methods), challenge (what made it technically hard), result (a measurable or concrete outcome), role (the candidate's own
part: solo, led, which piece of a team project)? 1 = clearly stated, 0 = missing or vague. Prefer "add" swaps that fill a
missing part with a verified bullet. Return JSON only:
{"score": n, "drop": [...], "add": [...], "issues": [...],
 "entries": [{"id": "<entry id>", "problem": 0|1, "built": 0|1, "challenge": 0|1, "result": 0|1, "role": 0|1, "fix": "<short>"}]}"""


async def critic(job: dict, rep: dict, page_text: str, on_page: list[tuple], off_page: list[tuple], complete=None,
                 entries: list[dict] | None = None) -> dict:
    from jarvis.llm import router
    complete = complete or router.complete
    msg = (f"JOB: {job.get('title')} at {job.get('company')}\nMUST-HAVES: {json.dumps((rep.get('must_have') or [])[:10])}\n"
           f"NICE-TO-HAVES: {json.dumps((rep.get('nice_to_have') or [])[:6])}\n\nRESUME PAGE:\n{page_text[:9000]}\n\n"
           "ON-PAGE BULLETS (id: text):\n" + "\n".join(f"{i}: {t[:200]}" for i, t in on_page) +
           "\n\nOFF-PAGE VERIFIED BULLETS (id: text):\n" + "\n".join(f"{i}: {t[:200]}" for i, t in off_page) +
           "\n\nENTRIES ON THE PAGE (id | name | role line):\n" + "\n".join(
               f"{e['id']} | {e['name']} | {e.get('role') or '-'}\n  " + "\n  ".join(b[:220] for b in e["bullets"]) for e in entries or []))
    try:
        r = await complete("grounded", [{"role": "system", "content": CRITIC_PROMPT}, {"role": "user", "content": msg[:26000]}],
                           max_tokens=1500, temperature=0, json_mode=True)
        d = _json(r.get("text"))
    except Exception:  # noqa: BLE001
        d = {}
    on_ids, off_ids = {i for i, _ in on_page}, {i for i, _ in off_page}
    try:
        score = float(d.get("score"))
    except (TypeError, ValueError):
        score = None
    return {"score": score, "drop": [x for x in d.get("drop") or [] if x in on_ids][:6],
            "add": [x for x in d.get("add") or [] if x in off_ids][:6], "issues": [str(x)[:160] for x in d.get("issues") or []][:5],
            "entries": _entry_scores(d.get("entries"), {e["id"] for e in entries or []})}


def _entry_scores(rows, ids: set) -> dict:
    """{entry id: {part: 0|1, ..., 'fix': str}} from the critic's JSON; unknown ids and malformed rows are ignored."""
    from jarvis.resume.bullet_parts import PARTS
    out = {}
    for x in rows or []:
        if not isinstance(x, dict) or x.get("id") not in ids:
            continue
        try:
            out[x["id"]] = {**{p: 1 if int(x.get(p) or 0) else 0 for p in PARTS}, "fix": str(x.get("fix") or "")[:200]}
        except (TypeError, ValueError):
            continue
    return out


def five_part(entries: list[dict], llm: dict | None = None) -> dict:
    """Per-entry five-part score that GATES auto-apply. The deterministic check (plus the parts the owner's own story
    answers declare) decides, so the same page always gets the same score: live test 2026-11-26 showed the recruiter
    model's verdict on one unchanged entry moving 4 -> 3 between rebuilds, which would hold an application forever.
    The model's view is kept as advice: the parts it disputes and its suggested fix are shown on the card."""
    from jarvis.resume.bullet_parts import PARTS, entry_report
    from jarvis.resume.quality_score import FIVE_PART_MIN
    rows = []
    for e in entries:
        parts = entry_report(e["bullets"], e.get("role"), e.get("declared"))["parts"]
        j = (llm or {}).get(e["id"])
        disputed = [p for p in PARTS if j and parts[p] and not j.get(p) and not (p == "role" and e.get("role"))]
        rows.append({"id": e["id"], "name": e["name"], "score": sum(parts.values()), "parts": parts,
                     "missing": [p for p in PARTS if not parts[p]], "by": "rules+model advice" if j else "rules",
                     "disputed": disputed, "fix": (j or {}).get("fix", "")})
    return {"entries": rows, "avg": round(sum(r["score"] for r in rows) / len(rows), 2) if rows else None,
            "min": min((r["score"] for r in rows), default=None), "of": len(PARTS), "min_required": FIVE_PART_MIN,
            "ok": bool(rows) and all(r["score"] >= FIVE_PART_MIN for r in rows)}
