"""Zero-fabrication gate for the Resume Builder (deterministic; runs on every bullet before anything is shown).

The Builder must return a STRUCTURED draft in which every bullet names the profile record it comes from:
    {"experience": [{"id": "exp.ey", "bullets": ["...", ...]}], "projects": [...], "skills": ["Python", ...], ...}
Each bullet is then checked ONLY against that record (not the whole profile), so a true fact cannot be moved
to the wrong job either. A bullet fails on any of:

  unsupported_number     a number / number-word / multiplier not stated in the record (sums of stated numbers allowed)
  unsupported_skill      a tool or skill the record never mentions and the evidence map does not tie to this record
  unsupported_term       a capitalised technical term / proper noun not in the record
  leadership_inflation   led / managed / spearheaded / architected / owned ... when the record never shows that role
  team_attribution       a team project written as a solo achievement (drops 'co-' / 'with the team', or 'single-handedly')
  boundary_violation     claims something the record's boundary note says is NOT claimed (launch, production, adoption ...)
  unsupported_outcome    an impact claim (improved, increased, reduced, saved ...) the record does not state
  status_violation       completed wording for in-progress / planned work
  low_source_overlap     most of the bullet's content words do not come from the record
  forbidden_claim        matches one of the user's explicitly forbidden claims
The skills list may only contain skills with evidence; header facts (titles, dates, degree, GPA) are rendered from
the profile, never written by the LLM.

Severity: every issue is "block" (a hard, mechanical contradiction - wrong number, tool, award, boundary ...) or
"review" (a paraphrase the rules cannot confirm - low word overlap, an outcome whose words are in the record).
A "review" issue is resolved only by the second-model entailment check (jarvis/resume/entail.py); with no
entailment model available it is treated as a block. A bullet may cite the exact source bullets it rewrites
({"text", "source_ids"}); numbers, outcomes, role and overlap are then checked against those bullets only, so a
true number cannot be moved onto a different claim of the same job.
"""
from __future__ import annotations

import itertools
import re

from jarvis.analysis.keywords import _scan
from jarvis.resume.factcheck import NUMBER_WORDS, _SAFE_TERMS, _TERM, numbers_in

STOP = set("""a an the and or of for to in on with by from at as into via over under across within using use used
that this these those their its it is are was were be been being has have had our your you we they them my me i
which who whom while after before through per each all any both more most other such than then so not no can will
also including include includes new up out about between among during against without""".split())
LEAD_VERBS = re.compile(r"\b(led|lead|leading|managed|manage|headed|directed|spearheaded|supervised|oversaw|owned|architected|"
                        r"drove|championed|founded|established|orchestrated|pioneered|chaired)\b", re.I)
SOLO = re.compile(r"\b(single[- ]handedly|solely|sole (author|developer|engineer|owner)|independently (built|developed|created|designed)|"
                  r"by myself|on my own|alone)\b", re.I)
TEAM_WORDS = re.compile(r"\b(co-\w+|co(develop|author|found|lead|creat|build|design)\w*|team|teams|with (a|the|my) (team|group|partner)\w*|"
                        r"collaborat\w*|contributed|jointly|together|partnered|group)\b", re.I)
BUILD_VERBS = {"implemented", "built", "developed", "engineered", "designed", "created", "architected", "automated", "launched",
               "deployed", "shipped", "delivered", "programmed", "coded", "configured", "customized", "administered", "migrated",
               "integrated", "trained", "fine-tuned", "optimized", "maintained", "managed"}
# the record only had exposure / coursework-level contact with what follows
HEDGE = re.compile(r"\b(exposure|exposed to|familiar\w*|introductory|observed|shadow\w*|bootcamp|coursework|curriculum)\b", re.I)
NEGATED_AFTER = re.compile(r"([^.;:]*?)\s+(?:is|are|was|were)\s+not\s+(?:claimed|established|available|attributable)", re.I)
NEGATED_BEFORE = re.compile(r"\b(?:not|no)\s+([^.;:]*?)(?:\s+(?:is|are|was|were)\s+(?:claimed|established|available)|[.;:]|$)", re.I)
NEG_SENT = re.compile(r"\b(not (claimed|established|attributable|a )|no [^.;]{0,60}(is|are) claimed|not [^.;]{0,40}claimed)", re.I)
SUPPORT_VERBS = {"supported", "assisted", "validated", "tested", "reviewed", "documented", "audited", "participated", "contributed",
                 "gathered", "helped", "conducted", "prepared", "executed", "authored", "worked", "performed", "coordinated"}
