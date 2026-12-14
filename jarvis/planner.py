"""Supervisor planning and the job-search agent's self-check loop (no LangGraph import, so it can be evaluated on its own).

    make_plan(query)          OpenAI (router task 'supervise'; if a fallback planner refuses, OpenAI re-checks with 'plan_check') reads the request and returns: in scope or not, which agents
                              run, and the structured search order. Worked examples teach it how to fill every field.
    normalize_search(search)  cleans the order: words like 'internship' / 'latest' are never roles, counts and date
                              windows are clamped, company names deduplicated.
    search_with_refine(...)   the job-search agent runs the search, then the model LOOKS AT THE RESULT; if it does not
                              answer the request (e.g. 0 jobs), the model changes one thing and searches again, up to
                              MAX_ATTEMPTS. Every attempt is returned for the trace.
The rule planner remains as the fallback when no model answers."""
from __future__ import annotations
import os

import json
import re
from typing import Any, Awaitable, Callable

from jarvis.llm import router

AGENTS = ("job_search", "knowledge", "job_analysis", "resume")
MAX_ATTEMPTS = 3

URL = re.compile(r"https?://\S+")


def parse_inputs(q: str) -> dict:
    out: dict[str, Any] = {}
    m = URL.search(q)
    if m:
        out["job_url"] = m.group(0).rstrip(").,")
    low = q.lower()
    r = re.search(r"(?:^|\n)\s*resume\s*[:\-]\s*\n?(.*?)(?=\n\s*(job( description)?|jd|posting)\s*[:\-]|\Z)", q, re.I | re.S)
    j = re.search(r"(?:^|\n)\s*(?:job( description)?|jd|posting)\s*[:\-]\s*\n?(.*?)(?=\n\s*resume\s*[:\-]|\Z)", q, re.I | re.S)
    if r and len(r.group(1)) > 200:
        out["resume_text"] = r.group(1).strip()
    if j and len(j.group(2)) > 200:
        out["job_text"] = j.group(2).strip()
    if "job_text" not in out and "resume_text" not in out and len(q) > 1500 and ("responsibilit" in low or "qualification" in low):
        out["job_text"] = q
    if "job_text" not in out and "resume_text" not in out and "job_url" not in out:
        # "Analyze this job posting: <a short posting>" (live test 2026-11-26: a 270-character posting got "no job posting
        # to analyze", because only "Job:" blocks over 200 characters or pastes over 1,500 counted as a posting)
        h = re.search(r"(?:analy[sz]e|check|review|screen|evaluate|look at)\s+(?:this|the|my|a)?\s*(?:job\s*|internship\s*)?"
                      r"(?:posting|description|jd|job|role|listing|opening)\s*[:\-]\s*\n?(.+)", q, re.I | re.S)
        body = (h.group(1).strip() if h else "")
        if len(body) >= 80 and POSTING_HINT.search(body):
            out["job_text"] = body
    return out


POSTING_HINT = re.compile(r"requirement|qualification|responsibilit|about the (role|job|team)|you will|we are looking|"
                          r"\b(intern|internship|engineer|scientist|analyst|developer)\b|experience (with|in)|must have|nice to have", re.I)


