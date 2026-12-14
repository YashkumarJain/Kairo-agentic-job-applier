"""Agent 1 core: list many employer boards directly, filter deterministically, de-duplicate,
and report the honest count with coverage and blockers.

The LLM's job (in the agent layer) is only to turn the user's sentence into ``SearchCriteria``
and to pick extra companies; everything here is deterministic and testable.
"""
from __future__ import annotations

import functools
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .ats import parse_ats_url
from .connectors import SourceError, fetch_board
from .models import JobPosting
from .normalize import dedupe, dedupe_keys, norm

REGISTRY_PATH = Path(__file__).with_name("registry.json")

# Each family: EXACT terms (the role itself) and RELATED terms (neighbouring roles). Related titles are returned as
# labelled suggestions, never counted as matches, and dropped when the user says "only" (2026-10-27 review: Data
# Scientist matched Data Analyst Intern; Forward Deployed Engineer matched Solutions Engineer Intern).
ROLE_FAMILIES = {
    "software engineer": (["software engineer", "software engineering", "software developer", "swe", "backend", "back end",
                           "frontend", "front end", "full stack", "fullstack", "platform engineer", "developer"], []),
    "machine learning": (["machine learning", "ml engineer", "ml ", "ai/ml", "ai research", "ai engineer", "ai software",
                          "generative ai", "genai", "applied ai", "artificial intelligence", "deep learning",
                          "computer vision", "nlp", "llm", "applied scientist"], ["research engineer"]),
    "data science": (["data scientist", "data science"], ["data analyst", "analytics", "machine learning"]),
    "data engineering": (["data engineer", "data engineering"], ["analytics engineer"]),
    "technology consulting": (["consultant", "consulting", "technology risk", "it audit", "technology analyst"],
                              ["business analyst", "business systems"]),
    "forward deployed": (["forward deployed", "forward-deployed", "fde", "deployed engineer"],
                         ["deployment strategist", "solutions engineer", "customer engineer", "implementation engineer"]),
    "product management": (["product manager", "product management", "apm"], []),
    "robotics": (["robotics", "autonomy", "perception", "controls engineer"], []),
    # quantitative roles: 'quant' alone covers all three tracks; a named track stays that track
    "quant research": (["quantitative research", "quantitative researcher", "quant research", "quant researcher"], []),
    "quant trading": (["quantitative trading", "quantitative trader", "quant trading", "quant trader", "trader", "trading intern"], []),
    "quant developer": (["quantitative developer", "quant developer", "quantitative engineer", "quant dev"], []),
    "quant": (["quantitative research", "quantitative researcher", "quant research", "quant researcher", "quantitative trading",
               "quantitative trader", "quant trading", "quant trader", "trader", "trading intern", "quantitative developer",
               "quant developer", "quantitative engineer", "quant dev", "quantitative analyst", "quant analyst", "quant"], []),
}
ROLE_SYNONYMS = {k: v[0] + v[1] for k, v in ROLE_FAMILIES.items()}    # kept for callers that want the whole family

ROLE_ALIASES = {"ai": "machine learning", "ml": "machine learning", "artificial intelligence": "machine learning",
                "ai ml": "machine learning", "swe": "software engineer", "sde": "software engineer", "ds": "data science",
                "pm": "product management", "fde": "forward deployed", "data scientist": "data science",
                "data analytics": "data science", "ml engineer": "machine learning",
                "ai engineer": "machine learning", "software developer": "software engineer", "swe intern": "software engineer",
                "product manager": "product management", "data engineer": "data engineering",
                "robotics engineer": "robotics", "forward deployed engineer": "forward deployed",
                "quantitative": "quant", "quantitative finance": "quant", "quants": "quant",
                "quantitative research": "quant research", "quantitative researcher": "quant research", "quant researcher": "quant research",
                "quantitative trading": "quant trading", "quantitative trader": "quant trading", "quant trader": "quant trading",
                "trading": "quant trading", "trader": "quant trading",
                "quantitative developer": "quant developer", "quant dev": "quant developer", "quantitative engineer": "quant developer"}

US_STATES = ["alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "delaware", "florida",
             "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine",
             "maryland", "massachusetts", "michigan", "minnesota", "mississippi", "missouri", "montana", "nebraska",
             "nevada", "new hampshire", "new jersey", "new mexico", "new york", "north carolina", "north dakota", "ohio",
             "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina", "south dakota", "tennessee", "texas",
             "utah", "vermont", "virginia", "washington", "west virginia", "wisconsin", "wyoming"]