AWARD = re.compile(r"\b(won|wins|winner|winning|first place|1st place|second place|champion\w*|awarded|award[- ]winning|"
                   r"plac(ed|ing) (first|second|third|1st|2nd|3rd)|finalist|runner[- ]up|grand prize|top (three|five|3|5)\b|"
                   r"recogni[sz]ed as|top performer|best in|ranked (first|#?1)|#1)\b", re.I)
SCOPE = re.compile(r"\b(fortune \d+|global(ly)?|worldwide|enterprise[- ]wide|company[- ]wide|organization[- ]wide|campus[- ]wide|"
                   r"nationwide|across the (university|company|organization|campus)|hundreds|thousands|millions|dozens|"
                   r"beta users|end users|customers)\b", re.I)
DEPLOY = re.compile(r"\b(deploy\w*|production|in prod|launch\w*|went live|live (service|system|app)|released|shipped to|"
                    r"app[- ]store|play store|cloud run|always[- ]on)\b", re.I)
OUTCOME = re.compile(r"\b(achiev\w*|result(ed|ing) in|led to|improv\w*|increas\w*|reduc\w*|boost\w*|accelerat\w*|sav(ed|ing|es)|cut(s|ting)?|decreas\w*|eliminat\w*|streamlin\w*|shorten\w*|expedit\w*|faster|grew|grow\w*|doubl\w*(?![- ]?count)|tripl\w*|"
                     r"halv\w*|maximi[sz]\w*|minimi[sz]\w*|optimi[sz]\w*|enhanc\w*|lower\w*|rais\w*|drove|driving|generat\w* revenue)\b", re.I)
MULTIPLIER = re.compile(r"\b(\d+(\.\d+)?\s?x|x\s?\d+|twofold|threefold|doubled|tripled|halved)\b", re.I)
WORD = re.compile(r"[A-Za-z][A-Za-z0-9+#.\-]*")
REVIEW_KINDS = {"low_source_overlap", "unsupported_outcome_paraphrase", "unsupported_generic_skill"}
# dictionary skills that are also ordinary English nouns: 'barcode verification' may paraphrase 'barcode checks', so
# the entailment model decides; specific tools / acronyms (Kubernetes, API, RAG, AWS) are always hard blocks
GENERIC_SKILLS = {"verification", "automation", "workflow", "testing", "security", "privacy", "debugging", "documentation",
                  "research", "validation", "monitoring", "optimization", "analytics", "reporting", "scheduling",
                  "encryption", "authentication", "authorization", "troubleshooting", "collaboration", "communication"}
# quantities an outcome claim is ABOUT; if the record never mentions the quantity, 'cutting audit time' is invented
QUANTITY_NOUNS = re.compile(r"\b(time|times|cost|costs|effort|hours|days|latency|revenue|retention|speed|throughput|errors?|"
                            r"workload|turnaround|spend|budget|churn|conversion|engagement|downtime|load)\b", re.I)
# umbrella names implied by the specific tools the record names (only true implications)
IMPLIES = {"Power Platform": ("Power Apps", "Power Automate", "Power BI"), "Microsoft Power Platform": ("Power Apps", "Power Automate"),
           "Version control": ("Git", "GitHub", "GitLab"),
           # live test 2026-11-26: 'LLMs', 'Agents', 'Deep learning', 'AI' were reported missing for a candidate whose records
           # name Large language models, LangGraph, PyTorch and Machine learning. Same skill / true implication only.
           **{k: ("Large language models", "LLM", "LLMs", "OpenAI API", "LangChain", "LangGraph")
              for k in ("LLMs", "LLM", "Large language models", "Large language model", "Generative AI", "GenAI")},
           **{k: ("LangGraph", "AI agents", "LLM agents", "Agentic AI", "Multi-agent systems")
              for k in ("Agents", "AI agents", "Agentic AI", "LLM agents", "Agentic systems", "AI agent")},
           **{k: ("PyTorch", "Pytorch", "TensorFlow", "Keras", "Convolutional neural networks", "CNN", "Transformers")
              for k in ("Deep learning", "Neural networks", "Deep neural networks")},
           **{k: ("Machine learning", "Large language models", "Deep learning", "PyTorch", "Pytorch", "scikit-learn", "LangGraph")
              for k in ("AI", "Artificial intelligence", "AI/ML", "ML/AI")},
           **{k: ("Large language models", "LangChain", "Hugging Face Transformers", "spaCy", "NLTK")
              for k in ("NLP", "Natural language processing")},
           "Computer vision": ("OpenCV",), "ML": ("Machine learning", "scikit-learn", "PyTorch", "Pytorch")}