PLANNER_PROMPT = """You are the Jarvis supervisor. Jarvis is a job-search assistant for a student looking for internships and
early-career tech jobs in the U.S. Read the user's request (it may have typos) and plan which specialist agents run.

SCOPE. In scope: finding jobs or internships; questions about postings, companies' hiring, pay, locations, eligibility,
citizenship or visa sponsorship; ATS keywords, resumes, cover letters, applications and interviews for jobs; analyzing a
posting or a resume; greetings and "what can you do"; anything about a company or team that hires (its products,
founders, research, funding, customers, culture), because job postings describe this. Out of scope: anything else (weather, poems, general trivia,
homework, unrelated coding). For out of scope return {"in_scope": false, "agents": [], "reason": "..."}.

AGENTS
- job_search: find CURRENT openings (employer job boards + public internship lists).
- knowledge: answer from the knowledge base (857 real tech postings + a playbook on ATS matching, eligibility, resumes,
  job sources); set needs_live=true when the answer depends on current events or news.
- job_analysis: analyze ONE posting (pasted text, a URL, or the top job found by job_search): keywords + eligibility.
- resume: score / improve a resume the user pasted against a job.
Use the fewest agents. job_search before job_analysis when no posting is given. Greetings / "what can you do" -> knowledge.
BATCH MODE only when the user asks for a daily run, many jobs prepared at once, or resumes built for a list of jobs:
agents ["job_search"], search.batch=true, search.target (default 80), search.resumes (default 10).

FILLING "search" (for job_search)
- roles: the job titles or fields the user named ("software engineer", "data scientist", "machine learning engineer",
  "product manager"). If no role is named (e.g. "internships at Meta"), roles = []. NEVER put words like internship,
  intern, jobs, roles, openings, latest, new, summer 2027 into roles.
- employment_type: "internship" for intern / internship / co-op or when not said; "full-time" for full-time / new grad /
  entry level; "any" when they ask for both.
- companies: the exact company names named, typos fixed ("gogle" -> "Google", "meta" -> "Meta"); [] if none.
- location: the place named ("New York", "California", "Remote"); otherwise "United States".
- posted_within_days: "today" 1, "this week" 7, "this month" 30; default 30. "latest" / "newest" / "recent" / "new"
  are an ORDER, not a window: keep 30 (results always come newest first).
- limit: how many results they asked for ("the 4 latest" -> 4, "a few" -> 5); default 10; max 25. "the latest
  internship" (singular, no number) still means a list: use the default 10.
- exclude: words the user wants kept OUT of the results ("except PhD", "no research roles" -> ["phd", "research"];
  "not hardware" -> ["hardware"]); [] if none.
EXAMPLES
"Find the4 latest Internship at meta" -> {"in_scope": true, "agents": ["job_search"], "search": {"roles": [],
  "companies": ["Meta"], "employment_type": "internship", "location": "United States", "posted_within_days": 30, "limit": 4}}
"remote data science internships posted this week" -> roles ["data scientist"], location "Remote", posted_within_days 7
"ML engineer new grad roles at Nvidia or AMD" -> roles ["machine learning engineer"], employment_type "full-time",
  companies ["NVIDIA", "AMD"]
"is google hiring SWE interns for summer 2027?" -> job_search, roles ["software engineer"], companies ["Google"]
"latest internships at meta except for PhD students" -> roles [], companies ["Meta"], exclude ["phd"]
"Does Stripe sponsor visas for interns?" -> knowledge, needs_live true
"what does this posting require? https://jobs.lever.co/x/123" -> job_analysis
"hi, what can you do?" -> knowledge
"write me a poem about rain" -> {"in_scope": false, "agents": [], "reason": "not about jobs"}

Return ONLY JSON: {"in_scope": true|false, "agents": [...], "reason": "...", "needs_live": true|false,
 "search": {"roles": [], "employment_type": "internship", "location": "United States", "companies": [],
            "posted_within_days": 30, "limit": 10, "exclude": [], "batch": false, "target": 80, "resumes": 10}}"""

BATCH_RE = re.compile(r"\b(daily run|run (the )?daily|prepare (my )?applications?|build (the )?resumes? for|"
                      r"resumes? for (all|each|every|the top))\b", re.I)
GENERIC_ROLE = re.compile(r"\b(summer|fall|spring|winter|20\d\d|internships?|interns?|co-?ops?|jobs?|roles?|positions?|"
                          r"openings?|opportunit(?:y|ies)|latest|new|recent|any|all|the|some|few)\b", re.I)
OUT_OF_SCOPE = (("I'm Kairo" if os.environ.get("JARVIS_V3") else "I'm Jarvis") + ", a job-search assistant, so I can't help with that one. I can find internships and jobs "
                "(\"latest internships at Meta\"), answer questions about postings, eligibility and visa sponsorship, analyze a "
                "job posting, and score or tailor your resume for a specific job.")