US_CODES = ["al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga", "hi", "id", "il", "in", "ia", "ks", "ky", "la", "me",
            "md", "ma", "mi", "mn", "ms", "mo", "mt", "ne", "nv", "nh", "nj", "nm", "ny", "nc", "nd", "oh", "ok", "or", "pa",
            "ri", "sc", "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv", "wi", "wy", "dc"]
US_CITIES = ["san francisco", "los angeles", "new york", "seattle", "austin", "boston", "chicago", "san jose", "palo alto",
             "mountain view", "sunnyvale", "menlo park", "redwood city", "santa clara", "san diego", "irvine", "denver",
             "atlanta", "dallas", "houston", "pittsburgh", "washington dc", "bellevue", "redmond", "cambridge",
             "santa monica", "oakland", "san mateo", "philadelphia", "miami", "salt lake city", "portland", "nyc", "sf"]
NON_US = ["london", "uk", "united kingdom", "canada", "toronto", "vancouver", "india", "bangalore", "bengaluru", "germany",
          "berlin", "ireland", "dublin", "france", "paris", "singapore", "japan", "tokyo", "australia", "sydney",
          "netherlands", "amsterdam", "poland", "spain", "israel", "brazil", "mexico", "romania", "china"]


@dataclass
class SearchCriteria:
    roles: list[str]
    employment_types: list[str] = field(default_factory=lambda: ["internship"])
    locations: list[str] = field(default_factory=lambda: ["United States"])
    work_arrangements: list[str] = field(default_factory=list)   # empty = any
    posted_within_days: int | None = None
    companies: list[str] = field(default_factory=list)            # empty = all registry boards
    target: int = 60


@functools.lru_cache(maxsize=20_000)
def _word_re(phrase: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(phrase.strip()) + r"(?![a-z0-9])")


def _contains(text: str, phrase: str) -> bool:
    return _word_re(phrase).search(text) is not None


_EMPLOYMENT_WORDS = re.compile(r"\b(summer|fall|spring|winter|20\d\d|internships?|interns?|co-?ops?|jobs?|roles?|positions?|"
                               r"openings?|opportunit(?:y|ies)|latest|new|recent|any|all)\b")


def _family(r: str):
    key = ROLE_ALIASES.get(r, r)
    if key in ROLE_FAMILIES:                       # exact family name first ('quant research' is not 'quant')
        return ROLE_FAMILIES[key]
    return next((v for k, v in ROLE_FAMILIES.items() if k in key or key in k), ([r], []))


def role_match_kind(title: str, roles: list[str]) -> str | None:
    """'exact' | 'related' | None. A role filter like 'internship' names no role at all (employment type is filtered
    separately), so it matches every title exactly; 'software engineer intern' still has to match 'software engineer'."""
    t = " " + norm(title) + " "
    if not roles or all(not _EMPLOYMENT_WORDS.sub(" ", norm(r)).strip() for r in roles):
        return "exact"
    related = False
    for role in roles:
        r = " ".join(_EMPLOYMENT_WORDS.sub(" ", norm(role)).split()) or norm(role)
        exact_terms, related_terms = _family(r)
        if any(_contains(t, norm(term)) for term in list(exact_terms) + _title_forms(r)):
            return "exact"
        related = related or any(_contains(t, norm(term)) for term in related_terms)
    return "related" if related else None


def role_match(title: str, roles: list[str]) -> bool:
    return role_match_kind(title, roles) == "exact"


_JOINED = {"frontend": "front end", "backend": "back end", "fullstack": "full stack"}
_SUFFIX = re.compile(r"\s+(developer|dev|engineer|engineering|programmer)$")


def _title_forms(r: str) -> list[str]:
    """'frontend developer' also matches 'Front End Engineer Intern' and 'Frontend Software Engineer'."""
    core = _SUFFIX.sub("", r)
    forms = {r}
    if core != r:
        forms |= {f"{core} {s}" for s in ("developer", "engineer", "engineering", "software engineer", "dev")}
    for a, b in _JOINED.items():
        forms |= {f.replace(a, b) for f in forms} | {f.replace(b, a) for f in forms}
    return sorted(forms)


_US_WORDS = ("united states", "usa", "us", "u s", "u s a")
# cities that exist on both sides; a bare name is ambiguous and needs a state or country to decide
_AMBIGUOUS = {"cambridge", "paris", "london", "portland", "birmingham", "manchester", "vancouver", "richmond", "athens",
              "dublin", "berlin", "toronto", "sydney", "melbourne", "hamburg", "florence", "rome", "naples", "waterloo"}


