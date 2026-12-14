"""Resume Builder (Agent 4a): tailors the user's VERIFIED records to one job, with zero fabrication by construction.

Division of labour (what the LLM may and may not write):
  - header, education, titles, organisations, dates, GPA ........ rendered from the profile, never by the LLM
  - skills section ............................................... deterministic: JD keywords that have evidence,
                                                                    then other evidenced skills; never by the LLM
  - which records / bullets to use, wording of each bullet, summary  LLM, as JSON, every bullet citing source ids
Every LLM bullet must pass
  1. verify.verify_bullet  (deterministic gate: numbers, tools, role, team, boundary, status, outcome, scope ...)
  2. entail.entail         (second model must quote the source for every claim; fails closed)
Failing bullets go back to the LLM with the exact issue (up to `rounds` rounds). Anything still failing is replaced
by the verbatim source bullet it cited, or dropped. The returned document therefore contains only text that passed
both checks or that the user wrote themselves.
JD keywords the profile cannot prove are returned as `gaps` ("only add if true"), never written in."""
from __future__ import annotations

from jarvis.resume.contact import resume_email as _resume_email
import json
import re

from jarvis.analysis.keywords import BY_NAME, _scan, extract_job_keywords
from jarvis.resume import entail as entail_mod
from jarvis.analysis.skills_dictionary import ABBREVIATIONS
from jarvis.resume.verify import (ACRONYM_SOURCES, GENERIC_SKILLS, IMPLIES, record_index, record_text, verify_bullet,
                                  verify_document)

FILLER_SKIP = GENERIC_SKILLS | {"dashboard", "programming", "integrations", "analytics", "data quality", "api", "rest",
                                "software", "applications", "web", "data", "cloud", "tools"}

BUILDER_PROMPT = """You are the Jarvis Resume Builder. You tailor a candidate's VERIFIED records to one job posting.
Hard rules - a separate checker rejects any bullet that breaks them:
- Every bullet rewrites one or more SOURCE bullets of ONE record and lists their ids in "source_ids".
- Use only facts in the cited bullets: no new numbers, tools, scope, users, outcomes, awards, or stronger role verbs.
  If the source says "supported", do not write "implemented"; if it says "co-developed" / "with a team", keep it.
- Respect each record's BOUNDARY note (things that are explicitly NOT claimed).
- In-progress records use present-progressive wording ("Developing", "Building").
- Mirror the job's wording ONLY where the source already proves it (e.g. the job says "REST APIs" and the source
  says "API"). Never add a job keyword the source does not contain.
- Strong, specific bullets: action verb first, 14-28 words, lead with what is most relevant to the job.
- Do not write the skills section, titles, dates, or education - those are rendered from the profile.
Return ONLY JSON:
{"summary": "<one or two sentences, only facts from the records>",
 "experience": [{"id": "<record id>", "bullets": [{"text": "...", "source_ids": ["<bullet id>", ...]}]}],
 "projects":   [ same shape ],
 "leadership": [ same shape ]}"""


# ---------------------------------------------------------------------------------------------------------- evidence
def evidence_from_profile(profile: dict) -> dict:
    """{skill: [{"id": record_id, "status"}]} from the records' own text - used when no curated evidence map exists."""
    ev: dict[str, list] = {}
    for r in record_index(profile).values():
        if r.get("visibility", "resume_ok") != "resume_ok" or r.get("status") == "planned":
            continue
        txt = record_text(r)
        found = set(_scan(txt)) | {a for a, pat in ACRONYM_SOURCES.items() if a in BY_NAME and re.search(pat, txt, re.I)}
        for skill in found:
            ev.setdefault(skill, []).append({"id": r["id"], "status": r.get("status", "completed")})
    return ev