def _num(pat: str, q: str, default: int, lo: int, hi: int) -> int:
    m = re.search(pat, q, re.I)
    return max(lo, min(hi, int(m.group(1)))) if m else default


def rule_plan(q: str, inputs: dict) -> dict:
    """Fallback when no model answers: keyword rules."""
    low = q.lower()
    if inputs.get("resume_text"):
        agents = (["job_analysis"] if inputs.get("job_text") or inputs.get("job_url") else []) + ["resume"]
    elif inputs.get("job_text") or inputs.get("job_url"):
        agents = ["job_analysis"]
    elif re.search(r"\b(find|search|show|list|any|get|latest|hiring)\b.*\b(jobs?|internships?|interns?|openings?|roles?|positions?)\b", low) or \
            (re.search(r"\b(jobs?|internships?|interns?|openings?|co-?ops?)\b", low) and
             not re.search(r"\b(how|why|explain|what (is|are|does)|does|do they|sponsor\w*|salary|pay)\b", low)):
        agents = ["job_search"] + (["job_analysis"] if re.search(r"analy|eligib|sponsor|keyword", low) else [])
    else:
        agents = ["knowledge"]
    live = bool(re.search(r"\b(latest|current|news|this week|today|recent|2026|2027)\b", low))
    batch = bool(BATCH_RE.search(q)) and not inputs.get("resume_text")
    if batch:
        agents = ["job_search"]
    role = re.findall(r"(software|machine learning|ml|ai|data|backend|frontend|full[- ]stack|forward deployed|security)\s*(?:engineer|scientist|developer)?", low)
    comp = re.search(r"\bat\s+([A-Z][\w&.-]*(?:\s+[A-Z][\w&.-]*)?)", q) or \
        re.search(r"\bat\s+(?!the\b|a\b|least\b)([a-z][\w&.-]*)(?=\s+(?:except|excluding|for|in|posted|with|that|which|this|now)\b|\s*[?.!]?\s*$)", q.strip(), re.I)
    return {"in_scope": True, "agents": agents, "reason": "rule planner (supervisor model unavailable)", "needs_live": live,
            "search": {"roles": [role[0] + " engineer"] if role else [],
                       "employment_type": "full-time" if "full-time" in low or "new grad" in low else "internship",
                       "location": "United States", "companies": [comp.group(1).strip().title()] if comp else [],
                       "exclude": [m.lower() for m in re.findall(r"\b(?:except|excluding|without|not for|no)\s+(?:for\s+)?(phd|research|hardware|undergrad\w*)", low)],
                       "posted_within_days": 30, "limit": _num(r"\b(\d{1,2})\b\s*(?:latest|newest|recent)?\s*(?:jobs|internships|roles|postings)?", q, 10, 1, 25),
                       "batch": batch, "target": _num(r"(\d{2,3})\s*(jobs|internships|roles|postings)", q, 80, 10, 150),
                       "resumes": _num(r"(\d{1,3})\s*(tailored\s+)?resumes?", q, 10, 0, 80)}}


def normalize_search(s: dict | None) -> dict:
    s = dict(s or {})
    roles = []
    for r in s.get("roles") or []:
        r = str(r).strip()
        if r and GENERIC_ROLE.sub(" ", r).strip(" ,.-"):
            roles.append(r)
    comps = list(dict.fromkeys(str(c).strip() for c in (s.get("companies") or []) if str(c).strip()))
    et = s.get("employment_type") if s.get("employment_type") in ("internship", "full-time", "any") else "internship"

    def clamp(v, lo, hi, d):
        try:
            return max(lo, min(hi, int(v)))
        except (TypeError, ValueError):
            return d
    excl = [str(x).strip().lower() for x in (s.get("exclude") or []) if str(x).strip()][:8]
    return {**s, "exclude": excl, "roles": roles[:3], "companies": comps[:10], "employment_type": et,
            "location": (s.get("location") or "United States").strip() or "United States",
            "posted_within_days": clamp(s.get("posted_within_days"), 1, 120, 30), "limit": clamp(s.get("limit"), 1, 25, 10)}


