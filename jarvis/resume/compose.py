"""Deterministic per-job resume (no LLM): the fast path used when Jarvis prepares many applications at once.

job -> role family -> framing plan (role_framing) -> bullets chosen from the user's gate-checked role variants and
verified source bullets, ranked by the job's own keywords -> skills (only evidenced ones, job keywords first) ->
summary from verified facts -> zero-fabrication gate -> one-page .docx (docx_render).
Nothing is reworded here, so nothing new can be claimed; the LLM Builder (builder.py) remains the slower, deeper path."""
from __future__ import annotations

import json
import re
from pathlib import Path

from jarvis.analysis.keywords import extract_job_keywords
from jarvis.resume import role_framing as rf
from jarvis.resume.builder import merged_evidence, skills_section
from jarvis.resume import bullet_parts as bp
from jarvis.resume.verify import record_index, verify_document

ROOT = Path(__file__).resolve().parents[2]
TAGLINE_FOCUS = {"fde": "Customer-Facing Delivery | AI Agents and Integrations", "ai": "LLM Agents | RAG and Evaluation",
                 "swe": "Backend Services | APIs and Testing", "data_science": "Modeling | Evaluation and Analysis",
                 "data_eng": "Data Pipelines | Reconciliation and Data Quality", "fullstack": "Full-Stack Web and Mobile | APIs",
                 "quant": "Python | Quantitative Evaluation"}
SUMMARY_FACTS = {   # family -> clauses; each must pass the zero-fabrication gate against ONE of the user's records
    "fde": ["worked on a complete hospital management system (HMIS) implementation across every module, from daily requirement "
            "sessions with each department to QA and production testing",
            "built Kairo, a LangGraph multi-agent job-search assistant served by FastAPI with SSE streaming on Google Cloud Run",
            "co-built a Power Apps and Power Automate document-routing application adopted across global EY teams"],
    "ai": ["built Kairo, a LangGraph multi-agent job-search assistant served by FastAPI with SSE streaming on Google Cloud Run",
           "evaluated RAG with RAGAS and hand-labelled 1,594 real postings",
           "integrated AI image interpretation and speech transcription into a warehouse operations app"],
    "swe": ["built a FastAPI service with SSE streaming for a LangGraph multi-agent assistant on Google Cloud Run",
            "verified authorization and publishing safeguards with 65 automated tests",
            "built PDF bank-statement imports with OCR fallback and duplicate handling"],
    "data_science": ["hand-labelled 1,594 real postings and measured 0.97 precision on 270 unseen postings",
                     "compared MLP, Gradient Boosting, AdaBoost, Bagging and Random Forest models"],
    "data_eng": ["reconcile department survey spreadsheets against Archibus space records for 15-20 departments",
                 "built PDF bank-statement imports with OCR fallback and duplicate handling"],
    "fullstack": ["co-developed a Flutter and Node.js/Express finance application with Supabase row-level security",
                  "built a FastAPI app that streams agent answers over SSE to a chat page"],
    "quant": ["hand-labelled 1,594 real postings and measured 0.97 precision on 270 unseen postings",
              "connected OpenAI tool calls to deterministic financial calculations"],
}


def _where(group: str, entry: dict, profile: dict) -> str:
    """'At Acme Analytics' / 'In the Shared Budget App project' for a summary clause taken from that record."""
    rec = next((r for r in profile.get(group, []) if r.get("id") == entry.get("id")), {}) or {}
    if group == "experience" and rec.get("organization"):
        return f"At {rec['organization']}"
    name = rec.get("name") or entry.get("name")
    return f"In the {name} project" if name else ""


def _clause_ok(text: str, profile: dict, evidence: dict) -> bool:
    """A summary clause is allowed when it passes the gate against a single record (so one project's limits never block
    another project's facts, and nothing is stitched together from several records)."""
    for group in ("experience", "projects"):
        for r in profile.get(group, []):
            if r.get("visibility", "resume_ok") != "resume_ok":
                continue
            if verify_document({group: [{"id": r["id"], "bullets": [text[0].upper() + text[1:] + "."]}]}, profile, evidence)["ok"]:
                return True
    return False


_GENERIC = re.compile(r"^(integrations?|api integration|automation|automation tools|workflows?|analytics|"
                      r"advanced analytics|prototyping|research|evaluation|testing|cloud computing|data structures|"
                      r"algorithms|computer science|big data|agents|debugging|documentation)$", re.I)
_SOFTISH = re.compile(r"customer|stakeholder|requirement|presentation|communication|^testing$", re.I)


