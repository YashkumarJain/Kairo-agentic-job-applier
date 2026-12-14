"""Four-part bullet check (2026-11-23).

Every experience / project ENTRY on a resume should answer five questions across its bullets (owner's rule, 2026-11-23):
  problem  - what problem did you solve (why the work existed)
  built    - what exactly did you build, with which technologies or methods
  challenge- what made it technically hard (constraints, scale, safety, accuracy, integration)
  result   - what measurable or observable result it achieved
  role     - what YOUR part was (solo, led, co-developed with a team, which module you built)
and every single BULLET should open with a strong action verb and name a technology or method.

Deterministic and cheap: used (1) by compose.py to prefer complete bullets, (2) by the resume agent to report which
entries on the page miss a part and to ask the owner one question per missing part (answers become verified bullets
through the existing gap-question flow - nothing is invented here).
"""
from __future__ import annotations

import re

from jarvis.resume.factcheck import _SAFE_TERMS, _TERM

PARTS = ("problem", "built", "challenge", "result", "role")

# purpose / problem: "to <outcome verb>", "replacing manual ...", "so that ...", "instead of", "preventing ..."
_PROBLEM = re.compile(
    r"\b(to|so that|in order to)\s+(reduce|prevent|cut|avoid|replace|remove|eliminate|catch|detect|flag|automate|speed|"
    r"keep|protect|guide|direct|inform|answer|support|help|let|allow|enable|ensure|control|stop|block|validate|verify|"
    r"classify|predict|route|segregate|track|count|monitor|fix|resolve|recommend|rate|match|forecast)\b"
    r"|\b(replac(ed|ing)|reduc(ed|ing)|prevent(ed|ing)|avoid(ed|ing)|eliminat(ed|ing)|without manual|instead of|so that|"
    r"manual (steps|work|routing|review|process)|reducing manual|bottleneck|was not (technically )?possible|could not|"
    r"pain point|risk of)\b"
    r"|\bbecause\b|\bkept (getting|being|missing|losing)\b|\bno longer\b|\bwaiting\b|\bspent (hours|days|weeks)\b"
    r"|\bafter [^.;]{0,60}\b(took|spent|failed|missed|kept|produced|could not|couldn't)\b|^(fixed|solved|replaced|eliminated)\b"
    r"|\bcut(ting)? (manual|the time|review|inspection|prep)\b"
    r"|\bspen(t|d|ding) (hours|days|weeks)\b|\bto (address|solve|fix|end)\b|\b(solv(ed|ing)|address(ed|ing))\s+(the|a|an|their|our)?\s*"
    r"\w*\s*(problem|issue|gap|delay|backlog|bottleneck)\b|\b(by hand|manually|error-prone|took (hours|days|weeks))\b", re.I)

# what was built: a concrete artifact noun, or a named technology
_ARTIFACT = re.compile(
    r"\b(app|application|platform|pipeline|agent|agents|system|service|api|apis|workflow|dashboard|model|models|"
    r"module|tool|tools|server|extension|chatbot|database|schema|interface|scanner|counter|simulator|script|scripts|"
    r"classifier|recommender|engine|bot|front end|back end|backend|frontend|index|integration|test suite)\b", re.I)

# technical challenge: constraints, safety, scale, accuracy, real-time, integration across systems
_CHALLENGE = re.compile(
    r"\b(real-time|concurren\w*|atomic|encrypt\w*|aes-256|sha-256|hmac|oauth|row-level security|latency|scal\w+|"
    r"fallback|retr(y|ies)|idempot\w*|race|duplicate\w*|deduplicat\w*|validat\w*|guardrail\w*|injection|security|"
    r"parallel|stream\w*|sse|rate limit\w*|timeout\w*|deterministic|evaluat\w*|ragas|multi-agent|multi-step|ocr|"
    r"approval|human-in-the-loop|traceability|21 cfr|gxp|annex 11|integration point\w*|data flows|government-portal|"
    r"cross-validat\w*|imbalanc\w*|noise|augment\w*|contrastive|embedding\w*|retrieval|vector|graph traversal|"
    r"background subtraction|object detection|ci/cd|docker|kubernetes|cloud run|production|on-call|deploy\w*|"
    r"schema\w*|github actions|jwt|authentication|cross-validation|benchmark\w*)\b", re.I)