# the work product of a supporting role; 'Delivered validation' / 'Developed regression models' describe the user's own
# part of the work, 'Implemented SAP S/4HANA' does not
WORK_NOUNS = re.compile(r"\b(validation|testing|tests?|test scripts?|analysis|analyses|documentation|documents|requirements|"
                        r"audits?|models?|evaluation|features|reviews?|qualification|research|experiments?|specifications|reports?)\b", re.I)

# boundary concepts: (pattern in the record's boundary note, pattern that asserts it in a bullet)
BOUNDARY_CONCEPTS = [
    (r"app[- ]store|launch", r"\b(app[- ]store|launched|launch(ing)?|released (to|on)|published (to|on) the)\b"),
    (r"commercial|adoption|customers|users", r"\b(commercial|paying|customers?|adopt(ed|ion)|users? (adopted|signed up)|revenue|"
                                             r"used by|beta (users|testers)|user base)\b"),
    (r"live bank|bank[- ]account", r"\b(live bank|bank[- ]account integration|plaid)\b"),
    (r"production|always-on|cloud deployment|deploy", r"\b(production|always[- ]on|deployed (on|to|in)|cloud deployment|"
                                                       r"live (service|system)|in prod)\b"),
    (r"sole|not a sole|collaborative", SOLO.pattern),
    (r"measured|improvement|benchmark", r"\b(improv\w* (by )?\d|\d+(\.\d+)?\s?%|benchmark\w*)\b"),
    (r"design choices|planned|design only", r"^(built|deployed|launched|shipped|delivered|implemented|developed|completed)\b"),
]


def _words(text: str) -> list[str]:
    return [w.lower().strip(".-") for w in WORD.findall(text) if w.lower().strip(".-") not in STOP and len(w) > 2]