def merged_evidence(profile: dict, curated: dict | None) -> dict:
    """Curated evidence map (if any) + what education records prove (degree field, completed coursework;
    current coursework as in_progress). Education-only skills are rendered under EDUCATION, not in the skills list."""
    ev = {k: list(v) for k, v in evidence_from_profile(profile).items()}      # every skill the records name
    for k, v in (curated or {}).items():                                       # + the hand-curated map (soft skills etc.)
        have = ev.setdefault(k, [])
        have += [x for x in v if not any(x.get("id") == y.get("id") for y in have)]
    for ed in profile.get("education", []):
        if ed.get("visibility", "resume_ok") != "resume_ok":
            continue
        for txt, st in ((ed.get("degree", ""), "completed"), (", ".join(ed.get("coursework_completed") or []), "completed"),
                        (", ".join(ed.get("coursework_current") or []), "in_progress")):
            for skill in _scan(txt):
                if not any(x["id"] == ed["id"] for x in ev.get(skill, [])):
                    ev.setdefault(skill, []).append({"id": ed["id"], "status": st})
    return ev


def _ev_name(skill: str, ev_low: dict) -> str | None:
    if skill.lower() in ev_low:
        return ev_low[skill.lower()]
    implied = next((v for k, v in IMPLIES.items() if k.lower() == skill.lower()), ())
    return skill if any(t.lower() in ev_low for t in implied) else None


def _surface(skill: str, corpus: str) -> str:
    """How the user's own records spell a skill ('GitHub Actions', not the dictionary's 'Github actions')."""
    sk = BY_NAME.get(skill)
    best = skill
    for _, pat in (sk.patterns if sk else []):
        m = pat.search(corpus)
        if m and any(ch.isupper() for ch in m.group(0)) and m.group(0).lower().rstrip("s") == skill.lower().rstrip("s"):
            return m.group(0)
    return best


def _usable(r: dict) -> bool:
    return r.get("visibility", "resume_ok") == "resume_ok" and r.get("status") in ("completed", "in_progress")


def evidence_pack(profile: dict, evidence: dict, jd_skills: list[str], max_records: int = 9) -> list[dict]:
    """The records the LLM may use, most job-relevant first."""
    want = {s.lower() for s in jd_skills}
    pack = []
    for group in ("experience", "projects", "leadership"):
        for r in profile.get(group, []):
            if not _usable(r) or not r.get("bullets"):
                continue
            skills = set(_scan(record_text(r)))
            score = len({s.lower() for s in skills} & want) + (1.5 if group == "experience" else 0)
            pack.append({"group": group, "score": score, "record": r})
    pack.sort(key=lambda x: -x["score"])
    keep = [p for p in pack if p["group"] == "experience"] + [p for p in pack if p["group"] != "experience"][:max_records]
    return keep


def _pack_text(pack: list[dict]) -> str:
    out = []
    for p in pack:
        r = p["record"]
        head = r.get("title") or r.get("name") or r["id"]
        org = r.get("organization") or r.get("subtitle") or ""
        out.append(f"## {p['group']} | id={r['id']} | {head} {('@ ' + org) if org else ''} | status={r.get('status')} | "
                   f"ownership={r.get('ownership', 'n/a')}")
        if r.get("tech"):
            out.append("tech: " + ", ".join(r["tech"]))
        if r.get("boundary"):
            out.append("BOUNDARY (not claimed): " + r["boundary"])
        for b in r.get("bullets", []):
            if b.get("status", "completed") != "planned" and b.get("resume_ok", True):
                out.append(f"- [{b['id']}] ({b.get('status', 'completed')}) {b['text']}")
    return "\n".join(out)


# ---------------------------------------------------------------------------------------------------------- prompt
def build_messages(job_title: str, keywords: list[dict], pack: list[dict], feedback: list[dict] | None = None,
                   previous: dict | None = None, guidance: list[str] | None = None) -> list[dict]:
    req = [k["skill"] for k in keywords if k.get("required")][:25]
    pref = [k["skill"] for k in keywords if not k.get("required")][:20]
    user = (f"JOB TITLE: {job_title}\nREQUIRED keywords: {', '.join(req) or '-'}\nPREFERRED keywords: {', '.join(pref) or '-'}\n\n"
            f"VERIFIED RECORDS:\n{_pack_text(pack)}")
    if guidance:
        user += "\n\nRESUME CHECKER NOTES from the last version (apply only where the records prove it):\n" + \
                "\n".join(f"- {g}" for g in guidance[:15])
    msgs = [{"role": "system", "content": BUILDER_PROMPT}, {"role": "user", "content": user}]
    if feedback and previous is not None:
        lines = [f"- [{f['where']}] \"{f['bullet']}\" -> {f['kind']}: {f['value']}" for f in feedback[:40]]
        msgs += [{"role": "assistant", "content": json.dumps(previous)[:12000]},
                 {"role": "user", "content": "The checker REJECTED these bullets. Rewrite ONLY from the cited source "
                                             "(or cite the right bullet ids, or drop the bullet). Return the full JSON again.\n"
                                             + "\n".join(lines)}]
    return msgs


