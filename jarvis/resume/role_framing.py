"""Role framing: how the SAME verified facts should be presented for different job families.

Three parts, all inspectable:
  1. family_of(title)         - maps a job title to one of the role families below (rules, tested on real titles).
  2. learned weights          - training/role_framing/train.py counts, on real postings of each family (train split only),
                                how often each skill appears and how much more often than in other families (lift).
                                Stored in jarvis/resume/role_weights.json. Nothing about the candidate is in that file.
  3. framing plan             - for one family + one profile: which records lead, which bullets to use, which evidenced
                                skills to surface first, and the family's writing angle. The Builder passes the plan to the
                                LLM as guidance; the zero-fabrication gate (verify.py) still checks every bullet, so a
                                framing can change ORDER and EMPHASIS, never facts.
Hand-written role variants (private/role_variants.json) are few-shot examples of the same source bullets written for
each family; every variant must pass verify.verify_document (tests/test_role_framing_offline.py checks this)."""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent

FAMILIES = {
    "fde": {"label": "Forward Deployed Engineer",
            "angle": "Customer-facing delivery: working on site with users, turning requirements into shipped software, "
                     "integration with existing systems, staged releases, plus hands-on engineering proof.",
            "skills_heading": "TECHNICAL AND CUSTOMER DELIVERY SKILLS"},
    "ai": {"label": "AI / ML Engineer",
           "angle": "Building and evaluating LLM and ML systems: agents, RAG, tool calling, model routing, evaluation "
                    "metrics, guardrails and deployment.",
           "skills_heading": "TECHNICAL SKILLS"},
    "data_eng": {"label": "Data Engineer",
                 "angle": "Moving and cleaning data reliably: ingestion, parsing, de-duplication, validation, "
                          "reconciliation against a system of record, indexing, storage and data access control.",
                 "skills_heading": "TECHNICAL SKILLS"},
    "data_science": {"label": "Data Scientist",
                     "angle": "Modelling and measurement: features, model comparison, labelled evaluation sets, precision / "
                              "recall, experiment iteration and clear reporting of results and limits.",
                     "skills_heading": "TECHNICAL SKILLS"},
    "quant": {"label": "Quantitative / Trading",
              "angle": "Quantitative rigour and correct code: Python, statistics and model evaluation, deterministic "
                       "calculations, testing and careful handling of numbers.",
              "skills_heading": "TECHNICAL SKILLS"},
    "fullstack": {"label": "Full-Stack / Front-End",
                  "angle": "End-to-end product features: UI, API, database, authentication and access control, streaming "
                           "and mobile clients.",
                  "skills_heading": "TECHNICAL SKILLS"},
    "swe": {"label": "Software Engineer",
            "angle": "Backend and systems engineering: services and APIs, correctness, security, testing, reliability "
                     "and deployment.",
            "skills_heading": "TECHNICAL SKILLS"},
}

_EXCLUDE = re.compile(r"\b(manager|director|head of|vp|vice president|sales|recruit\w*|account executive|marketing|"
                      r"principal|staff|lead|senior|sr\.?|architect|hardware|mechanical|electrical|civil|nurse|assistant|administrator|"
                      r"cooling|facilit\w*|hvac|field service|optical)\b", re.I)
_RULES = [  # order matters: the first match wins
    ("fde", r"forward[- ]deployed|deployment strategist|solutions? engineer|customer engineer|implementation engineer"),
    ("quant", r"\bquant(?!um)\w*|\btrad(er|ing)\b(?!.*card)"),
    ("data_eng", r"data engineer|analytics engineer|\betl\b|data (platform|infrastructure) engineer"),
    ("ai", r"\b(ai|ml|llm|genai|nlp|mlops|computer vision)\b[\w /&-]{0,25}(engineer|developer)|machine learning engineer|"
           r"applied ai|ai/ml|agentic|\b(ai|ml|machine learning|multi-agent)\b[\w /&-]{0,25}research (assistant|intern)"),
    ("data_science", r"data scien\w*|applied scientist|machine learning scientist|decision scientist"),
    ("fullstack", r"full[- ]?stack|front[- ]?end|\bweb (developer|engineer)|\bui engineer"),
    ("swe", r"software (engineer|developer|development engineer)|back[- ]?end|\bsde\b|platform engineer"),
]


def family_of(title: str) -> str | None:
    """Role family of a job title, or None when the title is out of scope or too senior to learn from."""
    t = (title or "").strip()
    if not t or _EXCLUDE.search(t) and not re.search(r"\bintern|research assistant", t, re.I):
        return None
    for fam, pat in _RULES:
        if re.search(pat, t, re.I):
            return fam
    return None


def load_weights(path: Path | None = None) -> dict:
    p = path or HERE / "role_weights.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _record_skills(r: dict) -> set[str]:
    from jarvis.analysis.keywords import _scan
    from jarvis.resume.verify import record_text
    return set(_scan(record_text(r)))


def _bullet_skills(text: str) -> set[str]:
    from jarvis.analysis.keywords import _scan
    return set(_scan(text))


_CAVEAT = re.compile(r"not (a |an )?[\w-]+ ?(wide )?measured|is not established|not claimed|described under|early stage|"
                     r"\bexploring\b|\bplanning\b|\bconsidering\b", re.I)


def bullet_usable(b: dict) -> bool:
    """Source bullets that may appear on a resume: completed, not superseded by a user correction, and not an internal
    caveat note ('... not a campus-wide measured rate', 'described under Current work')."""
    return b.get("status", "completed") == "completed" and b.get("resume_ok", True) and ".wip." not in b.get("id", "") \
        and not _CAVEAT.search(b.get("text", ""))