def _json(text: str) -> dict:
    t = (text or "").strip().strip("`")
    return json.loads(t[t.find("{"): t.rfind("}") + 1])


REFERS_BACK = re.compile(r"\b(does|is|can|will|would|did|do|was) (it|that|this|they)\b|\b(this|that|the|same) (job|role|posting|"
                         r"position|internship|opening|one)\b|\b(just|previously|earlier|already) analy[sz]ed\b|"
                         r"\b(for|about|of|from) (it|that one|this one)\b|\bit('s| is)\b", re.I)


def _earlier_posting(history: list[dict] | None) -> bool:
    return any(m.get("role") == "user" and (lambda p: p.get("job_url") or p.get("job_text"))(parse_inputs(m.get("content") or ""))
               for m in (history or []))


async def make_plan(query: str, history: list[dict] | None = None, memory: str = "") -> dict:
    """{'plan': {...}, 'planner': 'llm'|'rules', 'route': {...}|None, 'usage': {...}|None, 'inputs': {...}, 'error': str|None}
    memory: the user's long-term memory items (standing preferences from earlier sessions), applied to search filters."""
    inputs = parse_inputs(query)
    hist = "\n".join(f"{m['role']}: {m['content'][:300]}" for m in (history or [])[-4:])
    mem = f"Saved memory (the user's standing preferences from earlier sessions; apply them to search filters such as " \
          f"location unless this request overrides them):\n{memory[:1500]}\n\n" if memory else ""
    msgs = [{"role": "system", "content": PLANNER_PROMPT},
            {"role": "user", "content": f"{mem}Earlier turns:\n{hist or '(none)'}\n\nInputs detected: {sorted(inputs)}\n\nRequest:\n{query[:4000]}"}]
    r = await router.complete("supervise", msgs, max_tokens=500, temperature=0, json_mode=True)
    err = None
    try:
        plan = _json(r["text"])
        in_scope = plan.get("in_scope", True) is not False
        plan["agents"] = [a for a in plan.get("agents", []) if a in AGENTS]
        if in_scope and not plan["agents"]:
            raise ValueError("no valid agents")
        plan["in_scope"] = in_scope
        planner = "llm"
    except Exception as e:  # noqa: BLE001
        plan, planner, err = rule_plan(query, inputs), "rules", f"planner fallback: {type(e).__name__}"
    routes = [r.get("route")] if r.get("route") else []
    usage = [r["usage"]] if r.get("usage") else []
    if planner == "llm" and not plan["in_scope"] and (r.get("route") or {}).get("provider") != "openai":
        # a refusal is the costliest planning mistake (the paced eval showed the fast model refusing interview and news
        # questions), so a negative scope decision is re-checked by the stronger model before Jarvis refuses
        r2 = await router.complete("plan_check", msgs, max_tokens=500, temperature=0, json_mode=True)
        try:
            p2 = _json(r2["text"])
            p2["agents"] = [a for a in p2.get("agents", []) if a in AGENTS]
            if p2.get("in_scope", True) is not False and p2["agents"]:
                plan, plan["in_scope"] = p2, True
        except Exception:  # noqa: BLE001 - keep the first decision
            pass
        if r2.get("route"):
            routes.append(r2["route"])
        if r2.get("usage"):
            usage.append(r2["usage"])
    if not (inputs.get("job_url") or inputs.get("job_text")) and REFERS_BACK.search(query) and _earlier_posting(history):
        # a follow-up about the posting analyzed earlier ("does it sponsor visas?", "is that role remote?") needs the
        # job-analysis agent on that posting; neither planner model did this reliably (hard set, 2026-10-27)
        if "job_analysis" not in plan["agents"]:
            plan["agents"].insert(0, "job_analysis")
        plan["in_scope"] = True
    if inputs.get("resume_text") and "resume" not in plan["agents"]:
        plan["agents"].append("resume")
        plan["in_scope"] = True
    if inputs.get("resume_text") and (inputs.get("job_text") or inputs.get("job_url")) and "job_analysis" not in plan["agents"]:
        plan["agents"].insert(plan["agents"].index("resume"), "job_analysis")    # score against the analyzed posting
    rules = rule_plan(query, inputs)
    search = normalize_search({**rules["search"], **{k: v for k, v in (plan.get("search") or {}).items() if v is not None}})
    explicit_batch = bool(BATCH_RE.search(query)) and not inputs.get("resume_text")
    search["batch"] = bool(search.get("batch")) or explicit_batch
    if search["batch"]:
        plan["agents"] = ["job_search"]
        plan["in_scope"] = True
    plan["search"] = search
    return {"plan": plan, "planner": planner, "route": routes[-1] if routes else None, "routes": routes,
            "usage": usage[0] if usage else None, "usages": usage, "inputs": inputs, "error": err}