def summary_ok(summary: str, fam: str, profile: dict, evidence: dict, title: str = "") -> bool:
    """Gate for the summary: sentence 1 against all records combined, the achievement clauses each against one record,
    sentence 3 lists only skills from the verified skills line."""
    sents = re.split(r"(?<=\.)\s+(?=[A-Z])", summary.strip())
    first = sents[0].replace(title, "the role") if title else sents[0]      # the job title is the employer's words, not a claim
    if not sents or not verify_document({"summary": first}, profile, evidence)["ok"]:
        return False
    for s in sents[1:]:
        if s.startswith("Hands-on with"):
            continue
        for clause in s.rstrip(".").split("; "):
            if not _clause_ok(clause[0].lower() + clause[1:], profile, evidence):
                return False
    return True


def build_summary(fam: str, title: str, profile: dict, evidence: dict, skills: list[str], job_forms: list[str],
                  fallback: list[str] | None = None) -> str:
    """Three sentences: who (degree, school, GPA, last role) + target role; two verified achievements for this role
    family; the job's own hard skills that the candidate's records prove."""
    ed = (profile.get("education") or [{}])[0]
    inst = str(ed.get("institution", ""))
    the = "the " if inst.startswith("University") else ""
    gpa = f" (GPA {ed['gpa']}/{ed.get('gpa_scale')})" if ed.get("gpa") else ""
    work = [r for r in profile.get("experience", []) if r.get("visibility", "resume_ok") == "resume_ok" and r.get("end")
            and r.get("employment_type") == "full-time"]
    prior = ""
    if work:
        w = max(work, key=lambda r: str(r.get("end")))
        prior = f", with prior full-time experience as a {w.get('title')} at {w.get('organization')}"
    art = "an" if title[:1].lower() in "aeiou" else "a"
    s1 = f"{ed.get('degree', 'Computer Science')} student at {the}{inst}{gpa}{prior}, seeking {art} {title} role."
    if not verify_document({"summary": s1.replace(title, "the role")}, profile, evidence)["ok"]:
        s1 = f"{ed.get('degree', 'Computer Science')} student at {the}{inst} seeking {art} {title} role."
    clauses = [c for c in SUMMARY_FACTS.get(fam, []) if _clause_ok(c, profile, evidence)][:2]
    if not clauses:                       # other candidates: their own strongest verified bullets, as written, each
        for b in fallback or []:          # with where it happened, so a project is never read as paid work
            b, where = (b if isinstance(b, tuple) else (b, ""))
            c = b.rstrip(". ")
            c = c[0].lower() + c[1:]
            if sum(len(x.split()) for x in clauses) + len(c.split()) <= 45 and _clause_ok(c, profile, evidence):
                if where and clauses:
                    where = where[0].lower() + where[1:]
                clauses.append(f"{where}, {c}" if where else c)
    s2 = ("; ".join(clauses)[0].upper() + "; ".join(clauses)[1:] + ".") if clauses else ""
    hits = []
    for f in job_forms:                 # the job's hard skills, most important first, that the skills line (verified) has
        x = next((x for x in skills if re.sub(r"\s*\(.*\)$", "", x).lower() == f.lower() or f.lower() in x.lower()), None)
        if x and x not in hits and not _SOFTISH.search(x):
            hits.append(x)
    umbrella = re.compile(r"^(artificial intelligence|ai|machine learning|large language models|generative ai|enterprise software|"
                          r"full-stack|software development|data engineering)\b", re.I)
    hits = [h for h in hits if not umbrella.search(h)] + [h for h in hits if umbrella.search(h)]   # named tools first
    hits = [h for h in hits if not _GENERIC.match(h)]          # 'Integrations', 'API', 'Automation' are not tools
    s3 = ""
    if len(hits) >= 3:
        s3 = "Hands-on with " + ", ".join(hits[:5][:-1]) + " and " + hits[:5][-1] + "."
    return " ".join(x for x in (s1, s2, s3) if x)