def parse_draft(text: str) -> dict | None:
    d = entail_mod.parse_json(text)
    if not isinstance(d, dict):
        return None
    out = {"summary": str(d.get("summary") or "").strip()}
    for g in ("experience", "projects", "leadership"):
        out[g] = []
        for e in d.get(g) or []:
            if not isinstance(e, dict) or not e.get("id"):
                continue
            bl = []
            for b in e.get("bullets") or []:
                if isinstance(b, str):
                    bl.append({"text": b.strip(), "source_ids": []})
                elif isinstance(b, dict) and b.get("text"):
                    bl.append({"text": str(b["text"]).strip(), "source_ids": [str(x) for x in b.get("source_ids") or []]})
            out[g].append({"id": str(e["id"]), "bullets": bl})
    return out


# ---------------------------------------------------------------------------------------------------------- checks
def _bullet_issues(draft: dict, profile: dict, evidence: dict) -> dict[tuple, list[dict]]:
    recs = record_index(profile)
    res = {}
    for g in ("experience", "projects", "leadership"):
        for ei, e in enumerate(draft.get(g, [])):
            r = recs.get(e["id"])
            for bi, b in enumerate(e["bullets"]):
                if r is None:
                    res[(g, ei, bi)] = [{"kind": "unknown_record", "value": e["id"], "severity": "block"}]
                    continue
                iss = verify_bullet(b["text"], r, profile, evidence, b.get("source_ids") or None)
                if not b.get("source_ids"):
                    iss.append({"kind": "missing_source_ids", "value": "", "severity": "block"})
                res[(g, ei, bi)] = iss
    return res


def _source_for(r: dict, sids: list[str]) -> str:
    by = {b["id"]: b["text"] for b in r.get("bullets", [])}
    txt = [by[s] for s in sids if s in by]
    extra = [f"(record: {r.get('title') or r.get('name')} {('@ ' + r['organization']) if r.get('organization') else ''}; "
             f"status {r.get('status')}; ownership {r.get('ownership', 'n/a')})"]
    if r.get("tech"):
        extra.append("tech: " + ", ".join(r["tech"]))
    if r.get("boundary"):
        extra.append("NOT claimed: " + r["boundary"])
    return "\n".join(txt + extra)


