"""Agent 4, part 2: Jarvis quality score (deterministic part; target >= 93 together with the LLM checkers).

What Jobscan does not check, and what the calibration showed matters:
- truthfulness against the verified profile (hard cap when a claim is unsupported or forbidden),
- keyword stuffing (pair 08 gained +19 on Jobscan by stuffing - here it LOSES points),
- bullet quality (action verb, length, measurable results; pair 04 'Responsible for ...' scores low),
- honest keyword relevance across ALL job keywords, including ones Jobscan's dictionary misses,
- ATS hygiene learned from the reports (exact title, spelled-out degree, headings, date format, summary).

Component weights (sum 100): relevance 30, bullets 20, hygiene 15, structure 10, truth 15, stuffing 10.
The dual LLM checkers add their rubric on top (checker.py); final = 0.7 * this + 0.3 * LLM mean.
"""
from __future__ import annotations

import html
import json
import math
import re
from pathlib import Path

from jarvis.analysis.keywords import _scan, extract_job_keywords, match_resume
from jarvis.resume.ats_score import features as ats_features, resume_sections
from jarvis.resume.factcheck import _TERM, _SAFE_TERMS, numbers_in

ACTION_VERBS = set("""achieved added analyzed architected audited authored automated built co-developed coordinated collaborated
combined compared connected contributed created debugged defined delivered deployed designed developed documented earned
enforced engineered established evaluated executed extended guided identified implemented improved integrated introduced
investigated labeled launched led maintained managed mapped mentored migrated modeled optimized organized partnered performed
prepared presented prevented processed produced protected prototyped reduced refactored researched resolved reviewed scaled
scoped secured shipped simplified streamlined supported taught tested trained transformed translated validated verified wrote
audit review building extending designing developing leading""".split())
# + verbs mined from 2,484 real and 4,817 structured public resumes (training/public/mine_bullet_style.py)
_STYLE = Path(__file__).with_name("bullet_style.json")
if _STYLE.exists():
    _st = json.loads(_STYLE.read_text(encoding="utf-8"))
    ACTION_VERBS = (ACTION_VERBS | set(_st["action_verbs_mined"])) - set(_st.get("weak_verbs", []))
WEAK_OPENERS = re.compile(r"^(responsible for|worked on|helped|assisted with|involved in|participated in|duties included)\b", re.I)
_NUM = re.compile(r"\b\d[\d,.]*\s*(\+|%)?|\b(two|three|four|five|six|seven|eight|nine|ten|top\s+\d+)\b", re.I)


def load_profile(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def profile_corpus(profile: dict) -> str:
    parts = []
    for group in ("education", "experience", "projects", "leadership", "publications"):
        for r in profile.get(group, []):
            parts.append(json.dumps({k: v for k, v in r.items() if k not in ("verification", "visibility")}, ensure_ascii=False))
    parts.append(json.dumps(profile.get("skills", {}), ensure_ascii=False))
    parts += [c["text"] for c in profile.get("certifications", [])] + [r["text"] for r in profile.get("recognition", [])]
    parts.append(json.dumps(profile.get("contact", {})))
    return "\n".join(parts)


def bullets_of(resume: str) -> list[str]:
    return [l.strip()[1:].strip() for l in resume.splitlines() if l.strip().startswith(("-", "•", "*"))]


def stuffing_findings(resume: str, corpus: str) -> list[dict]:
    """Stuffing lives in skills/keyword lists, so only those lines are checked here; bullets are
    covered by the truth check. Each skill once is enough (ATS tips say repetition never helps)."""
    out = []
    low_corpus = corpus.lower()
    secs = resume_sections(resume)
    list_text = "\n".join(v for k, v in secs.items() if "SKILL" in k)
    # "Software Engineering: Automation" - the group label is a heading, not a claimed skill
    list_text = "\n".join(l.split(":", 1)[1] if ":" in l and len(l.split(":", 1)[0]) <= 40 else l for l in list_text.splitlines())
    for line in resume.splitlines():
        if re.match(r"^\s*(keywords?|tags|skills keywords|additional keywords)\s*:", line, re.I):
            out.append({"kind": "keyword_block", "line": line[:120]})
            list_text += "\n" + line
    found = _scan(list_text)
    for name, rec in found.items():
        if rec["count"] >= 4:
            out.append({"kind": "repetition", "skill": name, "count": rec["count"]})
        if not any(f.lower() in low_corpus or f.lower().rstrip("s") in low_corpus for f in [name, *rec["forms"]]):
            out.append({"kind": "unsupported_skill", "skill": name})
    lines = [l.strip() for l in resume.splitlines() if l.strip()]
    if len(set(lines)) < len(lines) - 1:
        out.append({"kind": "duplicate_lines", "count": len(lines) - len(set(lines))})
    return out


_SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|director|manager|head|vp|vice president|chief|cto|ceo|cfo|founder|co-founder|partner)\b", re.I)
_YEAR = re.compile(r"\b(19|20)\d{2}\b")
_CLAIM = re.compile(r"\b(award(?:ed)?|prize|medal|nobel|turing|invent(?:ed|or)?|patent(?:ed|s)?|won|winner|ranked|placing|placed|"
                    r"finalist|fellowship|scholarship|hackathon|recogni[sz]ed|honou?r(?:ed|s)?)\b", re.I)