REFINE_PROMPT = """You are the Jarvis job-search agent checking your own search before answering.
You get the user's request, the search you just ran, and what it returned. Decide whether the results answer the request.
- Return {"done": true, "why": "..."} only when the results answer the request: at least as many matching jobs as the
  limit, or every useful change below was already tried. Fewer results than the limit is NOT done while
  posted_within_days < 60, unless the user asked for a recent window ("today", "this week", "past 3 days").
- Otherwise return {"done": false, "why": "...", "search": {...}} with the full corrected search. Change ONE thing per
  retry, in this order, skipping what was already tried or what the user explicitly asked for:
  1. fewer results than requested and posted_within_days < 60 -> posted_within_days 120 (many employers post once a season);
  2. a role that is too narrow or misspelled -> a broader role word; roles [] (any role) ONLY when a company was named;
  3. a company name that may be spelled differently by the employer -> the usual spelling;
  4. employment_type -> "any" only if the user did not say internship or full-time.
  A place the user named (city, state, "Remote") is never changed.
Never add a company the user did not ask for and never change what the user explicitly asked for.
Search fields: roles (list, [] = any role), employment_type (internship|full-time|any), location, companies (list),
posted_within_days (1-120), limit (1-25). Return ONLY JSON."""


def _summary(res: dict) -> str:
    jobs = res.get("jobs") or []
    lines = [f"{len(jobs)} results. {res.get('summary', '')[:300]}"]
    for j in jobs[:8]:
        lines.append(f"- {j.get('company')} | {j.get('title')} | {j.get('location')} | posted {j.get('posted')}")
    return "\n".join(lines)


RECENCY = re.compile(r"\b(today|yesterday|this week|this month|last week|past week|(?:past|last) \d+ (?:days?|weeks?|hours?)|"
                     r"\d+ days? ago)\b", re.I)
TYPE_SAID = re.compile(r"\b(intern(ship)?s?|co-?ops?|full[- ]time|new[- ]grad|entry[- ]level)\b", re.I)


def _same(a: str, b: str) -> bool:
    a, b = a.lower().strip(), b.lower().strip()
    return a[:4] == b[:4] or a in b or b in a


_PLACE_ALIASES = {"new york": ["new york", "nyc", "ny,", "manhattan", "brooklyn"], "san francisco": ["san francisco", "sf,", "bay area"],
                  "los angeles": ["los angeles", "la,", "santa monica", "culver city"], "seattle": ["seattle", "bellevue", "redmond"],
                  "washington": ["washington", "dc", "d.c."], "boston": ["boston", "cambridge, ma"]}
_SEASONS = re.compile(r"\b(winter|spring|fall|autumn|summer)\b", re.I)
_MONTHS = re.compile(r"\b(january|february|march|april|september|october|november|december)\b", re.I)   # a start month in the title
_MONTH_SEASON = {"january": "winter", "february": "winter", "march": "spring", "april": "spring", "september": "fall",
                 "october": "fall", "november": "fall", "december": "winter"}