def skills_section(keywords: list[dict], evidence: dict, profile: dict | None = None, limit: int = 22) -> tuple[list[str], list[dict]]:
    """Deterministic: evidenced hard-skill JD keywords first (required, then preferred), then other evidenced hard skills
    (no generic nouns). Names a broader chosen skill already covers are dropped (API inside 'REST APIs').
    Returns (skills, gaps); gaps = JD keywords the profile cannot prove."""
    ev_low = {k.lower(): k for k in evidence}
    corpus = "\n".join(record_text(r) for r in record_index(profile).values()) if profile else ""
    long_to_short = {v.lower(): k for k, v in ABBREVIATIONS.items()}
    chosen, gaps, gap_seen = [], [], set()
    for k in sorted(keywords, key=lambda k: (not k.get("required"),)):
        name = _ev_name(k["skill"], ev_low)
        if name:
            edu_only = all(ref["id"].startswith("edu.") for ref in evidence.get(name, [{"id": "x"}]))
            if name not in chosen and not edu_only and (BY_NAME.get(name) is None or BY_NAME[name].kind == "hard"):
                chosen.append(name)
        elif not k.get("boilerplate_only") and k.get("tier") != "mined":
            key = long_to_short.get(k["skill"].lower(), k["skill"]).lower()
            if key in gap_seen:
                continue
            gap_seen.add(key)
            gaps.append({"skill": k["skill"], "required": bool(k.get("required")), "kind": k.get("kind"), "tier": k.get("tier"),
                         "advice": "only add if true - nothing in your verified records shows it"})
    for name in sorted(evidence, key=lambda s: (-len(evidence[s]), s)):
        sk = BY_NAME.get(name)
        if name in chosen or name.lower() in FILLER_SKIP or (sk and sk.kind != "hard"):
            continue
        if all(ref["id"].startswith("edu.") for ref in evidence[name]):
            continue                          # degree names / coursework are shown under Education
        if sk and sk.tier == "mined" and not any(ch.isupper() for ch in _surface(name, corpus)[1:]):
            continue                          # mined filler ('Dashboard') unless the user writes it as a proper name
        if all(ref.get("status") != "planned" for ref in evidence[name]):
            chosen.append(name)
    keep = []
    for c in chosen:                          # a broader chosen name takes the narrower one's slot (API -> REST APIs)
        wider = next((o for o in chosen if o.lower() != c.lower() and re.search(rf"\b{re.escape(c.lower())}s?\b", o.lower())), None)
        x = wider or c
        if x not in keep:
            keep.append(x)
    keep = [c for c in keep if c.lower() not in FILLER_SKIP or any(c.lower() == k["skill"].lower() for k in keywords)]
    return [_surface(c, corpus) for c in keep[:limit]], gaps


# ---------------------------------------------------------------------------------------------------------- main loop
async def build(job_text: str, job_title: str, profile: dict, llm, judge=None, evidence: dict | None = None,
                rounds: int = 3, guidance: list[str] | None = None, family: str | None = None,
                role_variants: dict | None = None) -> dict:
    """llm / judge: async (messages) -> str. judge=None => review-level bullets cannot be confirmed and are reverted.
    family: role family (role_framing.FAMILIES); detected from the job title when omitted. role_variants: the user's
    gate-checked example bullets per family (private/role_variants.json -> ["variants"]).
    Returns {"draft", "skills", "gaps", "report", "rounds", "repairs", "log", "family"}."""
    from jarvis.resume import role_framing
    evidence = merged_evidence(profile, evidence)
    keywords = extract_job_keywords(job_text, job_title)
    pack = evidence_pack(profile, evidence, [k["skill"] for k in keywords])
    family = family or role_framing.family_of(job_title) or "swe"
    rplan = role_framing.plan(family, profile, evidence, variants=role_variants)
    rank = {rid: i for i, rid in enumerate(rplan["experience_order"] + rplan["project_order"])}
    pack.sort(key=lambda x: (x["group"] != "experience", -x["score"] + 0.5 * rank.get(x["record"]["id"], 99) / 10))
    guidance = role_framing.guidance(rplan) + list(guidance or [])
    recs = record_index(profile)
    log, draft, feedback, prev, failed = [], None, None, None, {}
    for rnd in range(1, rounds + 1):
        raw = await llm(build_messages(job_title, keywords, pack, feedback, prev, guidance))
        cand = parse_draft(raw)
        if cand is None:
            log.append({"round": rnd, "event": "unparseable LLM output"})
            continue
        draft = cand
        issues = _bullet_issues(draft, profile, evidence)
        blocks = {k: v for k, v in issues.items() if any(i["severity"] == "block" for i in v)}
        # entailment on every bullet that has no hard block (review-level ones included)
        items = []
        for (g, ei, bi), iss in issues.items():
            if (g, ei, bi) in blocks:
                continue
            e = draft[g][ei]
            items.append({"id": f"{g}:{ei}:{bi}", "bullet": e["bullets"][bi]["text"],
                          "source": _source_for(recs[e["id"]], e["bullets"][bi]["source_ids"])})
        verdicts = await entail_mod.entail(items, judge) if judge else \
            {it["id"]: {"ok": not any(i["severity"] == "review" for i in issues[tuple(_k(it["id"]))]),
                        "unsupported": ["no entailment model: review-level issue left unconfirmed"], "bad_quotes": []} for it in items}
        failed = dict(blocks)
        for it in items:
            v = verdicts.get(it["id"], {"ok": False})
            if not v["ok"]:
                key = tuple(_k(it["id"]))
                failed[key] = issues[key] + [{"kind": "entailment_failed", "value": "; ".join((v.get("unsupported") or []) +
                                              [f"bad quote: {x}" for x in v.get("bad_quotes", [])])[:300], "severity": "block"}]
        sm = verify_document({"summary": draft["summary"]}, profile, evidence) if draft.get("summary") else {"issues": []}
        log.append({"round": rnd, "bullets": len(issues), "blocked": len(blocks), "entail_failed": len(failed) - len(blocks),
                    "summary_issues": len(sm["issues"])})
        if not failed and not sm["issues"]:
            break
        feedback = [{"where": draft[g][ei]["id"], "bullet": draft[g][ei]["bullets"][bi]["text"][:160],
                     "kind": "; ".join(sorted({i["kind"] for i in v})), "value": "; ".join(str(i["value"])[:80] for i in v)[:240]}
                    for (g, ei, bi), v in failed.items()]
        feedback += [{"where": "summary", "bullet": i["bullet"], "kind": i["kind"], "value": str(i["value"])} for i in sm["issues"]]
        prev = draft
    if draft is None:
        draft = {"summary": "", "experience": [], "projects": [], "leadership": []}
    draft, repairs = repair(draft, profile, evidence, failed)
    skills, gaps = skills_section(keywords, evidence, profile)
    if not draft.get("summary"):
        fb = fallback_summary(profile, skills)
        if fb and not [i for i in verify_document({"summary": fb}, profile, evidence)["issues"] if i["severity"] == "block"]:
            draft["summary"] = fb
            repairs.append({"where": "summary", "action": "template summary from profile facts", "text": fb})
    final = {**draft, "skills": skills}
    report = verify_document(final, profile, evidence)
    return {"draft": final, "skills": skills, "gaps": gaps, "report": report, "rounds": len(log), "repairs": repairs, "log": log,
            "family": family,
            "keywords": keywords}