_NON_US_REGIONS = ["ontario", "british columbia", "quebec", "alberta", "manitoba", "nova scotia", "england", "scotland",
                   "wales", "northern ireland", "bavaria", "new south wales", "victoria australia"]


_STATES_LONGEST = sorted(US_STATES, key=len, reverse=True)      # 'west virginia' before 'virginia'
_DC = re.compile(r"\bwashington\s*,?\s*d\.?\s*c\b\.?|\bdistrict of columbia\b", re.I)


def _strip_state(p: str, state: str | None) -> str:
    """The place text without its US state name, so 'New Mexico' gives no 'Mexico' country signal."""
    return _word_re(state).sub(" ", p) if state and state != "washington dc" else p


@functools.lru_cache(maxsize=50_000)          # the same place strings repeat across thousands of postings
def place_parts(place: str) -> dict:
    """{'country': 'us'|'non_us'|None, 'state': state name|None, 'ambiguous': bool}. Precedence: an explicit country,
    then a US state (name or 2-letter code after a comma), then a city that only exists on one side. State names are
    matched as whole entities, longest first (West Virginia is not Virginia; Washington, DC is not Washington state).
    A US state together with a foreign country (after the state name is removed) is conflicting -> ambiguous."""
    p, low = norm(place), (place or "").lower()
    if _DC.search(low):
        state = "washington dc"
        p = _DC.sub(" ", low)
        p = norm(p)
    else:
        state = next((s_ for s_ in _STATES_LONGEST if _contains(p, s_)), None)
    m = re.search(r",\s*(" + "|".join(US_CODES) + r")\b(?!\.)", low)
    if not state and m:
        code = m.group(1)
        state = "washington dc" if code == "dc" else US_STATES[US_CODES.index(code)] if code in US_CODES[:-1] else None
    if any(_contains(p, x) for x in _US_WORDS):
        return {"country": "us", "state": state, "ambiguous": False}
    rest = _strip_state(p, state)
    non_us_country = [x for x in NON_US + _NON_US_REGIONS if x not in _AMBIGUOUS and _contains(rest, x)] or \
        re.findall(r",\s*(on|bc|qc|ab|mb|ns|nb|sk|nl|pe)\b", low)
    if non_us_country and state and state_named(p, state):
        return {"country": None, "state": None, "ambiguous": True}       # e.g. 'Albuquerque, New Mexico, Mexico'
    if non_us_country:
        return {"country": "non_us", "state": None, "ambiguous": False}
    if state:
        return {"country": "us", "state": state, "ambiguous": False}
    if any(_contains(p, c) for c in _AMBIGUOUS):
        return {"country": None, "state": None, "ambiguous": True}
    if any(_contains(p, x) for x in NON_US):          # only reached with no state, so 'mexico' here is the country
        return {"country": "non_us", "state": None, "ambiguous": False}
    if any(_contains(p, c) for c in US_CITIES):
        return {"country": "us", "state": next((st for st in US_STATES if any(_contains(p, c) for c in _cities_for_state(st))), None),
                "ambiguous": False}
    return {"country": None, "state": None, "ambiguous": False}


def state_named(p: str, state: str) -> bool:
    """True when the state is spelled out (not only a 2-letter code, which can be a foreign province or noise)."""
    return state == "washington dc" or _contains(p, state)


def location_status(job: JobPosting, wanted: list[str]) -> str:
    """matched | not_matched | unknown. Remote US roles match a United States search. A country named in the place beats
    a state, a state beats a city name (Cambridge, UK is not Massachusetts; Paris, Texas is in the United States)."""
    places = [x for p in (job.locations or [job.location]) if p for x in re.split(r"\s*[;|]\s*", p) if x.strip()]
    if not places:                     # 'Palo Alto, CA; Washington, DC; Seattle, WA' is several places, read one by one
        return "unknown"
    wanted_n = ["washington dc" if _DC.search(w or "") else norm(w) for w in wanted]
    if not wanted_n or any(w in ("any", "anywhere", "worldwide") for w in wanted_n):
        return "matched"
    unknown = False
    for place in places:
        p, parts = norm(place), place_parts(place)
        for w in wanted_n:
            if w in _US_WORDS:
                if parts["country"] == "us":
                    return "matched"
                if parts["ambiguous"] or p in ("remote",):
                    unknown = True
            elif w in US_STATES:
                if parts["country"] == "non_us":
                    continue
                if parts["state"] == w:
                    return "matched"
                if parts["state"] is None and any(_contains(p, c) for c in _cities_for_state(w)):
                    if parts["ambiguous"]:
                        unknown = True       # bare 'Cambridge': could be MA or UK
                    else:
                        return "matched"
            elif w == "washington dc":
                if parts["state"] == "washington dc":
                    return "matched"
            elif _contains(p, w):
                if parts["country"] == "non_us" and w in US_CITIES:
                    continue             # 'Cambridge' wanted (the MA city) but the place says UK
                return "matched"
    return "unknown" if unknown else "not_matched"