# result: a number, or an observable outcome word
_NUMBER = re.compile(r"\b\d[\d,.]*\s*(\+|%|x)?|\b(two|three|four|five|six|seven|eight|nine|ten|dozens|hundreds)\b|\btop\s+\d+\b", re.I)
_OUTCOME = re.compile(
    r"\b(adopted|accepted|won|winning|finish(ed)?|zero-finding|published|precision|recall|accuracy|faithfulness|"
    r"reduc(ed|ing)|increas(ed|ing)|improv(ed|ing)|saved|cut|blocked|prevented|passed|signed off|sign-off|went live|"
    r"in production|deployed for full use|used by|adopted by|replaced)\b", re.I)


# your role: who did the work and which part was yours
_ROLE = re.compile(
    r"\b(co-\w+|with (a|the|my) team|team of \w+|on a [\w-]+ team|led|owned|solo|independently|single-handedly|"
    r"end to end|end-to-end|as (the )?(qa partner|lead|owner|developer|engineer)|my (part|role)|contributed|collaborated|"
    r"built the|developed the|designed the|personally)\b", re.I)


# words and patterns that make a resume read as machine-written (owner 2026-11-23: "humanly, not AI-written")
AI_TONE = re.compile(
    r"\b(leverag\w+|spearhead\w*|utiliz(?:e|ed|es|ing)\b|harness\w*|seamless\w*|robust|cutting-edge|state-of-the-art|"
    r"innovative|synerg\w+|holistic|paradigm|delve\w*|showcas\w+|meticulous\w*|pivotal|transformative|"
    r"game-chang\w+|world-class|best-in-class|dynamic|passionate|results-driven|detail-oriented|"
    r"empower\w*|streamlin\w+ (?:the )?process\w*|drove (?:significant|substantial)|significantly|"
    r"tapestry|realm|landscape|ecosystem|unlock\w*|elevat\w+|fostered|orchestrated)\b|\u2014", re.I)


def ai_tone(text: str) -> list[str]:
    """Machine-sounding words in one bullet (empty = reads human)."""
    return sorted({m.group(0).lower() for m in AI_TONE.finditer(text or "")})


def _tech_terms(text: str) -> list[str]:
    return [t for t in _TERM.findall(text) if len(t) > 1] + [t for t in _SAFE_TERMS if re.search(rf"\b{re.escape(t)}\b", text)]


def parts(text: str, verbs: set[str] | None = None) -> dict:
    """Which of the four parts one bullet answers, plus verb / tech flags."""
    t = (text or "").strip().lstrip("-•* ").strip()
    if verbs is None:
        from jarvis.resume.quality_score import ACTION_VERBS as verbs  # lazy: avoids an import cycle
    first = (t.split() or [""])[0].lower().strip(",.;:")
    tech = _tech_terms(t)
    out = {
        "verb": first in verbs,
        "tech": bool(tech),
        "problem": bool(_PROBLEM.search(t)),
        "built": bool(_ARTIFACT.search(t)) or bool(tech),
        "challenge": bool(_CHALLENGE.search(t)) or len(set(tech)) >= 3,
        "result": bool(_NUMBER.search(t)) or bool(_OUTCOME.search(t)),
        "role": bool(_ROLE.search(t)),
    }
    return out


def bullet_bonus(text: str) -> float:
    """Ranking bonus for compose.py: complete bullets beat feature lists. Max 7.0 (keyword hits are 2.0 each)."""
    p = parts(text)
    s = 1.0 * p["problem"] + 0.5 * p["built"] + 1.0 * p["challenge"] + 1.5 * p["result"]
    if p["verb"] and p["tech"] and p["result"]:
        s += 2.0                       # the bullet formula: action verb + technology + outcome
    if not p["verb"]:
        s -= 1.0
    return s + 1.0 * (p["problem"] and p["result"]) + 0.5 * p["role"]


