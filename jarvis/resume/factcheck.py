"""Truth check for resume bullets (deterministic, no LLM).

For a bullet and the profile records it cites, flag:
- numbers that are not in the sources (allowing number words and sums of stated numbers,
  e.g. 50+ SAP and 30+ LabWare -> 80+),
- technical terms / proper nouns not in the sources,
- status violations: completed-tense wording on in-progress or planned records.
Used by the Builder before showing a draft and by the Checker as its honesty gate.
"""
from __future__ import annotations

import itertools
import re

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20}
_NUM = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?:\+|%)?")
_TERM = re.compile(r"\b(?:[A-Z][A-Za-z0-9]*[A-Z0-9][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z]*)(?:[./+-][A-Za-z0-9]+)*\b")
_DONE_VERBS = re.compile(r"^(built|deployed|launched|shipped|delivered|implemented|developed|completed|achieved|reduced|increased)\b", re.I)
_SAFE_TERMS = {"AI", "ML", "API", "APIs", "UI", "US", "USA", "LLM", "LLMs", "PDF", "OCR", "QR", "RAG", "ATS"}


def numbers_in(text: str) -> set[float]:
    found = {float(n) for n in _NUM.findall(text)}
    for word, value in NUMBER_WORDS.items():
        if re.search(rf"\b{word}\b", text, re.I):
            found.add(float(value))
    return found


def check_bullet(bullet: str, source_texts: list[str], statuses: list[str], extra_terms: list[str] | None = None,
                 forbidden: list[dict] | None = None) -> list[dict]:
    if not source_texts:
        return [{"kind": "no_source", "value": "bullet cites no profile record"}]
    source = " ".join(source_texts + (extra_terms or []))
    src_nums = numbers_in(source)
    sums = {a + b for a, b in itertools.combinations(src_nums, 2)}
    issues = []
    for n in numbers_in(bullet):
        if n not in src_nums and n not in sums and not (1900 < n < 2100 and str(int(n)) in source):
            issues.append({"kind": "unsupported_number", "value": n})
    low = source.lower()
    for term in set(_TERM.findall(bullet)):
        parts = re.split(r"[/]", term)
        if term in _SAFE_TERMS or all(p.lower() in low or p in _SAFE_TERMS for p in parts if p):
            continue
        if term.split("-")[0].lower() in low:   # e.g. SHA-256-bound -> SHA-256
            continue
        issues.append({"kind": "unsupported_term", "value": term})
    # In-progress projects can have finished parts: past tense is fine only when the source
    # itself describes that part as done ("Implemented ...", "Built ...").
    source_done = any(_DONE_VERBS.search(t.strip()) or re.match(r"^(added|represented|distinguished)\b", t.strip(), re.I)
                      for t in source_texts)
    if statuses and all(s in ("in_progress", "planned") for s in statuses) and _DONE_VERBS.search(bullet.strip()) \
            and not source_done:
        issues.append({"kind": "status_violation", "value": bullet.split()[0]})
    if "planned" in statuses and len(set(statuses)) == 1:
        issues.append({"kind": "planned_work_on_resume", "value": "planned record used as experience"})
    for rule in forbidden or []:
        if re.search(rule["pattern"], bullet, re.I):
            issues.append({"kind": "forbidden_claim", "value": rule["pattern"], "why": rule["why"]})
    return issues