def _cities_for_state(state: str) -> list[str]:
    return {"california": ["san francisco", "los angeles", "san jose", "palo alto", "mountain view", "sunnyvale",
                           "menlo park", "redwood city", "santa clara", "san diego", "irvine", "santa monica",
                           "oakland", "san mateo", "sf", "bay area", ", ca"],
            "new york": ["nyc", "new york city", "brooklyn", "manhattan"],
            "washington": ["seattle", "bellevue", "redmond", "kirkland"],
            "texas": ["austin", "dallas", "houston", "plano"],
            "massachusetts": ["boston", "cambridge"]}.get(state, [])


def recency_status(job: JobPosting, days: int | None, today: date | None = None) -> str:
    if days is None:
        return "matched"
    if not job.posted_at:
        return "unknown"
    today = today or datetime.now(timezone.utc).date()
    try:
        posted = date.fromisoformat(job.posted_at[:10])
    except ValueError:
        return "unknown"
    if posted > today + timedelta(days=1) or posted.year < 2000:
        return "invalid_date"          # a future or implausible date is flagged, never shown as a verified recent posting
    return "matched" if posted >= today - timedelta(days=days) else "not_matched"


def _type_status(job: JobPosting, wanted: list[str]) -> str:
    if not wanted or job.employment_type in wanted:
        return "matched"
    if job.employment_type is None:
        # Internship and co-op postings virtually always say so in the title, so a
        # title without it is not an internship. Other types stay unknown.
        return "not_matched" if set(wanted) <= {"internship", "co-op"} else "unknown"
    return "not_matched"


def evaluate(job: JobPosting, c: SearchCriteria) -> dict:
    """Per-filter verdicts. A job is kept only if no hard filter is 'not_matched'."""
    # cheapest checks first; the first hard miss ends the evaluation (only the first failing filter is reported)
    checks = {"employment_type": _type_status(job, c.employment_types)}
    if checks["employment_type"] == "not_matched":
        return checks
    kind = role_match_kind(job.title, c.roles)
    checks["role"] = "matched" if kind == "exact" else "related" if kind == "related" else "not_matched"
    if checks["role"] == "not_matched":
        return checks
    checks["posted"] = recency_status(job, c.posted_within_days)
    if checks["posted"] == "not_matched":
        return checks
    checks["location"] = location_status(job, c.locations)
    if checks["location"] == "not_matched":
        return checks
    checks["work_arrangement"] = ("matched" if not c.work_arrangements or job.work_arrangement in c.work_arrangements
                                  else "unknown" if job.work_arrangement is None else "not_matched")
    # 'unknown' (e.g. type or date not stated) never counts as a match: such jobs are
    # reported separately for review instead of padding the verified count.
    return checks


def load_registry(path: Path = REGISTRY_PATH) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["boards"]


def add_boards_from_urls(urls: list[str], path: Path = REGISTRY_PATH) -> int:
    """Self-growing registry: remember every new ATS board seen in a link."""
    data = json.loads(path.read_text(encoding="utf-8"))
    known = {(b["ats"], b["token"].lower()) for b in data["boards"]}
    added = 0
    for url in urls:
        ref = parse_ats_url(url)
        if not ref or not ref.token or ref.kind == "workday":
            continue
        key = (ref.kind, ref.token.lower())
        if key not in known:
            data["boards"].append({"company": ref.token, "ats": ref.kind, "token": ref.token,
                                   "verified_on": None, "origin": "learned_from_link"})
            known.add(key)
            added += 1
    if added:
        path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return added