def off_target(job: dict, place: str, query: str) -> str | None:
    """Why a result does not match what the user explicitly asked for (city / season / year), or None. Deterministic,
    so the self-check sees a real shortfall instead of counting wrong jobs."""
    loc = " ".join([str(job.get("location") or "")] + [str(x) for x in (job.get("locations") or [])]).lower()
    p = (place or "").lower().split(",")[0].strip()
    if p and p not in ("united states", "usa", "us", "remote", "anywhere"):
        keys = _PLACE_ALIASES.get(p, [p])
        if loc and not any(k in loc for k in keys):
            return f"not in {place}"
    title = (job.get("title") or "").lower()
    asked = {m.lower() for m in _SEASONS.findall(query or "")}
    said = {m.lower() for m in _SEASONS.findall(title)} | {_MONTH_SEASON[m] for m in _MONTHS.findall(title)}
    if asked and said and not (asked & said):
        return f"a {', '.join(sorted(said))} role, not {', '.join(sorted(asked))}"
    years = set(re.findall(r"\b(202\d)\b", query or ""))
    ty = set(re.findall(r"\b(202\d)\b", title))
    if years and ty and not (years & ty):
        return f"a {', '.join(sorted(ty))} role, not {', '.join(sorted(years))}"
    return None


def needs_check(args: dict, res: dict, query: str = "") -> bool:
    """Only spend a model call when the result looks wrong: nothing found, far fewer than asked, fewer than asked while
    a wider date window is still possible, or results from other companies."""
    jobs = res.get("jobs") or []
    exact = [j for j in jobs if "related_role" not in (j.get("warnings") or [])]
    if res.get("unread_total") and len(exact) >= min(args.get("limit", 10), 3):
        return False                                # the shortfall is pages not read in time, not a wrong search (a retry
    #                                                 would only re-read pages); live test 2026-11-27: ONE unread, off-role
    #                                                 result for "FDE internships at Palantir or Scale AI" ended the search
    jobs = exact
    if not jobs or len(jobs) < min(args.get("limit", 10), 3):
        return True
    if len(jobs) < args.get("limit", 10) and args.get("posted_within_days", 30) < 60 and not RECENCY.search(query):
        return True
    if args.get("companies"):
        wanted = {c.lower() for c in args["companies"]}
        return not any(any(w in (j.get("company") or "").lower() for w in wanted) for j in jobs[:5])
    return False


