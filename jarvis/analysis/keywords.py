"""Agent 2 keyword engine: what an ATS sees in a job description, and how a resume matches it.

Learned from the Jobscan calibration reports:
- skills are dictionary phrases, matched case-insensitively as whole words ('Java' is not in 'JavaScript');
- longer phrases win ('Data analytics' is one skill, not also 'Analytics');
- counts matter for weighting, but repeating a skill in the resume does not help (ATS tips);
- skills in the title or a requirements section are 'required';
- abbreviations are NOT linked to spelled-out forms (Workday/Lever tips), so a resume must use the
  same form the posting used (or both).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .skills_dictionary import ABBREVIATIONS, EXTENDED_HARD, JOBSCAN_HARD, JOBSCAN_SOFT

_CASE_SENSITIVE = {"Go", "R", "C", "UI", "AI", "API", "SAP", "DAQ", "PLC", "PLCs", "RAG", "NLP", "GCP", "AWS", "CI/CD"}
# Section headings, learned from 40 live internship postings (training/gold_jd): companies use dozens of phrasings.
_REQ_HEAD = re.compile(r"^\s*(?:[-*•#]\s*)?(required|requirements|what we require|what we('re| are) looking for|we('re| are) looking for|"
                       r"what you('ll| will)? need|what you('ll| will)? bring|what you bring|you bring|you('ll| will)? have|you have|you should have|"
                       r"qualifications|minimum (requirements|qualifications)|basic qualifications|essential (qualifications|skills)|"
                       r"must[- ]haves?|must have|required to have|required skills|who you are|about you|you are|you might be|"
                       r"you('re| are) (ideal|a (great|good) fit)|you are ideal|ideal candidate|what makes you a (good|great) fit|"
                       r"we('d| would) love to hear from you|we('re| are) excited about you|skills and experience|"
                       r"(job|internship|additional (job )?)requirements|job qualifications|experience\s*:|what it takes|"
                       r"the (candidate|person) we('re| are) looking for|your (background|qualifications|skills))", re.I)
_PREF_HEAD = re.compile(r"^\s*(?:[-*•#]\s*)?(preferred|nice to haves?|nice-to-haves?|bonus|ideally|plus\b|preferred qualifications|"
                        r"while it.s not required|it.s an added plus|what will set you apart|set you apart|desirable|"
                        r"extra credit|good to have|you might also have|even better|it would be great if|great if you have|"
                        r"additional (preferred )?(qualifications|skills)\s*\(preferred)", re.I)
_INLINE_PLUS = re.compile(r"\b(is |are |would be )?(a (big |huge )?plus|preferred|nice to have|a bonus|bonus points?)\b", re.I)
_OTHER_HEAD = re.compile(r"^\s*(about|benefits|compensation|salary|why |life at|equal opportunity|accommodations|our culture|"
                         r"what you('ll)? get|perks|the role|the internship|what you'll do|responsibilities|company description)\b", re.I)


@dataclass
class Skill:
    name: str
    kind: str            # hard | soft
    tier: str            # jobscan | extended
    forms: list[str]     # all surface forms (canonical first)
    patterns: list[tuple[str, re.Pattern]] = field(default_factory=list)


def _pattern(form: str, case_sensitive: bool = False) -> re.Pattern:
    esc = re.escape(form).replace(r"\ ", r"[\s-]+")
    plural = "(?:s|es)?" if form[-1].isalpha() and not form.isupper() else ""
    flags = 0 if case_sensitive or form in _CASE_SENSITIVE or (len(form) <= 2) else re.I
    return re.compile(rf"(?<![\w+#.-]){esc}{plural}(?![\w+#]|\.[a-z])", flags)


def _build() -> list[Skill]:
    skills = []
    for tier, kind, table in (("jobscan", "hard", JOBSCAN_HARD), ("extended", "hard", EXTENDED_HARD), ("jobscan", "soft", JOBSCAN_SOFT)):
        for name, aliases in table.items():
            forms = list(dict.fromkeys([name, *aliases]))
            sk = Skill(name, kind, tier, forms)
            sk.patterns = [(f, _pattern(f)) for f in sorted(forms, key=len, reverse=True)]
            skills.append(sk)
    # Tier 'mined': ~600 skills learned from public job-posting data (training/public/mine_skill_lexicon.py).
    mined = Path(__file__).with_name("mined_skills.json")
    if mined.exists():
        taken = {s.name.lower() for s in skills}
        for m in json.loads(mined.read_text(encoding="utf-8"))["skills"]:
            if m["skill"].lower() in taken:
                continue
            forms = list(dict.fromkeys([m["skill"], m.get("form", m["skill"])]))
            sk = Skill(m["skill"], m["kind"], "mined", forms)
            sk.patterns = [(f, _pattern(f, m["case_sensitive"])) for f in sorted(forms, key=len, reverse=True)]
            skills.append(sk)
    # longest surface forms first so phrases mask their sub-words
    return skills


SKILLS = _build()
# Each tier is scanned on its own so the extended list never hides a Jobscan-style keyword.
_TIER_FORMS = {tier: sorted(((f, p, s) for s in SKILLS if s.tier == tier for f, p in s.patterns),
                            key=lambda t: len(t[0]), reverse=True) for tier in ("jobscan", "extended", "mined")}


_FW: dict[str, str] = {}


def _first_word(form: str) -> str:
    w = _FW.get(form)
    if w is None:
        w = _FW[form] = form.split(" ")[0].lower()
    return w


_SCAN_CACHE: dict[str, dict] = {}


def _scan(text: str) -> dict[str, dict]:
    """Memoised (the Builder/verifier re-scan the same record texts many times); callers get a fresh copy."""
    hit = _SCAN_CACHE.get(text)
    if hit is None:
        hit = {}
        for forms in _TIER_FORMS.values():
            hit.update(_scan_tier(text, forms))
        if len(_SCAN_CACHE) > 4096:
            _SCAN_CACHE.clear()
        _SCAN_CACHE[text] = hit
    return {k: {"count": v["count"], "forms": dict(v["forms"]), "spans": list(v["spans"])} for k, v in hit.items()}


def _scan_tier(text: str, all_forms) -> dict[str, dict]:
    """Return {skill: {'count': n, 'forms': {form: n}, 'spans': [(start,end)]}} with longer phrases masking shorter."""
    taken = [False] * (len(text) + 1)
    found: dict[str, dict] = {}
    low = text.lower()
    for form, pat, sk in all_forms:
        # exact prefilter: every match contains the form's first word literally (case-insensitively)
        if _first_word(form) not in low:
            continue
        for m in pat.finditer(text):
            a, b = m.span()
            if any(taken[a:b]):
                continue
            for i in range(a, b):
                taken[i] = True
            rec = found.setdefault(sk.name, {"count": 0, "forms": {}, "spans": []})
            rec["count"] += 1
            rec["forms"][form] = rec["forms"].get(form, 0) + 1
            rec["spans"].append((a, b))
    return found


def _clauses(line: str) -> list[tuple[int, int]]:
    """Split a line at ',' / ';' that are not inside parentheses -> [(start, end)]."""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(line):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch in ",;" and depth == 0:
            out.append((start, i))
            start = i + 1
    out.append((start, len(line)))
    return out


def _sections(text: str) -> list[tuple[int, int, str]]:
    """Character ranges labelled required / preferred / other.
    Inside a required line, a clause that says 'X is a plus' / '(Postgres experience a plus)' is labelled preferred."""
    out, pos, label = [], 0, "other"
    for line in text.splitlines(keepends=True):
        stripped = line.strip().replace("\u2019", "'")
        if len(stripped) < 70:
            if _REQ_HEAD.match(stripped) and not _INLINE_PLUS.search(stripped):
                label = "required"
            elif _PREF_HEAD.match(stripped):
                label = "preferred"
            elif _OTHER_HEAD.match(stripped):
                label = "other"
        if label == "required" and _INLINE_PLUS.search(line):
            pieces = []
            for m in re.finditer(r"\([^()]*\)", line):              # '(Postgres experience a plus)'
                if _INLINE_PLUS.search(m.group(0)):
                    pieces.append(m.span())
            if not pieces:
                for a, b in _clauses(line):
                    if _INLINE_PLUS.search(line[a:b]):
                        pieces.append((a, b))
            cur = 0
            for a, b in pieces:
                if a > cur:
                    out.append((pos + cur, pos + a, "required"))
                out.append((pos + a, pos + b, "preferred"))
                cur = b
            if cur < len(line):
                out.append((pos + cur, pos + len(line), "required"))
        else:
            out.append((pos, pos + len(line), label))
        pos += len(line)
    return out


BY_NAME = {s.name: s for s in SKILLS}

# Legal / benefits / EEO paragraphs. Jobscan still scans them (Coinbase: 'consistent with applicable
# laws' became a soft skill), but no recruiter searches for them, so keywords found ONLY there are
# flagged and left out of the gate.
_BOILERPLATE = re.compile(r"equal (employment )?opportunit|discriminat|reasonable accommodation|accommodations?@|privacy (policy|notice)|"
                          r"pay transparency|e-verify|criminal histor|benefits (include|package|overview)|401\(?k|health, dental|"
                          r"personal data|know your rights|veteran status|drug-free|scammer|without regard to|"
                          # work-authorization lines are legal terms, not skills ('Must obtain work authorization...' once
                          # put 'Authorization' on a tailored resume as a technical skill, 2026-10-27 live test)
                          r"work authori[sz]ation|authori[sz]ed to work|employment authori[sz]ation|eligib\w* to work|"
                          r"visa sponsorship|sponsorship (now|in the future)", re.I)


def boilerplate_spans(text: str) -> list[tuple[int, int]]:
    out, pos = [], 0
    for line in text.splitlines(keepends=True):
        if _BOILERPLATE.search(line):
            out.append((pos, pos + len(line)))
        pos += len(line)
    return out


def extract_job_keywords(jd_text: str, title: str = "") -> list[dict]:
    """Agent 2: ATS keywords of a posting, most important first."""
    found = _scan((title + "\n" if title else "") + jd_text)
    secs = _sections((title + "\n" if title else "") + jd_text)
    title_found = _scan(title) if title else {}
    full = (title + "\n" if title else "") + jd_text
    bp = boilerplate_spans(full)
    out = []
    for name, rec in found.items():
        sk = BY_NAME[name]
        labels = {lab for a, b in rec["spans"] for s0, s1, lab in secs if s0 <= a < s1}
        only_boilerplate = all(any(b0 <= a < b1 for b0, b1 in bp) for a, _ in rec["spans"])
        required = name in title_found or "required" in labels or bool(re.search(
            rf"(must|required|requirement)[^.\n]{{0,80}}{re.escape(name)}", jd_text, re.I))
        out.append({"skill": name, "kind": sk.kind, "tier": sk.tier, "jd_count": rec["count"], "jd_forms": sorted(rec["forms"]),
                    "required": required and not only_boilerplate, "preferred_only": "preferred" in labels and not (required and not only_boilerplate),
                    "boilerplate_only": only_boilerplate})
    out.sort(key=lambda k: (k["kind"] != "hard", not k["required"], -k["jd_count"], k["skill"]))
    return out


def match_resume(resume_text: str, keywords: list[dict], ats: str | None = None) -> list[dict]:
    """How a resume covers each job keyword. Abbreviation <-> long form only counts when the
    posting itself used that form (ATSs do not link them)."""
    rfound = _scan(resume_text)
    out = []
    for kw in keywords:
        rec = rfound.get(kw["skill"])
        count = 0
        if rec:
            usable = set(kw["jd_forms"])
            # canonical + non-abbreviation aliases are interchangeable (Jobscan treats them as variations)
            for form, n in rec["forms"].items():
                if form in usable or not _is_abbrev_pair(form, usable):
                    count += n
        out.append({**kw, "resume_count": count, "matched": count > 0})
    return out


def _is_abbrev_pair(form: str, jd_forms: set[str]) -> bool:
    for short, long in ABBREVIATIONS.items():
        pair = {short.lower(), long.lower(), (short + "s").lower(), (long + "s").lower()}
        if form.lower() in pair and not ({f.lower() for f in jd_forms} & {form.lower()}):
            return True
    return False