@dataclass
class SearchResult:
    jobs: list[JobPosting]
    checks: dict[str, dict]
    unknown: list[JobPosting]
    boards_checked: int
    boards_failed: list[dict]
    fetched: int
    duplicates_removed: int
    rejected: dict[str, int]
    learned_boards: list = field(default_factory=list)
    related: list = field(default_factory=list)        # neighbouring roles: suggestions, never counted as matches
    invalid_dates: list = field(default_factory=list)  # future / implausible posting dates: flagged, not "recent"
    timing: dict = field(default_factory=dict)         # measured seconds per phase (for the latency evaluation)

    def summary(self, target: int) -> str:
        n = len(self.jobs)
        msg = f"{n} verified matching jobs from {self.boards_checked} employer boards ({self.fetched} postings read, {self.duplicates_removed} duplicates removed)."
        if self.unknown:
            msg += f" {len(self.unknown)} more need review (posting date or type not stated)."
        if self.related:
            msg += f" {len(self.related)} related-role postings are suggestions only (not counted)."
        if self.invalid_dates:
            msg += f" {len(self.invalid_dates)} postings have an invalid posting date and were not counted as recent."
        if n < target:
            msg += f" Below the target of {target}: widen location, role, or date window, or add companies."
        slow = [f["company"] for f in self.boards_failed if f.get("reason") == "not_read_in_time"]
        broken = [f for f in self.boards_failed if f.get("reason") != "not_read_in_time"]
        if broken:
            msg += f" {len(broken)} boards could not be read."
        if slow:
            msg += (f" {len(slow)} slow boards were not read in time ({', '.join(slow[:5])}{'...' if len(slow) > 5 else ''});"
                    " a repeat search in the next few minutes includes them.")
        return msg


BOARD_BUDGET_S = float(__import__("os").environ.get("SEARCH_BOARD_BUDGET_S", "15"))


_INFLIGHT: dict[tuple, object] = {}          # board fetches still running from an earlier search (one per board)
_INFLIGHT_LOCK = threading.Lock()


def inflight_count() -> int:
    with _INFLIGHT_LOCK:
        return sum(1 for f in _INFLIGHT.values() if not f.done())


def _fetch_all(boards, fetch, search_text, workers, budget_s: float | None = None):
    """Reads boards in parallel within a time budget. Every board is reported exactly once: its jobs, or a failure
    ('not_read_in_time' for a board still loading when the budget ends - a visible coverage gap, never silently
    dropped). A board still loading keeps loading in the background so the board cache is warm for the next search;
    background work stays bounded: a board already being read by an earlier search is not read again (its running
    fetch is reused), and boards that never started are cancelled."""
    fetched, failed = [], []
    if not boards:
        return fetched, failed
    budget = BOARD_BUDGET_S if budget_s is None else budget_s
    pool = ThreadPoolExecutor(max_workers=workers)
    futures = {}
    with _INFLIGHT_LOCK:
        for k, f in list(_INFLIGHT.items()):
            if f.done():
                del _INFLIGHT[k]
        for b in boards:
            key = (id(fetch), b.get("ats"), b.get("token"), b.get("company"), search_text)
            f = _INFLIGHT.get(key)
            if f is None:
                f = pool.submit(fetch, b, search_text)
                _INFLIGHT[key] = f
            futures[f] = b

    def collect(fut, board):
        if fut.cancelled():
            failed.append({"company": board["company"], "ats": board["ats"], "reason": "not_read_in_time"})
            return
        try:
            fetched.extend(fut.result())
        except SourceError as exc:
            failed.append({"company": board["company"], "ats": board["ats"], "reason": exc.category})
        except Exception:  # never let one board break the search
            failed.append({"company": board["company"], "ats": board["ats"], "reason": "unexpected_error"})

    done: set = set()
    try:
        for fut in as_completed(futures, timeout=budget):
            done.add(fut)
            collect(fut, futures[fut])
    except FuturesTimeout:
        pass
    for fut, board in futures.items():          # anything as_completed did not hand out before the budget ended
        if fut in done:
            continue
        if fut.done():
            collect(fut, board)                  # finished right at the boundary: counted once, here
        else:
            failed.append({"company": board["company"], "ats": board["ats"], "reason": "not_read_in_time"})
    pool.shutdown(wait=False, cancel_futures=True)   # started fetches finish in the background and fill the cache
    return fetched, failed


def board_for(job: JobPosting) -> dict | None:
    """Registry entry for the ATS board behind a link, if it is one we can read directly."""
    ref = parse_ats_url(job.apply_url or job.source_url)
    if not ref or not ref.token:
        return None
    token = f"{ref.workday_host}/{ref.workday_site}" if ref.kind == "workday" else ref.token
    return {"company": job.company, "ats": ref.kind, "token": token, "verified_on": None, "origin": "learned_from_curated_list"}