def _k(s: str) -> list:
    g, ei, bi = s.split(":")
    return [g, int(ei), int(bi)]


def repair(draft: dict, profile: dict, evidence: dict, failed: dict) -> tuple[dict, list[dict]]:
    """Replace every still-failing bullet with the verbatim source bullet it cited (if that passes the gate);
    otherwise drop it. Unknown records are dropped. A summary with any issue is dropped."""
    recs = record_index(profile)
    repairs, out = [], {"summary": draft.get("summary", "")}
    if out["summary"] and verify_document({"summary": out["summary"]}, profile, evidence)["issues"]:
        repairs.append({"where": "summary", "action": "dropped", "text": out["summary"][:160]})
        out["summary"] = ""
    def passes(b, r, key):
        return key not in failed and not any(i["severity"] == "block" for i in
                                             verify_bullet(b["text"], r, profile, evidence, b.get("source_ids") or None))
    used, seen = set(), set()
    for g in ("experience", "projects", "leadership"):            # pass 1: sources already covered by good bullets
        for ei, e in enumerate(draft.get(g, [])):
            r = recs.get(e["id"])
            for bi, b in enumerate(e["bullets"] if r else []):
                if passes(b, r, (g, ei, bi)):
                    used.update(b.get("source_ids") or [])
    for g in ("experience", "projects", "leadership"):
        out[g] = []
        for ei, e in enumerate(draft.get(g, [])):
            r = recs.get(e["id"])
            if r is None or not _usable(r):
                repairs.append({"where": e["id"], "action": "dropped record", "text": ""})
                continue
            bl = []
            for bi, b in enumerate(e["bullets"]):
                sig = (e["id"], tuple(sorted(b.get("source_ids") or [])), b["text"].lower()[:60])
                if passes(b, r, (g, ei, bi)):
                    if sig not in seen:
                        bl.append(b)
                        seen.add(sig)
                    continue
                orig = next((x for x in r.get("bullets", []) if x["id"] in (b.get("source_ids") or []) and x["id"] not in used
                             and x.get("status", "completed") != "planned"), None)
                if orig and not [i for i in verify_bullet(orig["text"], r, profile, evidence, [orig["id"]]) if i["severity"] == "block"]:
                    bl.append({"text": orig["text"], "source_ids": [orig["id"]], "verbatim": True})
                    used.add(orig["id"])
                    repairs.append({"where": r["id"], "action": "reverted to source", "text": b["text"][:160], "source": orig["id"]})
                else:
                    repairs.append({"where": r["id"], "action": "dropped bullet", "text": b["text"][:160],
                                    "why": "its source is already used by another bullet" if orig is None and b.get("source_ids") else "no valid citation"})
            if bl:
                out[g].append({"id": e["id"], "bullets": bl})
    return out, repairs