_STRONG = ("invent", "patent", "nobel", "turing")
_EMPLOYER_AT = re.compile(r"\b(?:at|for|joined)\s+((?:[A-Z][\w&.'-]*)(?:(?:,\s*|\s+and\s+|\s+&\s+|\s+)[A-Z][\w&.'-]*)*)")
_BIG = ("Google", "Meta", "Facebook", "Apple", "Amazon", "Microsoft", "OpenAI", "Anthropic", "Netflix", "NVIDIA", "Tesla",
        "IBM", "Oracle", "Salesforce", "Uber", "Airbnb", "DeepMind", "SpaceX", "Goldman Sachs", "Jane Street", "Citadel")
_PROPER = re.compile(r"(?<![\w.])[A-Z][a-zA-Z&'-]+")
_STOP_PROPER = {"The", "A", "An", "And", "Of", "In", "On", "At", "For", "With", "To", "By", "Top", "Award", "Awards", "Prize", "Team",
                "Won", "Winner", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Sept", "Oct", "Nov", "Dec",
                "Present", "Remote", "Ranked", "Placed", "Placing", "Received", "Earned", "Invented", "Named", "Selected", "Best"}


def _norm_text(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\u2010-\u2015]", "-", html.unescape(t))).lower()


def _known_roles(profile: dict) -> list[tuple[str, str]]:
    """(organization, title) pairs the master data lists for work experience and leadership roles."""
    out = []
    for group in ("experience", "leadership"):
        for r in profile.get(group, []) or []:
            org = r.get("organization") or r.get("company") or r.get("org") or ""
            out.append((_norm_text(org), _norm_text(r.get("title") or r.get("role") or "")))
    return [(o, t) for o, t in out if o]


def _org_in(line: str, orgs: list[str]) -> str | None:
    low = _norm_text(line)
    for o in orgs:
        core = re.sub(r"\s*\(.*?\)", "", o).strip()
        if o in low or (core and core in low):
            return o
    return None