FULL_LISTING_ATS = {"greenhouse", "lever", "ashby"}      # their APIs list every open job on the board


def run_search(c: SearchCriteria, boards: list[dict] | None = None, workers: int = 16, fetch=fetch_board,
               curated: list[JobPosting] | None = None, max_new_boards: int = 150) -> SearchResult:
    """1) read known boards, 2) take matching curated-list leads, 3) read the employer boards
    behind those leads directly, 4) de-duplicate (official copy wins) and filter."""
    boards = boards if boards is not None else load_registry()
    if c.companies:
        wanted = {norm(x) for x in c.companies}
        boards = [b for b in boards if norm(b["company"]) in wanted or norm(b["token"]) in wanted]
    search_text = " ".join(c.roles[:1])
    import time as _time
    t_start = _time.perf_counter()               # one board-reading budget shared by both phases
    fetched, failed = _fetch_all(boards, fetch, search_text, workers)
    timing = {"known_boards_s": round(_time.perf_counter() - t_start, 2), "known_boards": len(boards)}
    checked = len(boards)
    learned: list[dict] = []
    closed = 0
    if curated:
        leads = [j for j in curated if not any(v == "not_matched" for v in evaluate(j, c).values())]
        if c.companies:
            wanted = {norm(x) for x in c.companies}
            leads = [j for j in leads if norm(j.company) in wanted]
        known = {(b["ats"], b["token"].lower()) for b in boards}
        for job in leads:
            entry = board_for(job)
            if entry and (entry["ats"], entry["token"].lower()) not in known and len(learned) < max_new_boards:
                known.add((entry["ats"], entry["token"].lower()))
                learned.append(entry)
        t_l = _time.perf_counter()
        timing["lead_matching_s"] = round(t_l - t_start - timing["known_boards_s"], 2)
        more, more_failed = _fetch_all(learned, fetch, search_text, workers,
                                       budget_s=max(3.0, BOARD_BUDGET_S - (_time.perf_counter() - t_start)))
        timing.update(lead_boards_s=round(_time.perf_counter() - t_l, 2), lead_boards=len(learned))
        fetched.extend(more)
        failed.extend(more_failed)
        checked += len(learned)
        # a lead whose employer board was read in full but no longer lists it has closed
        failed_names = {(f["company"], f["ats"]) for f in failed}
        read_ok = {(b["ats"], b["token"].lower()) for b in boards + learned
                   if b["ats"] in FULL_LISTING_ATS and (b["company"], b["ats"]) not in failed_names}
        live_ids = {k for j in fetched for k in dedupe_keys(j) if k.startswith("ats|")}
        open_leads = []
        for job in leads:
            ref = parse_ats_url(job.apply_url or job.source_url)
            if ref and ref.job_id and (ref.kind, (ref.token or "").lower()) in read_ok and \
                    not any(k in live_ids for k in dedupe_keys(job) if k.startswith("ats|")):
                closed += 1
                continue
            open_leads.append(job)
        fetched.extend(open_leads)   # dedupe keeps the official ATS copy when both exist
    t_f = _time.perf_counter()
    unique, dupes = dedupe(fetched)
    kept, unknown, checks, rejected, related, invalid = [], [], {}, {}, [], []
    for job in unique:
        verdict = evaluate(job, c)
        checks[job.job_id] = verdict
        bad = [k for k, v in verdict.items() if v == "not_matched"]
        if bad:
            rejected[bad[0]] = rejected.get(bad[0], 0) + 1
        elif verdict.get("posted") == "invalid_date":
            invalid.append(job)
        elif verdict.get("role") == "related":
            if all(v == "matched" for k, v in verdict.items() if k != "role"):
                related.append(job)
        elif all(v == "matched" for v in verdict.values()):
            kept.append(job)
        else:
            unknown.append(job)   # nothing contradicts the search, but something is not stated
    kept.sort(key=lambda j: j.posted_at or "", reverse=True)
    if closed:
        rejected["closed_on_employer_board"] = closed
    related.sort(key=lambda j: j.posted_at or "", reverse=True)
    timing.update(dedupe_filter_s=round(_time.perf_counter() - t_f, 2), postings=len(fetched),
                  run_search_s=round(_time.perf_counter() - t_start, 2))
    result = SearchResult(kept, checks, unknown, checked, failed, len(fetched), dupes, rejected, related=related,
                          invalid_dates=invalid, timing=timing)
    result.learned_boards = [b for b in learned if not any(f["company"] == b["company"] and f["ats"] == b["ats"] for f in failed)]
    return result