def fallback_summary(profile: dict, skills: list[str]) -> str:
    """Template summary used when the LLM's summary is dropped: only profile facts and evidenced skills."""
    ed = next((e for e in profile.get("education", []) if e.get("visibility", "resume_ok") == "resume_ok"), None)
    if not ed or not skills:
        return ""
    when = f" (expected {_mon(ed['end'])})" if ed.get("end_is_expected") and ed.get("end") else ""
    who = f"{ed.get('degree')} student at {ed.get('institution')}{when}" if ed.get("status") == "in_progress" else \
        f"{ed.get('degree')} graduate of {ed.get('institution')}"
    return f"{who} with hands-on work in {', '.join(skills[:4])}, and {skills[4] if len(skills) > 4 else 'related tools'}."


# ---------------------------------------------------------------------------------------------------------- render
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def _mon(d: str) -> str:
    m = re.match(r"^(\d{4})-(\d{2})", d or "")
    return f"{_MONTHS[int(m.group(2)) - 1]} {m.group(1)}" if m else (d or "")


def _dates(r: dict) -> str:
    s, e = _mon(r.get("start", "")), _mon(r.get("end", ""))
    if not e and s and (r.get("status") == "in_progress" or r.get("type") == "experience" and "end" in r):
        e = "Present"          # an experience record with end = null is a current job
    if r.get("end_is_expected") and e:
        e = f"Expected {e}"
    return f"{s} - {e}".strip(" -")


def render_text(doc: dict, profile: dict, target_title: str = "") -> str:
    """Plain-text, ATS-parsable resume. Every non-bullet line comes from the profile; the tagline names the TARGET
    role (an objective, not a claim of having held it)."""
    c = profile.get("contact", {})
    recs = record_index(profile)
    name = c.get("full_name") or c.get("name") or ""
    contact = " | ".join(x for x in (c.get("city") and f"{c.get('city')}, {c.get('state', '')}".strip(", ") or c.get("location"),
                                     c.get("phone"), _resume_email(profile), c.get("linkedin"), c.get("github")) if x)
    from jarvis.resume.ats_score import clean_title
    lines = [name.upper()] + ([clean_title(target_title).upper()] if target_title else []) + [contact, ""]
    if doc.get("summary"):
        lines += ["PROFESSIONAL SUMMARY", doc["summary"], ""]
    lines.append("EDUCATION")
    for ed in profile.get("education", []):
        if ed.get("visibility", "resume_ok") != "resume_ok":
            continue
        gpa = f" | GPA {ed['gpa']}" + (f"/{ed['gpa_scale']}" if ed.get("gpa_scale") else "") if ed.get("gpa") else ""
        lines.append(f"{ed.get('degree', '')}, {ed.get('institution', '')} | {_dates(ed)}{gpa}")
        cw = ed.get("coursework_completed") or ed.get("coursework_current")
        if cw:
            lines.append("Coursework: " + ", ".join(cw))
    lines.append("")
    if doc.get("skills"):
        lines += ["TECHNICAL SKILLS", ", ".join(doc["skills"]), ""]
    for g, head in (("experience", "PROFESSIONAL EXPERIENCE"), ("projects", "PROJECTS"), ("leadership", "LEADERSHIP")):
        if not doc.get(g):
            continue
        lines.append(head)
        for e in doc[g]:
            r = recs[e["id"]]
            if g == "projects":
                lines.append(f"{r.get('name', '')}" + (f" | {', '.join(r['tech'][:6])}" if r.get("tech") else "") +
                             (" | In progress" if r.get("status") == "in_progress" else ""))
            else:
                lines.append(f"{r.get('title', '')}, {r.get('organization', '')} | {r.get('location', '')} | {_dates(r)}".replace("|  |", "|"))
            lines += [f"- {b['text']}" for b in e["bullets"]]
        lines.append("")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