def entry_report(bullets: list[str], role: str | None = None, declared: list[str] | None = None) -> dict:
    """Union over one entry's bullets: which of the five parts the entry answers and which bullets break the formula.
    `role` is the record's own role line (e.g. 'Solo project'); the role part counts when the record states it.
    `declared`: parts answered by the owner's own story answers on this page (a story answer to "what made X hard?"
    answers 'challenge' even when its wording does not match the patterns above)."""
    per = [parts(b) for b in bullets]
    have = {k: any(p[k] for p in per) or k in (declared or []) for k in PARTS}
    have["role"] = have["role"] or bool((role or "").strip())
    weak = [i for i, p in enumerate(per) if not (p["verb"] and (p["tech"] or p["built"]))]
    return {"parts": have, "missing": [k for k in PARTS if not have[k]], "score": sum(have.values()),
            "weak_bullets": weak, "bullets": len(bullets)}


QUESTION = {
    "problem": "What problem did {name} solve - what was slow, manual, risky or missing before it?",
    "result": "What measurable result did {name} achieve? (a number, adoption, an outcome someone accepted - only if true)",
    "challenge": "What made {name} technically hard? (scale, accuracy, security, real-time, integrating systems...)",
    "built": "What exactly did you build in {name}, and with which technologies?",
    "role": "What was your role in {name}? (solo, led it, or which part you built in a team of how many)",
}


def questions(entries: list[dict], asked: set[str] | None = None, limit: int = 4) -> list[dict]:
    """One question per missing part, for entries that are on the page. entries: [{id, name, bullets: [text]}].
    The answer is saved through the existing gap flow as a verified bullet on that record (record_id is pre-filled)."""
    asked = asked or set()
    per = []
    for e in entries:
        rep = entry_report(e["bullets"], e.get("role"), e.get("declared"))
        qs = [p for p in ("problem", "result", "role", "challenge", "built")
              if p in rep["missing"] and f"{p}:{e['id']}".lower() not in asked]
        per.append([(e, p) for p in qs[:2]])           # at most two per entry, most important parts first
    out = []
    for rnd in range(2):                                 # round robin so every weak entry gets asked
        for lst in per:
            if rnd < len(lst):
                e, part = lst[rnd]
                out.append({"id": f"s{len(out)}", "skill": f"{part}:{e['id']}", "kind": "story", "part": part,
                            "record_id": e["id"], "requirement": QUESTION[part].format(name=e["name"])})
    return out[:limit]


def covers(text: str, declared: list[str] | None = None) -> set[str]:
    """The story parts one bullet answers (patterns + what the owner declared it answers)."""
    p = parts(text)
    return {k for k in PARTS if p[k]} | set(declared or [])


_STOP = set("a an the and or of to for in on with by from as at into that this their its was were is are be using used "
            "so each every per after before about over under via".split())


def _content(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9%+#]+", (text or "").lower()) if w not in _STOP and (len(w) > 2 or w[0].isdigit())}


def _facts(text: str) -> set[str]:
    """Distinctive figures: '91%', '8,000', '60' (single digits are too common to identify a fact)."""
    return {n.replace(",", "") for n in re.findall(r"\d[\d,.]*%?", text or "") if len(n.rstrip("%")) >= 2 or n.endswith("%")}


def same_fact(a: str, b: str) -> bool:
    """Two bullets of one entry that state the same achievement (live test 2026-11-26: '...reaching 91% validation
    accuracy' appeared twice in one project). Same figure + two more shared content words, or mostly the same words."""
    wa, wb = _content(a), _content(b)
    if not wa or not wb:
        return False
    j = len(wa & wb) / len(wa | wb)
    shared = _facts(a) & _facts(b)
    return j >= 0.5 or (bool(shared) and len((wa & wb) - shared) >= 2)