def _stem(w: str) -> str:
    for suf in ("ations", "ation", "ings", "ing", "ed", "es", "s", "ly"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[: -len(suf)]
    return w


def _p6(text: str) -> set[str]:
    return {w[:6] for w in _words(text) if len(w) >= 4}


def _enumeration_counts(text: str) -> set[float]:
    """'MLP, Gradient Boosting, AdaBoost, Bagging, and Random Forest' licenses 'five models'."""
    out = set()
    for m in re.finditer(r"((?:[^,;:.()]{1,40},\s+){1,11}(?:and|or)\s+[^,;:.()]{1,40})", text):
        out.add(float(m.group(1).count(",") + 1))
    return out


# acronyms whose expansion is stated in different words ('retrieval-augmented question-answering app' is RAG)
ACRONYM_SOURCES = {"RAG": r"retrieval[- ]augmented", "NLP": r"natural[- ]language (processing|understanding)",
                   "LLM": r"large language models?", "LLMs": r"large language models?", "CI/CD": r"continuous integration",
                   "OCR": r"text recognition|optical character", "ML": r"machine learning"}


def skill_supported(skill: str, ok_skills: set[str], src: str) -> bool:
    if skill in ok_skills:
        return True
    if skill in ACRONYM_SOURCES and re.search(ACRONYM_SOURCES[skill], src, re.I):
        return True
    implied = next((v for k, v in IMPLIES.items() if k.lower() == skill.lower()), ())
    if any(t in ok_skills for t in implied):
        return True
    # generic multi-word / common-noun skills ('Testing and validation', 'Verification') pass when every content word
    # is in the record; short acronyms (API, RAG, AWS) never pass this way
    words = [w for w in _words(skill) if len(w) >= 4]
    return bool(words) and len(skill) > 4 and {w[:6] for w in words} <= _p6(src)


def negated_phrases(text: str) -> list[list[str]]:
    """Content-word lists for every 'not X' / 'X is not claimed' item in boundary notes and hedged bullets."""
    items = []
    for pat in (NEGATED_AFTER, NEGATED_BEFORE):
        for m in pat.finditer(text):
            for part in re.split(r",|\bor\b|\band\b|\bnor\b", m.group(1)):
                w = [x for x in _words(part) if len(x) >= 4 and x not in {"claimed", "established", "here", "record", "this",
                                                                            "available", "results", "solely", "role", "work"}]
                if w:
                    items.append(w)
    return items


def positive_text(src: str) -> str:
    """The record text without its hedging sentences ('... is not established'), which must never license a claim."""
    out = []
    for x in re.split(r"(?<=[.;])\s+", src):
        m = NEG_SENT.search(x)
        while m:                     # drop up to the end of the hedged clause, keep anything appended after it
            end = x.find(",", m.end())
            x = x[end + 1:] if end >= 0 else ""
            m = NEG_SENT.search(x)
        out.append(x)
    return " ".join(out)


def cited_text(record: dict, source_ids: list[str] | None) -> str:
    if not source_ids:
        return ""
    by_id = {b["id"]: b["text"] for b in record.get("bullets", []) if b.get("id")}
    return "\n".join(by_id[i] for i in source_ids if i in by_id)


def record_index(profile: dict) -> dict[str, dict]:
    out = {}
    for group in ("experience", "projects", "leadership", "education", "publications"):
        for r in profile.get(group, []):
            out[r["id"]] = r
    return out


def record_text(r: dict) -> str:
    parts = [b["text"] for b in r.get("bullets", [])]
    for k in ("title", "organization", "short_org", "name", "subtitle", "summary", "capabilities", "category", "degree", "school",
              "institution"):
        if r.get(k):
            parts.append(str(r[k]))
    if r.get("tech"):
        parts.append(", ".join(r["tech"]))
    for k in ("coursework_completed", "coursework_current"):
        if r.get(k):
            parts.append(", ".join(r[k]))
    return "\n".join(parts)


def allowed_skills(r: dict, evidence: dict | None) -> set[str]:
    """Skills this record may mention: those found in its own text, plus evidence-map skills whose evidence points
    into this record (e.g. 'Communication' <- exp.ey.b2)."""
    own = set(_scan(record_text(r)))
    if evidence:
        rid = r["id"]
        for skill, refs in evidence.items():
            if any(ref["id"] == rid or ref["id"].startswith(rid + ".") for ref in refs if ref.get("status") != "planned"):
                own.add(skill)
    return own


def verify_bullet(bullet: str, record: dict, profile: dict, evidence: dict | None = None,
                  source_ids: list[str] | None = None) -> list[dict]:
    """Returns issues, each with a 'severity' of 'block' or 'review'."""
    return [{**i, "severity": "review" if i["kind"] in REVIEW_KINDS else "block"}
            for i in _verify_bullet(bullet, record, profile, evidence, source_ids)]


def _verify_bullet(bullet, record, profile, evidence, source_ids):
    issues = []
    src = record_text(record)
    low = src.lower()
    status = record.get("status", "completed")
    b = bullet.strip().lstrip("-•* ").strip()
    cited_ids = [i for i in (source_ids or []) if i.startswith(record["id"] + ".")]
    if source_ids and len(cited_ids) < len(source_ids):
        issues.append({"kind": "citation_outside_record", "value": [i for i in source_ids if i not in cited_ids]})
    cited = cited_text(record, cited_ids)
    if source_ids and not cited:
        issues.append({"kind": "unknown_source_id", "value": source_ids})
    # facts (numbers, outcomes, role, overlap) come from the cited bullets when given; record header fields always count
    header = "\n".join(str(record.get(k, "")) for k in ("title", "organization", "short_org", "name", "subtitle", "location"))
    fsrc = (cited + "\n" + header) if cited else src
    flow = fsrc.lower()
    src_bullets = [x for x in record.get("bullets", []) if not cited_ids or x.get("id") in cited_ids] or [{"text": ""}]

    # numbers (incl. number words and multipliers). Sums of stated numbers are allowed only for 'N+' totals
    # (50+ SAP and 30+ LabWare scripts -> 80+), never for percentages or bare numbers (15 + 20 must not license '35%').
    src_nums = numbers_in(fsrc)
    enum_counts = _enumeration_counts(fsrc)
    src_pct = {float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s?%", fsrc)}
    sums = {a + c for a, c in itertools.combinations(src_nums, 2)}
    for m in re.finditer(r"(?<![\w.])(\d+(?:\.\d+)?)(\+|\s?%)?", b):
        n, suffix = float(m.group(1)), (m.group(2) or "").strip()
        if 1900 < n < 2100 and m.group(1) in fsrc:
            continue
        prev = re.search(r"([A-Za-z][\w/]*[- ]?)$", b[:m.start()])
        if prev and not suffix and (prev.group(1) + m.group(1)).lower() in low:
            continue          # a version / spec number fused to a name the record uses (OAuth 2.0, AES-256, SHA-256)
        if suffix == "%":
            ok = n in src_pct
        elif suffix == "+":
            ok = n in src_nums or n in sums
        else:
            ok = n in src_nums or n in enum_counts
        if not ok:
            issues.append({"kind": "unsupported_number", "value": m.group(0)})
    for word, val in NUMBER_WORDS.items():
        if re.search(rf"\b{word}\b", b, re.I) and float(val) not in src_nums and float(val) not in enum_counts:
            issues.append({"kind": "unsupported_number", "value": word})
    for m in MULTIPLIER.finditer(b):
        if m.group(0).lower() not in flow:
            issues.append({"kind": "unsupported_number", "value": m.group(0)})

    # skills / tools: must be evidenced for THIS record
    ok_skills = allowed_skills(record, evidence)
    for skill in _scan(b):
        if not skill_supported(skill, ok_skills, src):
            kind = "unsupported_generic_skill" if skill.lower() in GENERIC_SKILLS else "unsupported_skill"
            issues.append({"kind": kind, "value": skill})
    # other capitalised technical terms
    flagged = {str(i["value"]) for i in issues}
    for term in set(_TERM.findall(b)):
        if term in _SAFE_TERMS or term in flagged or any(term.lower() in s.lower() for s in ok_skills):
            continue
        parts = [p for p in re.split(r"[/]", term) if p]
        if all(p.lower() in low or p in _SAFE_TERMS for p in parts) or term.split("-")[0].lower() in low:
            continue
        issues.append({"kind": "unsupported_term", "value": term})

    # leadership verbs: the same verb family must appear in the record ('Coordinated' does not license 'Led' or 'Owned')
    for m in LEAD_VERBS.finditer(b):
        v = m.group(1).lower()
        fam = {"led": "lead", "leading": "lead", "oversaw": "overs", "drove": "driv"}.get(v, _stem(v)[:5])
        if not re.search(rf"\b{re.escape(fam)}\w*|\b{re.escape(v)}\b", low):
            issues.append({"kind": "leadership_inflation", "value": m.group(1)})
            break

    # role escalation: building / implementing something the record only supported, validated or tested
    best_src = max(src_bullets, key=lambda x: _overlap(b, x["text"]))["text"]
    bv, sv = _first_verb(b), _first_verb(best_src)
    wn = WORK_NOUNS.search(" ".join(b.split()[1:7]))
    own_work = bool(wn) and wn.group(0).lower()[:5] in flow
    if bv in BUILD_VERBS and sv in SUPPORT_VERBS and _overlap(b, best_src) > 0.3 and not own_work:
        issues.append({"kind": "role_escalation", "value": f"'{bv}' but the record says '{sv}'"})
    if bv in BUILD_VERBS and HEDGE.search(best_src) and bv not in best_src.lower() \
            and not any(i["kind"] == "role_escalation" for i in issues):
        hedged = best_src[HEDGE.search(best_src).end():]
        if _overlap(b, hedged) > 0.2 or set(_scan(b)) & set(_scan(hedged)):
            issues.append({"kind": "role_escalation", "value": f"'{bv}' but the record only states {HEDGE.search(best_src).group(0)}"})

    # awards, superlatives and scope words must be stated by the record
    for pat, kind in ((AWARD, "unsupported_award"), (SCOPE, "unsupported_scope")):
        for am in pat.finditer(b):
            if not re.search(re.escape(am.group(0).lower()[:6]), low):
                issues.append({"kind": kind, "value": am.group(0)})
                break

    # team attribution
    team_record = record.get("ownership") == "team" or bool(re.search(r"\b(co-?develop\w*|with a team|team)\b", low))
    solo = SOLO.search(b)
    if solo and re.search(r"\bnot\b[^.]{0,30}$", b[:solo.start()], re.I):
        solo = None          # 'not results solely attributable to me' is an honest disclaimer
    if solo and (team_record or not re.search(re.escape(solo.group(0)), src, re.I)):
        issues.append({"kind": "team_attribution", "value": solo.group(0)})
    elif team_record:
        best = max(record.get("bullets", []) or [{"text": ""}], key=lambda s: _overlap(b, s["text"]))
        if TEAM_WORDS.search(best["text"]) and not TEAM_WORDS.search(b) and _overlap(b, best["text"]) > 0.35:
            issues.append({"kind": "team_attribution", "value": "source says '" + TEAM_WORDS.search(best["text"]).group(0) +
                                                                  "' - the rewrite drops it"})

    name = (record.get("name") or "").split(" ")[0]
    if team_record and name and len(name) > 3 and re.search(rf"\b{re.escape(name)}\b", b) and _first_verb(b) in BUILD_VERBS \
            and not TEAM_WORDS.search(b) and not any(i["kind"] == "team_attribution" for i in issues):
        issues.append({"kind": "team_attribution", "value": f"claims to have built {name}, a team project"})

    # boundary note: things the record explicitly does NOT claim
    boundary = (record.get("boundary") or "").lower()
    neg_src = boundary + " " + " ".join(x for x in re.split(r"(?<=[.;])\s+", low) if NEG_SENT.search(x))
    bpos = positive_text(b)          # the bullet's own honest hedge ('... is not established') is not a claim
    bp = _p6(bpos)
    for words in negated_phrases(neg_src):
        need = 1 if len(words) == 1 else 2
        hits = [w for w in words if w[:6] in bp]
        if len(hits) >= need and not any(i["kind"] == "boundary_violation" for i in issues):
            issues.append({"kind": "boundary_violation", "value": "record says not: " + " ".join(words)})
    if boundary:
        for bpat, claim in BOUNDARY_CONCEPTS:
            if re.search(bpat, boundary) and re.search(claim, b, re.I) and not re.search(claim, src, re.I):
                issues.append({"kind": "boundary_violation", "value": record["boundary"][:140]})
                break

    # deployment / launch claims must be stated by the record itself
    pos = positive_text(src)
    dm = DEPLOY.search(bpos)
    if dm and not DEPLOY.search(pos):
        issues.append({"kind": "unsupported_deployment", "value": dm.group(0)})

    # impact / outcome claims: every outcome verb must be backed by the record
    for om in OUTCOME.finditer(bpos):
        stem = _stem(om.group(0).lower())[:5]
        if re.search(r"\b" + re.escape(stem), positive_text(fsrc).lower()):
            continue
        tail = bpos[om.end():].split(".")[0]
        obj = [w for w in _words(tail)[:5] if len(w) >= 4]
        hit = sum(1 for w in obj if w[:6] in _p6(pos))
        qty = [q.lower() for q in QUANTITY_NOUNS.findall(" ".join(tail.split()[:6]))]
        qty_ok = all(re.search(rf"\b{q}\b", low) for q in qty)
        if obj and hit / len(obj) >= 0.6 and qty_ok and not re.search(r"\d", tail[:40]):
            issues.append({"kind": "unsupported_outcome_paraphrase", "value": om.group(0) + " " + " ".join(obj)})
        else:
            issues.append({"kind": "unsupported_outcome", "value": om.group(0)})
        break

    # status
    if status in ("in_progress", "planned") and re.match(r"^(built|deployed|launched|shipped|delivered|implemented|completed)\b", b, re.I):
        if not any(re.match(r"^(built|deployed|launched|shipped|delivered|implemented|completed|added)\b", x["text"].strip(), re.I)
                   for x in record.get("bullets", [])):
            issues.append({"kind": "status_violation", "value": b.split()[0]})
    if status == "planned":
        issues.append({"kind": "planned_work_on_resume", "value": "planned / design-only record used as experience"})
    # bullet-level status: a completed-sounding rewrite of an in-progress / planned bullet of a completed record
    allb = record.get("bullets", []) or [{"text": "", "status": "completed"}]
    bst = max(allb, key=lambda x: _overlap(b, x["text"]))
    fv = _first_verb(b)
    sfv = _first_verb(bst["text"])
    if bst.get("status") in ("in_progress", "planned") and _overlap(b, bst["text"]) > 0.25 and fv.endswith("ed") \
            and fv not in ("began", "started", "explored") and not (sfv.endswith("ed") and sfv not in ("began", "started", "explored")) \
            and not any(i["kind"] == "status_violation" for i in issues):
        issues.append({"kind": "status_violation", "value": f"'{fv}' rewrites {bst.get('id')} which is {bst.get('status')}"})

    # content support
    cov = _coverage(b, fsrc if cited else src, ok_skills)
    if cov < 0.6:
        issues.append({"kind": "low_source_overlap", "value": round(cov, 2)})

    for rule in profile.get("forbidden_claims", []):
        if re.search(rule["pattern"], b, re.I):
            issues.append({"kind": "forbidden_claim", "value": rule["pattern"], "why": rule["why"]})
    return issues


def _first_verb(text: str) -> str:
    w = text.strip().split()
    return w[0].lower().strip(",.") if w else ""


def _overlap(a: str, b: str) -> float:
    wa, wb = {_stem(w) for w in _words(a)}, {_stem(w) for w in _words(b)}
    return len(wa & wb) / len(wa) if wa else 0.0


def _coverage(bullet: str, src: str, ok_skills: set[str]) -> float:
    """Share of the bullet's content words that appear (stemmed) in the record text or in its allowed skills."""
    sw = {_stem(w) for w in _words(src)} | {_stem(w) for s in ok_skills for w in _words(s)}
    bw = [_stem(w) for w in _words(bullet)]
    generic = {_stem(w) for w in "built developed designed created implemented wrote authored supported delivered worked helped " \
               "using enabled ensured improved application applications system systems project projects work team".split()}
    content = [w for w in bw if w not in generic]
    return sum(1 for w in content if w in sw) / len(content) if content else 1.0


def _combined_record(profile: dict) -> dict:
    """All resume-visible, completed records merged - used only for the summary line, which may draw on several."""
    recs = [r for r in record_index(profile).values() if r.get("visibility", "resume_ok") == "resume_ok" and r.get("status") != "planned"]
    return {"id": "summary", "status": "completed", "ownership": "mixed",
            "bullets": [b for r in recs for b in r.get("bullets", []) if b.get("status", "completed") == "completed"],
            "tech": sorted({t for r in recs for t in (r.get("tech") or [])}),
            "summary": "\n".join(str(r.get(k, "")) for r in recs for k in ("title", "degree", "school", "institution", "name", "organization", "start", "end"))
                       + "\n" + "\n".join(f"GPA {e['gpa']}/{e.get('gpa_scale', '')}" for e in profile.get("education", []) if e.get("gpa"))}


def verify_document(draft: dict, profile: dict, evidence: dict | None = None) -> dict:
    """draft: {"experience"|"projects"|"leadership": [{"id", "bullets": [str | {"text", "source_ids"}]}],
               "skills": [...], "summary": str}.
    Returns {"ok", "blocks", "reviews", "issues", "checked_bullets"}; ok means no block AND no unresolved review."""
    recs = record_index(profile)
    issues, n = [], 0
    for group in ("experience", "projects", "leadership"):
        for entry in draft.get(group, []):
            r = recs.get(entry.get("id"))
            if r is None:
                issues.append({"where": entry.get("id"), "bullet": "", "kind": "unknown_record", "value": entry.get("id"),
                               "severity": "block"})
                continue
            if r.get("visibility") not in (None, "resume_ok"):
                issues.append({"where": r["id"], "bullet": "", "kind": "not_resume_visible", "value": r.get("visibility"),
                               "severity": "block"})
            for blt in entry.get("bullets", []):
                n += 1
                text, sids = (blt.get("text", ""), blt.get("source_ids")) if isinstance(blt, dict) else (blt, None)
                for i in verify_bullet(text, r, profile, evidence, sids):
                    issues.append({"where": r["id"], "bullet": text[:200], "source_ids": sids, **i})
    if draft.get("summary"):
        comb = _combined_record(profile)
        for sent in re.split(r"(?<=[.;])\s+", draft["summary"].strip()):
            if sent:
                n += 1
                for i in verify_bullet(sent, comb, profile, evidence):
                    if i["kind"] not in ("team_attribution", "role_escalation"):
                        issues.append({"where": "summary", "bullet": sent[:200], **i})
    ev = evidence or {}
    for skill in draft.get("skills", []):
        if not any(skill.lower().rstrip("s") == k.lower().rstrip("s") for k in ev) and not any(t in ev for t in IMPLIES.get(skill, ())):
            issues.append({"where": "skills", "bullet": skill, "kind": "unsupported_skill", "value": skill, "severity": "block"})
    blocks = [i for i in issues if i["severity"] == "block"]
    reviews = [i for i in issues if i["severity"] == "review"]
    return {"ok": not issues, "blocks": blocks, "reviews": reviews, "issues": issues, "checked_bullets": n}