# ---------------------------------------------------------------------------------------------------------- builder <-> checker
async def build_and_check(job_text: str, job_title: str, profile: dict, llm, judge=None, reviewers=(), evidence: dict | None = None,
                          max_rounds: int = 4, inner_rounds: int = 2) -> dict:
    """Up to `max_rounds` Builder -> Checker iterations (user requirement: ATS >= 85, quality >= 93, each LLM >= 90).
    reviewers: async (prompt) -> str returning the checker's LLM-rubric JSON (different model families).
    Stops early when the gates pass, or when a round no longer improves the scores (the remaining gap is then caused
    by keywords the profile cannot prove - reported, never written in). Returns the best version."""
    from jarvis.resume import checker
    evidence = merged_evidence(profile, evidence)
    best, history, guidance = None, [], None
    for rnd in range(1, max_rounds + 1):
        built = await build(job_text, job_title, profile, llm, judge, evidence, inner_rounds, guidance)
        text = render_text(built["draft"], profile, job_title)
        scores = []
        for rv in reviewers:
            try:
                raw = await rv(checker.LLM_RUBRIC_PROMPT.replace("{jd}", job_text[:12000]).replace("{resume}", text))
                scores.append(float((entail_mod.parse_json(raw) or {}).get("overall")))
            except Exception:  # noqa: BLE001 - a missing review is a missing score, never a pass
                scores.append(None)
        rep = checker.check(text, job_text, job_title, profile, scores if reviewers else None, evidence)
        safe = built["report"]["ok"] or not built["report"]["blocks"]
        entry = {"round": rnd, "ats": rep["ats_match"], "jobscan_estimate": rep["jobscan_estimate"], "quality": rep["quality_combined"],
                 "quality_det": rep["quality_deterministic"], "llm": rep["quality_llm"], "passes": rep["passes"] and safe,
                 "fabrication_blocks": len(built["report"]["blocks"]), "repairs": len(built["repairs"])}
        history.append(entry)
        cand = {"built": built, "text": text, "check": rep, "round": rnd,
                "ats_ceiling": honest_ats_ceiling(text, job_text, job_title, built["keywords"], evidence)}
        key = (entry["passes"], rep["ats_match"], rep["quality_combined"] or rep["quality_deterministic"])
        if best is None or key > best["key"]:
            best = {**cand, "key": key}
        if entry["passes"]:
            break
        if len(history) >= 2 and (history[-1]["ats"], history[-1]["quality_det"]) <= (history[-2]["ats"], history[-2]["quality_det"]):
            break
        guidance = [f["fix"] for f in rep["fixes"] if f["section"] not in ("Header", "Education", "Experience")]
    best.pop("key", None)
    return {**best, "history": history, "gaps": best["built"]["gaps"],
            "ceiling_below_gate": best["ats_ceiling"] < checker.ATS_MIN,
            "unreachable_reason": None if best["check"]["passes"] else
            "gates not met without inventing facts; missing JD keywords with no evidence: " +
            ", ".join(g["skill"] for g in best["built"]["gaps"] if g["required"])[:400]}


def honest_ats_ceiling(resume_text: str, job_text: str, job_title: str, keywords: list[dict], evidence: dict) -> float:
    """Best ATS match reachable WITHOUT new facts: the resume plus every JD keyword the profile can prove, in the
    posting's own wording. If this is below the gate, no honest rewrite can pass - say so instead of inflating."""
    from jarvis.resume.ats_score import ats_score
    ev_low = {k.lower(): k for k in evidence}
    extra = [k["jd_forms"][0] for k in keywords if _ev_name(k["skill"], ev_low) and k.get("jd_forms")]
    return ats_score(resume_text + "\n" + ", ".join(extra), job_text, job_title)["score"]