def _private(name: str, default):
    try:
        return json.loads((ROOT / "private" / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _kw_hits(text: str, kw_forms: list[str]) -> int:
    low = text.lower()
    return sum(1 for f in kw_forms if re.search(rf"(?<![a-z0-9]){re.escape(f.lower())}(?![a-z0-9])", low))


# How each role family spends the page. Software-type roles lead with what the candidate BUILT (projects first, the
# consulting role cut to its build / automation / testing bullets); FDE leads with customer delivery (experience first,
# requirements-to-production work in full). Same verified records, different emphasis.
LAYOUT = {
    "fde":          {"order": ["experience", "projects"], "lead_cap": 8, "exp_cap": 4, "proj_cap": 4, "exp_base": 100, "exp_min": 4,
                     "proj_base": 78, "proj_min": 1, "strong_projects": 3, "style": "delivery"},
    "swe":          {"order": ["projects", "experience"], "lead_cap": 3, "exp_cap": 2, "proj_cap": 5, "exp_base": 82, "exp_min": 2,
                     "proj_base": 104, "proj_min": 3, "strong_projects": 3, "style": "build"},
    "fullstack":    {"order": ["projects", "experience"], "lead_cap": 3, "exp_cap": 2, "proj_cap": 5, "exp_base": 82, "exp_min": 2,
                     "proj_base": 104, "proj_min": 3, "strong_projects": 3, "style": "build"},
    "ai":           {"order": ["projects", "experience"], "lead_cap": 3, "exp_cap": 2, "proj_cap": 5, "exp_base": 80, "exp_min": 2,
                     "proj_base": 106, "proj_min": 3, "strong_projects": 3, "style": "ai"},
    "data_eng":     {"order": ["experience", "projects"], "lead_cap": 3, "exp_cap": 3, "proj_cap": 5, "exp_base": 92, "exp_min": 2,
                     "proj_base": 98, "proj_min": 2, "strong_projects": 3, "style": "data"},
    "data_science": {"order": ["projects", "experience"], "lead_cap": 3, "exp_cap": 2, "proj_cap": 5, "exp_base": 80, "exp_min": 2,
                     "proj_base": 104, "proj_min": 2, "strong_projects": 3, "style": "data"},
    "quant":        {"order": ["projects", "experience"], "lead_cap": 3, "exp_cap": 2, "proj_cap": 5, "exp_base": 80, "exp_min": 2,
                     "proj_base": 104, "proj_min": 2, "strong_projects": 3, "style": "data"},
}
_STYLE = {
    "build":    (r"\b(built|develop|co-developed|co-built|implement|automat|script|test|api|app|application|integrat|deploy|"
                 r"debug|root-cause|fastapi|flutter|node|postgres|supabase|oauth|python)", r"\b(document|traceability|rtm|"
                 r"urs|frs|fra|audit readiness|validation summary|regulatory|gathered information)"),
    "ai":       (r"\b(llm|agent|rag|langgraph|model|ai\b|embedding|evaluat|ragas|precision|tool call|ollama|whisper|vision|"
                 r"classif|built|automat)", r"\b(document|traceability|rtm|urs|frs|fra|audit readiness|regulatory)"),
    "data":     (r"\b(data|sql|pandas|reconcil|duplicate|import|pipeline|csv|spreadsheet|record|label|precision|model|"
                 r"evaluat|statistic|feature|dataset|ocr)", r"\b(traceability|rtm|urs|frs|fra|audit readiness|regulatory)"),
    "delivery": (r"\b(requirement|stakeholder|department|client|deploy|production|testing|qa server|approval|end users|"
                 r"specification|integration|delivery)", r""),
}


def _style_bonus(text: str, style: str) -> float:
    good, bad = _STYLE.get(style, ("", ""))
    low = text.lower()
    return (min(12.0, 4.0 * len(set(re.findall(good, low)))) if good else 0.0) - (6.0 if bad and re.search(bad, low) else 0.0)


_LANGS = {"python", "sql", "javascript", "typescript", "java", "c++", "dart", "html", "css", "php", "go", "r"}
_GENERIC_SKILLS = {"python programming", "routing", "audit", "programming", "workflow", "research", "dashboard", "linear",
                   "computer engineering", "computer science", "engineering",
                   "spreadsheet", "verification", "monitoring", "middleware", "logistics", "oncology", "hackathons"}
_LEADER = re.compile(r"\b(leader|mentor|volunteer|coordinator|referee|ambassador|president|captain)\b", re.I)


def _leadership(profile: dict, used: set[str]) -> list[dict]:
    """Leadership / volunteering records (and experience records that are really leadership, e.g. orientation leader),
    newest first, with their verified bullets as written."""
    from jarvis.resume.role_framing import bullet_usable
    recs = [r for r in profile.get("leadership", []) if r.get("visibility", "resume_ok") == "resume_ok"]
    recs += [r for r in profile.get("experience", []) if _LEADER.search(r.get("title") or "") and r["id"] not in used
             and r.get("visibility", "resume_ok") == "resume_ok"]
    recs.sort(key=lambda r: str(r.get("start") or ""), reverse=True)
    out = []
    for i, r in enumerate(recs):
        bl = [b for b in r.get("bullets", []) if bullet_usable(b)][:2]
        if bl:
            out.append({"id": r["id"], "bullets": [{"text": b["text"], "source_ids": [b["id"]],
                                                    "p": -10 - 2 * i - 3 * j}      # filler: only if the page still has room
                                                   for j, b in enumerate(bl)]})
    return out


def _extras(profile: dict) -> list[dict]:
    ok = lambda x: x.get("visibility", "resume_ok") == "resume_ok"  # noqa: E731
    out = []
    aw = [x["text"].rstrip(". ") for x in profile.get("recognition", []) if ok(x) and x.get("type") == "award"]
    if aw:
        out.append({"label": "Awards", "text": "; ".join(aw), "p": -4})
    hk = [x["text"].rstrip(". ") for x in profile.get("recognition", []) if ok(x) and x.get("type") == "hackathon"]
    if hk:
        out.append({"label": "Hackathons", "text": "; ".join(hk), "p": -5})
    pubs = [f"{x['title']} ({x.get('venue')}, {x.get('year')})" for x in profile.get("publications", []) if ok(x) and x.get("title")]
    if pubs:
        out.append({"label": "Publications", "text": "; ".join(pubs), "p": -7})
    certs = [x["text"].rstrip(". ") for x in profile.get("certifications", []) if ok(x)][:3]
    if certs:
        out.append({"label": "Certifications", "text": "; ".join(certs), "p": -12})
    return out


def display_title(job_title: str) -> str:
    """'Forward Deployed Software Engineer, Internship' -> 'Forward Deployed Software Engineer Intern'."""
    from jarvis.resume.ats_score import clean_title
    t = clean_title(job_title)
    core = re.sub(r"[,\s]+(internship|intern|co-?op)$", "", t, flags=re.I).strip(" ,")
    intern = core != t or bool(re.search(r"\bintern", job_title, re.I))
    core = re.sub(r",\s*([^,]+)$", r" (\1)", core)       # 'Data Scientist, Product' -> 'Data Scientist (Product)'
    if core and intern and "intern" not in core.lower():
        return f"{core} Intern"
    return core or t


def _jd_spelling(s: str, kws: list[dict]) -> str:
    """Write a skill the way the posting writes it when the two are the same term in another form ('API' vs 'APIs',
    'LLMs' vs 'Large language models (LLMs)'). ATS parsers do not link those forms."""
    long_ = re.sub(r"\s*\(.*\)$", "", s).strip()
    short = (re.search(r"\(([^()]*)\)$", s) or [None, ""])[1]
    mine = {x.lower().rstrip("s") for x in (long_, short) if x}
    for k in kws:
        forms = [f for f in (k.get("jd_forms") or [])]
        same = [f for f in forms if f.lower().rstrip("s") in mine]
        if not same:
            continue
        if len({f.lower() for f in forms}) == 1:
            f = same[0]
            if f.lower() == long_.lower() or (short and f.lower() == short.lower()):
                return s if f.lower() == long_.lower() and short and short.lower() in {x.lower() for x in forms} else (long_ if f.lower() == long_.lower() else short)
            return f[0].upper() + f[1:] if f[:1].islower() and long_[:1].isupper() else f
        return s
    return s


def _not_a_gap(g: dict, profile: dict) -> bool:
    """Generic words ('Workflow') and what a computer-science degree covers ('Algorithms') are never skill gaps."""
    from jarvis.resume.verify import GENERIC_SKILLS as GENERIC_WORDS
    sk = (g.get("skill") or "").lower()
    cs = any("comput" in str(e.get("degree") or "").lower() for e in profile.get("education") or [])
    return sk in _GENERIC_SKILLS or sk in GENERIC_WORDS or (cs and sk in _CS_DEGREE_COVERS)


_CS_DEGREE_COVERS = {"software engineering", "software development", "programming", "computer science", "data structures",
                     "algorithms", "data structures and algorithms", "object-oriented programming", "oop", "coding",
                     "problem solving", "debugging", "software design"}


_PART_W = {"problem": 3.0, "result": 2.0, "challenge": 1.0, "built": 0.5}


def compose(job_text: str, job_title: str, profile: dict, evidence: dict | None = None, variants: dict | None = None,
            per_exp: int = 4, per_proj: int = 4, n_exp: int = 5, n_proj: int = 7, agent: dict | None = None) -> dict:
    """Hands the renderer MORE verified content than one page holds, each bullet with a priority 'p'; the renderer keeps
    the highest-priority content that fills the page exactly."""
    evidence = merged_evidence(profile, evidence if evidence is not None else _private("skill_evidence.json", {}).get("evidence"))
    variants = variants if variants is not None else _private("role_variants.json", {}).get("variants", {})
    fam = rf.family_of(job_title) or "swe"
    plan = rf.plan(fam, profile, evidence, variants=variants, max_projects=n_proj)
    kws = extract_job_keywords(job_text, job_title)
    forms = sorted({f for k in kws if k["kind"] == "hard" and not k["boilerplate_only"] for f in (k.get("jd_forms") or [k["skill"]])}
                   | set((agent or {}).get("keywords") or []), key=len, reverse=True)
    # v3 resume agent: records ranked against THIS posting over the whole library (not the role family's top 7)
    ag_bullet = (agent or {}).get("bullet_bonus") or {}
    ag_record = (agent or {}).get("record_bonus") or {}
    recs = record_index(profile)
    lay = {**LAYOUT.get(fam, LAYOUT["swe"]), **((agent or {}).get("caps") or {})}
    draft = {"experience": [], "projects": []}
    exp_src = [r for r in (agent or {}).get("experience_order") or [] if r in recs] or plan["experience_order"]
    exp_ids = [rid for rid in exp_src if not _LEADER.search(recs[rid].get("title") or "")]
    n_proj = (agent or {}).get("n_proj") or n_proj
    proj_src = [r for r in (agent or {}).get("project_order") or [] if r in recs][:n_proj] or plan["project_order"]
    for group, ids, n in (("experience", exp_ids, n_exp), ("projects", proj_src, n_proj)):
        scored_recs = []
        for rid in ids:
            r = recs[rid]
            full_time = r.get("employment_type") == "full-time"
            cap = (lay["lead_cap"] if full_time else lay["exp_cap"]) if group == "experience" else lay["proj_cap"]
            cands = [{"text": v["text"], "source_ids": v["source_ids"], "variant": True} for v in plan["variants"].get(rid, [])]
            cands += [{"text": b["text"], "source_ids": [b["id"]], "variant": False,
                       "declared": [b["story_part"]] if b.get("story_part") else []} for b in r["bullets"] if rf.bullet_usable(b)]
            for c in cands:
                c["score"] = (2.0 * _kw_hits(c["text"], forms) + (6.0 if c["variant"] else 0) + (0.3 if re.search(r"\d", c["text"]) else 0)
                              + _style_bonus(c["text"], lay["style"]) + max([ag_bullet.get(i, 0.0) for i in c["source_ids"]] or [0.0])
                              + bp.bullet_bonus(c["text"])      # owner's rule: problem / built / challenge / result / role
                              + (3.0 if c.get("declared") else 0.0))   # the owner's own answer to a story question
                c["covers"] = bp.covers(c["text"], c.get("declared"))
            cands.sort(key=lambda c: -c["score"])
            chosen, used = [], set()

            def _fits(c):
                return not (used & set(c["source_ids"])) and not any(bp.same_fact(c["text"], x["text"]) for x in chosen)

            # 1. the entry must tell the whole story (live test 2026-11-26: the most job-relevant bullets won and the
            #    'problem' bullet was dropped, so no resume reached 5/5): pick the bullet that answers the most missing parts
            for _ in range(3):
                have = set().union(*[x["covers"] for x in chosen]) if chosen else set()
                need = [k for k in ("problem", "result", "challenge", "built") if k not in have]
                if not need or len(chosen) >= cap:
                    break
                pick = max((c for c in cands if _fits(c) and set(need) & c["covers"]),     # the problem is the part
                           key=lambda c: (sum(_PART_W[k] for k in set(need) & c["covers"]), c["score"]), default=None)  # most often lost
                if pick is None:
                    break
                chosen.append(pick)
                used |= set(pick["source_ids"])
            # 2. then the most relevant remaining bullets; a bullet repeating a fact already on the entry is skipped
            for c in cands:
                if len(chosen) >= cap:
                    break
                if _fits(c):
                    chosen.append(c)
                    used |= set(c["source_ids"])
            chosen.sort(key=lambda c: -c["score"])
            for c in chosen:                       # the only bullet answering a part is kept longest when the page is full
                others = set().union(*[x["covers"] for x in chosen if x is not c]) if len(chosen) > 1 else set()
                c["critical"] = bool((c["covers"] - others) & {"problem", "result", "challenge"})
            chosen = [{"text": c["text"], "source_ids": c["source_ids"], "score": c["score"], "critical": c["critical"],
                       "declared": c.get("declared") or []} for c in chosen]
            if chosen:
                rec_text = " ".join([r.get("name") or "", r.get("subtitle") or "", " ".join(r.get("tech") or [])] + [b["text"] for b in r["bullets"]])
                scored_recs.append((3.0 * _kw_hits(rec_text, forms) + sum(_kw_hits(c["text"], forms) for c in chosen)
                                    + sum(c["score"] for c in chosen[:2]) / 4 + ag_record.get(rid, 0.0), rid, chosen))
        keep = scored_recs if group == "experience" else sorted(scored_recs, key=lambda x: -x[0])
        for i, (_, rid, chosen) in enumerate(keep[:n]):
            if group == "experience":
                base, step, first, mins = [lay["exp_base"], lay["exp_base"] - 10, lay["exp_base"] - 35, lay["exp_base"] - 45,
                                           lay["exp_base"] - 55][min(i, 4)], 6, (30 if i < 2 else 10), (lay["exp_min"] if i == 0 else 1 if i == 1 else 0)
            else:
                base, step, first, mins = lay["proj_base"] - 6 * i, 9, (25 if i < lay["strong_projects"] + 2 else 5), \
                    (lay["proj_min"] if i < lay["strong_projects"] else 0)        # several relevant projects beat a 5th bullet
            bl = [{"text": c["text"], "source_ids": c["source_ids"], "declared": c["declared"],
                   "p": round(max(base - step * j + (first if j == 0 else 0) + c["score"] + 25, base + 20) if c["critical"] and j
                             else base - step * j + (first if j == 0 else 0) + c["score"], 2)}
                  for j, c in enumerate(chosen)]
            draft[group].append({"id": rid, "bullets": bl, "min": min(mins, len(bl))})
    def _end(rid):
        r = recs[rid]
        return (str(r.get("end") or "9999-99"), str(r.get("start") or ""))
    draft["experience"].sort(key=lambda e: _end(e["id"]), reverse=True)      # most recent role first, as recruiters expect
    all_sk, gaps = skills_section(kws, evidence, profile, limit=80)
    all_sk = [s for s in all_sk if rf._skill_line_ok(s, fam)]
    from jarvis.resume.builder import _ev_name
    ev_low = {k.lower(): k for k in evidence}
    jd_names = {k["skill"].lower() for k in kws if k["kind"] == "hard"}
    skills = [s for s in all_sk if s.lower() in jd_names and s.lower() not in _GENERIC_SKILLS]   # 1. the job's own proven skills
    for k in kws:                                                     #    (even ones this family's filter would skip)
        nm = _ev_name(k["skill"], ev_low) if k["kind"] == "hard" and not k.get("boilerplate_only") and k.get("tier") != "mined" else None
        if nm and nm.lower() not in {x.lower() for x in skills} and nm.lower() not in _GENERIC_SKILLS:
            skills.append(nm if nm in evidence else k["skill"])
    soft = []                                                         # soft skills the posting asks for AND the records show
    for k in kws:
        nm = _ev_name(k["skill"], ev_low) if k["kind"] == "soft" else None
        if nm and nm.lower() not in {x.lower() for x in soft}:
            soft.append(k["skill"][0].upper() + k["skill"][1:])
    langs = [s for s in all_sk if s.lower() in _LANGS]
    for s in langs:                                                   # programming languages the records show, always
        if not any(rf._same_skill(s, x) for x in skills):
            skills.append(s)
    for s in plan["surface_skills"] + all_sk:                         # 2. what this role family asks for, 3. the rest
        if len(skills) >= 30:
            break
        if rf._skill_line_ok(s, fam) and not any(rf._same_skill(s, x) for x in skills) and s.lower() not in _GENERIC_SKILLS:
            skills.append(s)
    out_sk, seen_sk = [], set()
    for s in rf.skills_line(skills[:30]):
        k = re.sub(r"\s*\(.*\)$", "", s).lower()
        ab = (re.search(r"\((.*)\)$", s) or [None, ""])[1].lower()
        if k in seen_sk or (ab and ab in seen_sk):
            continue
        seen_sk |= {k, ab} - {""}
        out_sk.append(_jd_spelling(s.replace("Computer vision (CV)", "Computer vision"), kws))
    if "C/C++" in out_sk and "C++" in out_sk:                       # 'C++' and 'C/C++' would list C++ twice
        out_sk[out_sk.index("C/C++")] = "C"
    skills = out_sk
    title = display_title(job_title) or rf.FAMILIES[fam]["label"]
    if rf.family_of(job_title) is None:
        # out-of-scope posting (e.g. ASIC, optics, aerodynamics): never put a role the records do not support in the
        # header or summary - use the candidate's own role family instead of copying the posting's title
        title = rf.FAMILIES[fam]["label"] + (" Intern" if re.search(r"\bintern|placement|co-?op", job_title or "", re.I) else "")
    tagline = f"{title} | {TAGLINE_FOCUS[fam]}"
    top = [(e["bullets"][0]["text"], _where(g, e, profile)) for g in ("experience", "projects")
           for e in sorted(draft[g], key=lambda e: -e["bullets"][0]["p"])[:1]]
    if (agent or {}).get("summary_clauses"):    # the agent's most relevant verified bullets for THIS job, not family boilerplate
        summary = build_summary("__agent__", title, profile, evidence, skills,
                                [k["skill"] for k in kws if k["kind"] == "hard" and not k["boilerplate_only"]], fallback=agent["summary_clauses"])
    else:
        summary = build_summary(fam, title, profile, evidence, skills, [k["skill"] for k in kws if k["kind"] == "hard" and not k["boilerplate_only"]],
                                fallback=top)
    report = verify_document(draft, profile, evidence)
    if summary and not summary_ok(summary, "__agent__" if (agent or {}).get("summary_clauses") else fam, profile, evidence, title):
        sents = re.split(r"(?<=\.)\s+(?=[A-Z])", summary.strip())
        summary = sents[0] if summary_ok(sents[0], fam, profile, evidence, title) else ""   # never ship an unverified line
    bold = [k["skill"] for k in kws if k["kind"] == "hard"][:15]
    return {"family": fam, "title": title, "tagline": tagline, "summary": summary,
            "doc": {**draft, "section_order": LAYOUT.get(fam, LAYOUT["swe"])["order"], "skills": skills, "soft_skills": soft[:8], "skills_heading": rf.FAMILIES[fam]["skills_heading"].title(), "bold_terms": bold,
                    "leadership": _leadership(profile, {e["id"] for e in draft["experience"]}), "extras": _extras(profile)},
            "gate": {"ok": report["ok"], "blocks": report["blocks"], "reviews": report["reviews"], "checked": report["checked_bullets"]},
            "gaps": [g for g in gaps if g["required"] and g.get("kind") == "hard" and not _not_a_gap(g, profile)][:12]}


def compose_docx(job_text: str, job_title: str, company: str, profile: dict, out_dir: Path, style: dict | None = None,
                 composed: dict | None = None, **kw) -> dict:
    """composed: a compose() result already tailored by the resume agent (tailor.py); otherwise compose here."""
    from jarvis.resume.docx_render import render_docx
    c = composed or compose(job_text, job_title, profile, **kw)
    if not c["gate"]["ok"]:
        return {**c, "path": None, "error": "fabrication gate failed - not rendered"}
    ct = profile.get("contact", {})
    name = (ct.get("full_name") or ct.get("name") or "Resume").replace(" ", "_")
    safe = re.sub(r"[^A-Za-z0-9]+", "_", f"{company}_{c['title']}").strip("_")[:80]
    path, n = Path(out_dir) / f"{name}_{safe}.docx", 2
    while path.exists():                 # two openings with the same title (different cities) keep both files
        path, n = Path(out_dir) / f"{name}_{safe}_{n}.docx", n + 1
    from jarvis.resume.docx_render import DEFAULT_STYLE
    style = {**DEFAULT_STYLE, **{k: style[k] for k in ("page", "colors", "sizes_pt", "header") if k in (style or {})}}
    out = render_docx(c["doc"], profile, path, c["tagline"], c["summary"], style=style)
    score = score_report(path, job_text, job_title, company, profile, c, out, kw.get("evidence"))
    return {**c, **out, **score}


def page_entries(c: dict, profile: dict, rendered: dict | None = None) -> list[dict]:
    """Experience / project entries as they appear on the rendered page (dropped bullets excluded) for the five-part
    check: [{id, name, bullets: [text], role}]. Leadership-type records are scored elsewhere."""
    recs = record_index(profile)
    dropped = {(d.get("text") if isinstance(d, dict) else str(d)).strip().lower() for d in (rendered or {}).get("dropped_bullets") or []}
    out = []
    for g in ("experience", "projects"):
        for e in c.get("doc", {}).get(g, []):
            r = recs.get(e.get("id"), {})
            on = [b for b in e.get("bullets", []) if (b.get("text") or "").strip().lower() not in dropped]
            bl = [b["text"] for b in on]
            story = {x["id"]: x.get("story_part") for x in r.get("bullets", []) if x.get("story_part")}
            declared = sorted({p for b in on for p in (b.get("declared") or [])} | {story[i] for b in on for i in b.get("source_ids") or [] if i in story})
            if bl and not _LEADER.search(r.get("title") or ""):
                out.append({"id": e.get("id"), "name": r.get("name") or r.get("short_org") or r.get("organization") or e.get("id"),
                            "bullets": bl, "role": r.get("role") or ("Solo project" if r.get("ownership") == "personal" else None),
                            "declared": declared})
    return out


def score_report(path: Path, job_text: str, job_title: str, company: str, profile: dict, c: dict, out: dict,
                 evidence: dict | None = None) -> dict:
    """Agent 4 checker on the file exactly as rendered (what an ATS parser reads), saved next to the resume as
    <resume>_score_report.docx. Every resume gets one."""
    from docx import Document
    from docx.shared import Pt
    from jarvis.resume.checker import ATS_MIN, check
    from jarvis.resume.docx_render import docx_text
    text = docx_text(Path(path))
    r = check(text, job_text, job_title, profile, evidence=evidence, entries=page_entries(c, profile, out))
    try:
        from jarvis.resume.fit_model import predict_fit
        fit = predict_fit(text, job_text, job_title)
    except Exception:  # noqa: BLE001 - advisory only
        fit = None
    rep = Document()
    st = rep.styles["Normal"]
    st.font.name, st.font.size = "Arial", Pt(10)
    rep.add_heading(f"Score report - {company}: {job_title}", level=1)
    rep.add_paragraph(f"Resume file: {Path(path).name}")
    rows = [("ATS keyword match (Kairo, boilerplate ignored)", f"{r['ats_match']} / 100 (target {ATS_MIN}+)"),
            ("Jobscan-style estimate", f"{r['jobscan_estimate']} / 100"),
            ("Kairo quality score (deterministic)", f"{r['quality_deterministic']} / 100"),
            ("Fabrication gate", "passed - every bullet traced to your verified records" if c["gate"]["ok"] else "FAILED"),
            ("Role framing", f"{c['family']} | tagline: {c['tagline']}"),
            ("Page fill", f"{round(100 * out.get('fill', 0))}% of one page")]
    if isinstance(fit, dict) and fit.get("fit_score") is not None:
        rows.append(("Fit model (advisory)", f"{fit['label']} ({fit['fit_score']} / 100)"))
    fp = r.get("five_part") or {}
    if fp.get("entries"):
        rows.append(("Five-point story (problem, built, challenge, result, role)",
                     f"average {fp['avg']} / 5 · lowest {fp['min']} / 5 · {'ready' if fp['ok'] else 'NOT READY - an entry scores below ' + str(fp['min_required'])}"))
    rep.add_heading("Scores", level=2)
    for k, v in rows:
        p = rep.add_paragraph(style="List Bullet")
        p.add_run(f"{k}: ").bold = True
        p.add_run(str(v))
    if fp.get("entries"):
        rep.add_heading("Five-point story check, per entry", level=2)
        for e in fp["entries"]:
            p = rep.add_paragraph(style="List Bullet")
            p.add_run(f"{e['name']}: {e['score']} / 5").bold = True
            p.add_run("  " + " · ".join(f"{k} {'yes' if v else 'MISSING'}" for k, v in e["parts"].items()))
    t = c.get("tailoring") or {}
    rep.add_heading("Tailored for this job by the resume agent", level=2)
    if t.get("changes"):
        rep.add_paragraph(f"{t['changed']} of {t['tried']} bullets were reworded for this posting and passed the fabrication gate"
                          + (" and a fact-check by a different model family" if t.get("judge") else "") + f" ({t.get('model', 'LLM')}).")
        for ch in t["changes"][:12]:
            p = rep.add_paragraph(style="List Bullet")
            p.add_run("Before: ").bold = True
            p.add_run(ch["before"])
            p.add_run(f"  After ({ch['by']}): " if ch.get("by") else "  After: ").bold = True
            p.add_run(ch["after"])
    else:
        rep.add_paragraph(t.get("note") or "Selection and order were tailored to the role family and job keywords; wording kept as verified.")
    rep.add_heading("Strong sections", level=2)
    rep.add_paragraph(", ".join(r["strong_sections"]) or "-")
    rep.add_heading("Weak sections", level=2)
    rep.add_paragraph(", ".join(r["weak_sections"]) or "-")
    rep.add_heading("How to improve (only where true)", level=2)
    for f in r["fixes"][:10] or [{"section": "-", "fix": "No fixes suggested."}]:
        p = rep.add_paragraph(style="List Bullet")
        p.add_run(f"{f['section']}: ").bold = True
        p.add_run(f["fix"])
    miss = r.get("missing_keywords_not_in_profile") or []
    rep.add_heading("Job keywords your records do not prove (add only if true)", level=2)
    rep.add_paragraph(", ".join(miss[:20]) if miss else "None.")
    if out.get("dropped_bullets"):
        rep.add_heading("Verified content left out to keep one page", level=2)
        for t in out["dropped_bullets"][:12]:
            rep.add_paragraph(t + "...", style="List Bullet")
    rpath = Path(path).with_name(Path(path).stem + "_score_report.docx")
    rep.save(str(rpath))
    return {"report_path": str(rpath), "ats_match": r["ats_match"], "jobscan_estimate": r["jobscan_estimate"],
            "quality": r["quality_deterministic"], "fixes": r["fixes"][:5], "five_part": r.get("five_part")}