_DELIVERY = {"stakeholder management", "customer-facing", "presentations", "requirements gathering", "consulting"}


def _skill_line_ok(skill: str, family: str = "") -> bool:
    """Only concrete hard skills go in a skills line - no soft skills, no generic nouns ('Workflow', 'Research').
    Customer-delivery skills are kept only for FDE resumes, where they are part of the job."""
    if skill.lower() in _DELIVERY:
        return family == "fde"
    if skill.lower() in {"cybersecurity", "github", "user interfaces", "unit testing"}:
        return False
    from jarvis.analysis.keywords import BY_NAME
    from jarvis.resume.builder import FILLER_SKIP
    sk = BY_NAME.get(skill)
    return sk is not None and sk.kind == "hard" and skill.lower() not in {x.lower() for x in FILLER_SKIP} and skill.lower() not in {
        "artificial intelligence", "research", "computer science", "computer engineering", "programming", "security",
        "networking", "automation", "evaluation", "prototyping", "excel", "integrations", "workflow", "databases",
        "data science", "agents", "ai solutions", "algorithms", "software engineering", "software development"}


def _same_skill(a: str, b: str) -> bool:
    from jarvis.analysis.skills_dictionary import ABBREVIATIONS
    pairs = {(k.lower(), v.lower()) for k, v in ABBREVIATIONS.items()}
    a, b = a.lower(), b.lower()
    return a == b or (a, b) in pairs or (b, a) in pairs or a.rstrip("s") == b.rstrip("s")


def _w(weights: dict, fam: str, skill: str) -> float:
    return weights.get(fam, {}).get("skills", {}).get(skill, {}).get("score", 0.0)


def plan(family: str, profile: dict, evidence: dict | None = None, weights: dict | None = None,
         variants: dict | None = None, max_projects: int = 4) -> dict:
    """Framing plan for one family: record order, bullet order within each record, skills to surface first."""
    from jarvis.resume.verify import record_index
    weights = weights if weights is not None else load_weights()
    variants = variants or {}
    fam = family if family in FAMILIES else "swe"
    if variants.get("_all"):            # five-part rewrites written for every role family (owner-approved)
        merged = {rid: list(v) for rid, v in variants.get(fam, {}).items()}
        for rid, vs in variants["_all"].items():
            merged.setdefault(rid, []).extend(v for v in vs if v not in merged[rid])
        variants = {**variants, fam: merged}
    recs = record_index(profile)
    scored = []
    for group in ("experience", "projects"):
        for r in profile.get(group, []):
            if r.get("visibility", "resume_ok") != "resume_ok" or r.get("status") not in ("completed", "in_progress") \
                    or not r.get("bullets"):
                continue
            s = sum(_w(weights, fam, k) for k in _record_skills(r))
            s += 2.0 * len(variants.get(fam, {}).get(r["id"], []))      # hand-written variants signal relevance
            scored.append((group, s, r["id"]))
    exp = [rid for g, s, rid in sorted(scored, key=lambda x: -x[1]) if g == "experience"]
    proj = [rid for g, s, rid in sorted(scored, key=lambda x: -x[1]) if g == "projects"][:max_projects]
    bullets = {}
    for rid in exp + proj:
        r = recs[rid]
        ranked = sorted((b for b in r["bullets"] if bullet_usable(b)),
                        key=lambda b: -(sum(_w(weights, fam, k) for k in _bullet_skills(b["text"]))
                                        + (0.3 if re.search(r"\d", b["text"]) else 0.0)))   # measurable results
        bullets[rid] = [b["id"] for b in ranked]
    ev = evidence or {}
    fam_sk = weights.get(fam, {}).get("skills", {})
    surface = []
    for k in sorted((k for k in ev if k in fam_sk), key=lambda k: -fam_sk[k]["score"]):
        if _skill_line_ok(k, fam) and not any(_same_skill(k, s) for s in surface):
            surface.append(k)
    return {"family": fam, "label": FAMILIES[fam]["label"], "angle": FAMILIES[fam]["angle"],
            "skills_heading": FAMILIES[fam]["skills_heading"], "experience_order": exp, "project_order": proj,
            "bullet_order": bullets, "surface_skills": surface[:24], "variants": variants.get(fam, {})}


def skills_line(skills: list[str]) -> list[str]:
    """Write each skill once, with its common short/long form in brackets so both ATS spellings match
    ('Large language models (LLMs)')."""
    from jarvis.analysis.skills_dictionary import ABBREVIATIONS
    long_to_short = {v.lower(): k for k, v in ABBREVIATIONS.items()}
    out = []
    for k in skills:
        short = ABBREVIATIONS.get(k) and k or long_to_short.get(k.lower())
        if k in ABBREVIATIONS:
            out.append(f"{ABBREVIATIONS[k]} ({k})" if len(k) < len(ABBREVIATIONS[k]) else k)
        elif short and short.lower() != k.lower():
            out.append(f"{k} ({short})")
        else:
            out.append(k)
    return out


def guidance(plan_: dict, limit: int = 12) -> list[str]:
    """Short notes for the Builder prompt (it still has to cite sources and pass the gate)."""
    out = [f"Target role family: {plan_['label']}. Angle: {plan_['angle']}",
           "Lead with these records in this order: " + ", ".join(plan_["experience_order"] + plan_["project_order"]),
           "Skills this family's postings ask for that the candidate can prove: " + ", ".join(plan_["surface_skills"][:15])]
    for rid, vs in list(plan_["variants"].items())[:limit]:
        for v in vs[:1]:
            out.append(f"Example framing for {rid} (sources {', '.join(v['source_ids'])}): {v['text']}")
    return out