async def search_with_refine(query: str, args: dict, search_fn: Callable[[dict], Awaitable[dict]],
                             max_attempts: int = MAX_ATTEMPTS) -> dict:
    """Runs search_fn(args); while the result does not answer the request, asks the model what to change and retries.
    Returns {'result', 'args', 'attempts': [{'n', 'args', 'found', 'decision', 'why'}], 'llm': [routes], 'usage': [...]}"""
    attempts, routes, usage = [], [], []
    tried = []
    cur = normalize_search(args)
    res: dict = {}
    locked = [k for k, rx in (("posted_within_days", RECENCY), ("employment_type", TYPE_SAID)) if rx.search(query)]
    place_said = normalize_search(args)["location"].lower() not in ("united states", "usa", "us")
    if place_said:
        locked.append("location")
    kept: list[dict] = []
    for n in range(1, max_attempts + 1):
        res = await search_fn({k: cur[k] for k in ("roles", "employment_type", "location", "posted_within_days", "companies", "limit")})
        if kept:                                    # stricter earlier searches rank first; later ones only add to them
            seen = {j.get("job_id") for j in kept}
            res = {**res, "jobs": (kept + [j for j in res.get("jobs") or [] if j.get("job_id") not in seen])[:cur.get("limit", 10)]}
        moved = []
        if place_said or _SEASONS.search(query) or re.search(r"\b202\d\b", query):     # what the user said must hold
            good = []
            for j in res.get("jobs") or []:
                why = off_target(j, cur["location"] if place_said else "", query)
                (moved if why else good).append({**j, "off_target": why} if why else j)
            res = {**res, "jobs": good, "off_target": (res.get("off_target") or []) + moved}
            if "all_eligible" in res:    # the counts and the Jobs board follow the same rule as the list (live test 2026-11-26:
                #                          "4 eligible in California" next to "verified eligible 16" from other states)
                ae = [j for j in res["all_eligible"] if not off_target(j, cur["location"] if place_said else "", query)]
                un = [j for j in res.get("unread") or [] if not off_target(j, cur["location"] if place_said else "", query)]
                res = {**res, "all_eligible": ae, "eligible_total": len(ae), "unread": un, "unread_total": len(un)}
                # refill the list from the eligible jobs that DO match (live test 2026-11-27: "software engineering in
                # California" listed 1 job while 11 eligible California jobs were on the board - the search tool's first
                # 10 were mostly other states, the check removed them and nothing took their place)
                have = {j.get("job_id") for j in good}
                res["jobs"] = (good + [j for j in ae if j.get("job_id") not in have])[:cur.get("limit", 10)]
        if "all_eligible" in res:          # jobs kept from an earlier attempt are eligible too: one count for the whole list
            ids = {j.get("job_id") for j in res["all_eligible"]}
            extra = [j for j in res.get("jobs") or [] if j.get("job_id") not in ids
                     and not {"requirements_not_read", "related_role"} & set(j.get("warnings") or [])]
            if extra:
                res = {**res, "all_eligible": res["all_eligible"] + extra, "eligible_total": len(res["all_eligible"]) + len(extra)}
        kept = list(res.get("jobs") or [])
        tried.append(json.dumps({k: cur[k] for k in ("roles", "employment_type", "location", "posted_within_days", "companies")}, sort_keys=True))
        rec = {"n": n, "args": {k: cur[k] for k in ("roles", "employment_type", "location", "posted_within_days", "companies", "limit")},
               "found": len(res.get("jobs") or []), "off_target": [f"{j.get('company')}: {j.get('off_target')}" for j in moved][:8]}
        attempts.append(rec)
        if n == max_attempts or not needs_check(cur, res, query):
            rec["decision"] = "done" if not needs_check(cur, res, query) else "stop (attempt limit)"
            break
        msgs = [{"role": "system", "content": REFINE_PROMPT},
                {"role": "user", "content": f"User request: {query[:1500]}\n\nSearch run: {json.dumps(rec['args'])}\n\n"
                                            f"Result:\n{_summary(res)}\n\nSearches already tried: {tried}\n\n"
                                            f"Locked because the user said them explicitly (do not change): {locked or 'none'}"}]
        r = await router.complete("plan", msgs, max_tokens=400, temperature=0, json_mode=True)
        if r.get("route"):
            routes.append(r["route"])
        if r.get("usage"):
            usage.append(r["usage"])
        try:
            d = _json(r["text"])
        except Exception:  # noqa: BLE001 - no model answer: one deterministic widening, then stop
            d = {"done": False, "why": "model unavailable - widened to any role", "search": {**cur, "roles": []}} \
                if cur["roles"] and not res.get("jobs") else {"done": True, "why": "model unavailable"}
        rec["decision"], rec["why"] = ("done" if d.get("done") else "retry"), d.get("why", "")
        if d.get("done"):
            break
        nxt = normalize_search({**cur, **(d.get("search") or {})})
        if RECENCY.search(query):                    # what the user said explicitly is never changed by a retry
            nxt["posted_within_days"] = cur["posted_within_days"]
        if TYPE_SAID.search(query):
            nxt["employment_type"] = cur["employment_type"]
        if place_said:
            nxt["location"] = cur["location"]
        if cur["roles"] and not nxt["roles"] and not cur["companies"]:
            nxt["roles"] = cur["roles"]             # "any role anywhere" would no longer answer the request
        if cur["roles"] and res.get("jobs"):
            nxt["roles"] = cur["roles"]             # exact matches exist: a short list of the right roles beats a long wrong one
        orig = cur["companies"]                     # the agent may respell a company, never add or drop one
        nxt["companies"] = ([c for c in nxt["companies"] if any(_same(c, o) for o in orig)] or orig) if orig else []
        key = json.dumps({k: nxt[k] for k in ("roles", "employment_type", "location", "posted_within_days", "companies")}, sort_keys=True)
        if key in tried:
            rec["decision"], rec["why"] = "done", (rec.get("why") or "") + " (same search already tried)"
            break
        cur = nxt
    return {"result": res, "args": cur, "attempts": attempts, "llm": routes, "usage": usage}