def identity_findings(resume: str, corpus: str, profile: dict | None) -> list[dict]:
    """Employers, job titles and achievement claims the master data does not contain. Numbers and skills are checked
    by truth_findings; this catches e.g. 'Senior Staff Engineer, Google (led 400 engineers)' or an invented award."""
    if not profile:
        return []
    from jarvis.resume.ats_score import experience_text
    out, low = [], _norm_text(corpus)
    roles = _known_roles(profile)
    orgs = [o for o, _ in roles]
    titles = {o: t for o, t in roles}
    src_nums = numbers_in(corpus)
    known_ok = set()
    prev = ""
    for line in experience_text(resume).splitlines():
        s = line.strip()
        if not s or s.startswith(("-", "\u2022", "*")) or not _YEAR.search(s):
            prev = s or prev
            continue                                                     # role headings carry dates
        org = _org_in(s, orgs)
        if org is None:                                                  # heading shows only the title, or the
            ls = _norm_text(s)                                           # employer sits on the line above it
            org = next((o for o, t in roles if len(t) >= 6 and t in ls), None) or _org_in(prev, orgs)
        prev = s
        if org is not None:
            known_ok.add(s[:140])
        if roles and org is None:
            out.append({"kind": "unsupported_employer", "bullet": s[:140],
                        "why": "employer not in the candidate's master data"})
            continue
        head = re.split(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|\b(?:19|20)\d{2}\b", s, flags=re.I)[0]
        known_title = titles.get(org, "")
        extra = {m.group(1).lower() for m in _SENIOR.finditer(head)} - {m.group(1).lower() for m in _SENIOR.finditer(known_title)}
        if extra:
            out.append({"kind": "unsupported_title", "bullet": s[:140],
                        "why": f"title seniority '{', '.join(sorted(extra))}' not in the master data"})
        for n in numbers_in(re.sub(_YEAR, " ", head)):
            if n not in src_nums:
                out.append({"kind": "unsupported_number", "bullet": s[:140], "value": n})
    body = "\n".join([v for k, v in resume_sections(resume).items() if k not in ("HEADER",) and "SKILL" not in k]
                     + bullets_of(resume))                               # bullets anywhere, even under SKILLS
    exp = experience_text(resume)
    flagged = {o["bullet"] for o in out} | known_ok
    for line in body.splitlines():
        s = line.strip().lstrip("-\u2022* ").strip()
        if not s or s[:140] in flagged:
            continue
        if _CLAIM.search(s):
            strong = [w for w in _STRONG if w in s.lower() and w not in low]
            names = [w for w in _PROPER.findall(s)[1:] if w not in _STOP_PROPER and w.lower() not in low
                     and not re.fullmatch(r"[A-Z]{2}", w)]                    # state codes
            if strong or names:
                out.append({"kind": "unsupported_achievement", "bullet": s[:140],
                            "why": "achievement or award not in the master data (" + ", ".join((strong + names)[:4]) + ")"})
                continue
        named = []
        for m in _EMPLOYER_AT.finditer(s):
            named += [x for x in re.split(r",\s*|\s+and\s+|\s+&\s+", m.group(1)) if x]
        if s in exp or line.strip() in exp:
            named += [b for b in _BIG if re.search(rf"\b{re.escape(b)}\b", s)]
        bad = sorted({n for n in named if n.lower() not in low and n not in _STOP_PROPER})
        bad = [n for n in bad if any(n == b or n.startswith(b) for b in _BIG) or n.split()[0] not in _SAFE_TERMS]
        bad = [n for n in bad if n in _BIG or not re.match(r"^[A-Z][a-z]+$", n) or n in s.split(" at ")[-1]]
        if bad:
            out.append({"kind": "unsupported_employer", "bullet": s[:140],
                        "why": "organization not in the candidate's master data (" + ", ".join(bad[:4]) + ")"})
    return out


def truth_findings(resume: str, corpus: str, forbidden: list[dict], profile: dict | None = None) -> list[dict]:
    out = identity_findings(resume, corpus, profile)
    if profile:
        from jarvis.resume.contact import foreign_emails, resume_email
        for e in foreign_emails(resume, profile):            # only contact.resume_email may appear on a resume
            out.append({"kind": "forbidden_claim", "bullet": e, "why": f"email {e} is not the resume email ({resume_email(profile)})"})
    src_nums = numbers_in(corpus)
    low = corpus.lower()
    for b in bullets_of(resume):
        for rule in forbidden:
            if re.search(rule["pattern"], b, re.I):
                out.append({"kind": "forbidden_claim", "bullet": b[:140], "why": rule["why"]})
        for n in numbers_in(b):
            if n not in src_nums and not any(abs(n - (a + c)) < 1e-6 for a in src_nums for c in src_nums):
                out.append({"kind": "unsupported_number", "bullet": b[:140], "value": n})
        for term in set(_TERM.findall(b)):
            if term in _SAFE_TERMS or all(p.lower() in low for p in term.split("/")) or term.split("-")[0].lower() in low:
                continue
            out.append({"kind": "unsupported_term", "bullet": b[:140], "value": term})
    return out


def five_part_report(entries: list[dict]) -> dict:
    """Owner's rule (2026-11-23): every experience / project entry on the page answers problem, built, challenge,
    result and role. entries: [{id, name, bullets: [text], role?}]. Score 0-5 per entry; ok when every entry has >= 4."""
    from jarvis.resume.bullet_parts import PARTS, entry_report
    rows = []
    for e in entries or []:
        if not e.get("bullets"):
            continue
        rep = entry_report(e["bullets"], e.get("role"), e.get("declared"))
        rows.append({"id": e.get("id"), "name": e.get("name") or e.get("id"), "score": rep["score"], "parts": rep["parts"],
                     "missing": rep["missing"], "weak_bullets": rep["weak_bullets"]})
    avg = round(sum(r["score"] for r in rows) / len(rows), 2) if rows else None
    return {"entries": rows, "avg": avg, "min": min((r["score"] for r in rows), default=None), "of": len(PARTS),
            "ok": bool(rows) and all(r["score"] >= FIVE_PART_MIN for r in rows), "min_required": FIVE_PART_MIN}


FIVE_PART_MIN = 5          # owner 2026-11-23: every entry must answer all 5 questions (runner setting five_part_min)


def quality_score(resume: str, jd: str, title: str, profile: dict, evidence: dict | None = None,
                  entries: list[dict] | None = None) -> dict:
    """evidence: private/skill_evidence.json["evidence"]; when given it decides which gaps are honestly fillable.
    entries: the experience / project entries on the page (id, name, bullet texts) - turns on the five-part score."""
    corpus = profile_corpus(profile)
    forbidden = profile.get("forbidden_claims", [])
    kws = [k for k in extract_job_keywords(jd, title) if not k.get("boilerplate_only")]
    m = match_resume(resume, kws)
    corpus_found = _scan(corpus)

    # 1. relevance (30): coverage of job keywords the PROFILE can honestly support; gaps the profile
    #    cannot fill are reported, not punished twice.
    w = lambda k: (1 + math.log(k["jd_count"])) * (2 if k["required"] else 1) * (1 if k["kind"] == "hard" else 0.5)
    can_support = (lambda k: k["skill"] in evidence) if evidence is not None else (lambda k: k["skill"] in corpus_found)
    supportable = [k for k in m if can_support(k) or k["matched"]]
    rel = (sum(w(k) for k in supportable if k["matched"]) / sum(w(k) for k in supportable)) if supportable else 1.0
    all_cov = (sum(w(k) for k in m if k["matched"]) / sum(w(k) for k in m)) if m else 1.0
    relevance = 30 * (0.7 * rel + 0.3 * all_cov)

    # 2. bullets (20)
    bl = bullets_of(resume)
    if bl:
        verb_ok = sum(1 for b in bl if b.split()[0].lower().strip(",") in ACTION_VERBS) / len(bl)
        weak = sum(1 for b in bl if WEAK_OPENERS.search(b)) / len(bl)
        length_ok = sum(1 for b in bl if 12 <= len(b.split()) <= 32) / len(bl)
        metric = min(1.0, (sum(1 for b in bl if _NUM.search(b)) / len(bl)) / 0.4)
        from jarvis.resume.bullet_parts import ai_tone
        robotic = sum(1 for b in bl if ai_tone(b)) / len(bl)
        form = max(0.0, 0.35 * verb_ok + 0.25 * length_ok + 0.4 * metric - 0.5 * weak - 0.5 * robotic)
        five = five_part_report(entries) if entries else None
        # with the page's entries known, 60% of the bullet points come from the five-part rule, 40% from form
        bullets = 20 * (0.4 * form + 0.6 * (five["avg"] / five["of"])) if five and five["avg"] is not None else 20 * form
    else:
        five = None
        bullets, verb_ok, length_ok, metric, weak, robotic = 0.0, 0, 0, 0, 0, 0
        five = five_part_report(entries) if entries else None

    # 3. ATS hygiene (15) learned from Jobscan
    af = ats_features(resume, jd, title)
    c, t = af["checks"], af["tips_detail"]
    hygiene = 15 * (0.30 * c["title_match"] + 0.20 * c["education_spelled_out"] + 0.15 * c["experience_heading"]
                    + 0.15 * c["date_format"] + 0.20 * t["summary"])

    # 4. structure (10)
    secs = " ".join(resume_sections(resume))
    has = lambda k: k in secs
    structure = 10 * (0.25 * has("EDUCATION") + 0.25 * ("EXPERIENCE" in secs) + 0.2 * has("PROJECTS") + 0.15 * has("SKILLS")
                      + 0.15 * (450 <= af["words"] <= 800))

    # 5. truth (15) and 6. stuffing (10)
    truth = truth_findings(resume, corpus, forbidden, profile)
    stuff = stuffing_findings(resume, corpus)
    truth_pts = 15 * max(0.0, 1 - 0.34 * len(truth))
    stuff_pen = sum(10 if s["kind"] == "keyword_block" else 2 if s["kind"] == "unsupported_skill" else 3 for s in stuff)
    stuffing_pts = max(0.0, 10 - stuff_pen)

    total = relevance + bullets + hygiene + structure + truth_pts + stuffing_pts
    caps = []
    if any(x["kind"] == "forbidden_claim" for x in truth):
        caps.append(("forbidden_claim", 60))
    if any(x["kind"] in ("unsupported_employer", "unsupported_title", "unsupported_achievement") for x in truth):
        caps.append(("unsupported_identity_claim", 60))
    if any(s["kind"] == "keyword_block" for s in stuff):
        caps.append(("keyword_stuffing", 45))
    for _, cap in caps:
        total = min(total, cap)

    sections = {
        "relevance": {"points": round(relevance, 1), "of": 30, "supportable_coverage": round(rel, 3), "all_coverage": round(all_cov, 3),
                      "missing_supportable": [k["skill"] for k in supportable if not k["matched"]][:12],
                      "missing_not_in_profile": [k["skill"] for k in m if k not in supportable][:12]},
        "bullets": {"points": round(bullets, 1), "of": 20, "action_verbs": round(verb_ok, 2), "good_length": round(length_ok, 2),
                    "with_numbers": round(metric, 2), "weak_openers": round(weak, 2),
                    "five_part_avg": five["avg"] if five else None, "ai_sounding": round(robotic, 2)},
        "ats_hygiene": {"points": round(hygiene, 1), "of": 15, **c, "summary": t["summary"]},
        "structure": {"points": round(structure, 1), "of": 10, "words": af["words"]},
        "truth": {"points": round(truth_pts, 1), "of": 15, "issues": truth[:10]},
        "stuffing": {"points": round(stuffing_pts, 1), "of": 10, "issues": stuff[:10]},
    }
    return {"score": round(total, 1), "caps": caps, "sections": sections, "five_part": five}
