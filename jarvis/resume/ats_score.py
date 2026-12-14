"""Agent 4, part 1: Jobscan-style ATS match score (target >= 85).

Re-creates the categories Jobscan reports - hard skills (high impact), soft skills (medium),
searchability and recruiter tips - from our own keyword engine, with weights fitted to the
10 Jobscan scans in private/calibration (see training/calibrate_ats.py).
Like Jobscan, this score does NOT judge truthfulness or bullet quality; that is the Jarvis
quality score (quality_score.py). Keyword stuffing raises this number, which is exactly why
the gate also requires the quality score.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from jarvis.analysis.keywords import extract_job_keywords, match_resume

WEIGHTS_FILE = Path(__file__).resolve().parents[2] / "jarvis/resume/ats_weights.json"
DEFAULT_WEIGHTS = {"hard": 0.55, "soft": 0.10, "search": 0.25, "tips": 0.10}

_DEGREE_FULL = re.compile(r"\b(Bachelor|Master|Doctor)\s+of\s+(Science|Engineering|Arts|Philosophy|Business)", re.I)
_EXP_HEAD = re.compile(r"^\s*#?\s*(professional experience|work experience|work history|employment history)\s*$", re.I | re.M)
_SUMMARY_HEAD = re.compile(r"^\s*#?\s*(summary|professional summary|profile|objective)\s*$", re.I | re.M)
_MON = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
_GOOD_RANGE = re.compile(rf"\b{_MON}\s+(19|20)\d\d\s*[-–—]\s*({_MON}\s+(19|20)\d\d|Present|Current)\b", re.I)
_BAD_RANGE = re.compile(rf"\b{_MON}\s*[-–—]\s*{_MON}\s+(19|20)\d\d\b", re.I)   # 'May-Jun 2020' (rejected by Jobscan)
_NUMERIC = re.compile(r"\b\d[\d,.]*\s*(\+|%|x)?|\b(one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty)\b|\btop\s+\d+", re.I)


def clean_title(title: str) -> str:
    t = re.sub(r"\(.*?\)", "", title)
    t = re.sub(r"^\s*(internship|consulting internship)\s*:\s*", "", t, flags=re.I)
    t = re.split(r"\s+[-–|]\s+", t)[0]
    return " ".join(t.split())


def title_in_resume(title: str, resume: str) -> bool:
    """The posting's title (or its core, without ', Internship' / ', Product' qualifiers) appears in the resume."""
    t = clean_title(title)
    core = re.sub(r"[,\s]+(internship|intern|co-?op)$", "", t, flags=re.I).strip(" ,")
    forms = {t, core, re.sub(r",.*$", "", core).strip()}
    return any(f and len(f) > 3 and re.search(re.escape(f).replace(r"\ ", r"\s+"), resume, re.I) for f in forms)


def measurable_count(resume: str) -> int:
    """Number mentions inside bullets (Jobscan counts each one, several per bullet)."""
    bullets = [l for l in resume.splitlines() if l.strip().startswith(("-", "•", "*"))]
    return sum(len(_NUMERIC.findall(b)) for b in bullets)


_HEADING = re.compile(r"^\s*#?\s*([A-Z][A-Z &/,-]{2,60})\s*$")


def resume_sections(resume: str) -> dict[str, str]:
    """Split plain resume text on ALL-CAPS heading lines (after the 3-line header)."""
    out, cur, buf = {}, "HEADER", []
    for i, line in enumerate(resume.splitlines()):
        m = _HEADING.match(line) if i >= 2 else None
        if m and len(m.group(1).split()) <= 6:
            out[cur] = "\n".join(buf)
            cur, buf = m.group(1).strip(), []
        else:
            buf.append(line)
    out[cur] = "\n".join(buf)
    return out


def experience_text(resume: str) -> str:
    secs = resume_sections(resume)
    return "\n".join(v for k, v in secs.items() if "EXPERIENCE" in k or "WORK HISTORY" in k or "EMPLOYMENT" in k)


def features(resume: str, jd: str, title: str, file_ok: bool = True, include_boilerplate: bool = False) -> dict:
    """include_boilerplate=True reproduces Jobscan exactly (used for calibration); the gate uses False."""
    kws = extract_job_keywords(jd, title)
    m = match_resume(resume, [k for k in kws if k["tier"] == "jobscan" and (include_boilerplate or not k.get("boilerplate_only"))])

    def coverage(kind):
        rows = [k for k in m if k["kind"] == kind]
        if not rows:
            return 1.0, rows
        w = lambda k: (1 + math.log(k["jd_count"])) * (1 if k["required"] else 1)
        return sum(w(k) for k in rows if k["matched"]) / sum(w(k) for k in rows), rows

    exp = experience_text(resume)
    hard, hard_rows = coverage("hard")
    soft, soft_rows = coverage("soft")
    checks = {
        "title_match": title_in_resume(title, resume),
        "education_spelled_out": bool(_DEGREE_FULL.search(resume)),
        "experience_heading": 1.0 if _EXP_HEAD.search(resume) else (0.5 if re.search(r"^\s*#?\s*EXPERIENCE\s*$", resume, re.M) else 0.0),
        "date_format": bool(_GOOD_RANGE.search(exp)) and not _BAD_RANGE.search(exp),
        "file_type": file_ok,
    }
    words = len(re.findall(r"\b\w[\w'+#./-]*\b", resume))
    tips = {"summary": bool(_SUMMARY_HEAD.search(resume)), "measurable_results": measurable_count(resume) >= 5,
            "word_count": 400 <= words <= 1000}
    return {"hard": hard, "soft": soft, "search": sum(checks.values()) / len(checks), "tips": sum(tips.values()) / len(tips),
            "checks": checks, "tips_detail": tips, "words": words,
            "missing_hard": [k["skill"] for k in hard_rows if not k["matched"]],
            "missing_soft": [k["skill"] for k in soft_rows if not k["matched"]],
            "matched_hard": [k["skill"] for k in hard_rows if k["matched"]]}


def load_weights() -> dict:
    try:
        return json.loads(WEIGHTS_FILE.read_text())["weights"]
    except (OSError, ValueError, KeyError):
        return DEFAULT_WEIGHTS


def ats_score(resume: str, jd: str, title: str, file_ok: bool = True, weights: dict | None = None,
              include_boilerplate: bool = False) -> dict:
    f = features(resume, jd, title, file_ok, include_boilerplate)
    w = weights or load_weights()
    score = 100 * sum(w[k] * f[k] for k in ("hard", "soft", "search", "tips"))
    return {"score": round(score, 1), **f}
