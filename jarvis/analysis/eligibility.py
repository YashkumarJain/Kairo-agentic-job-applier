"""Agent 2 eligibility check: find hard requirements in a posting and compare them with the
candidate's confirmed answers. Deterministic rules, every finding carries the exact quote.

Learned from the calibration set: 6 of 10 real postings had blockers that Jobscan ignores
(ITAR / U.S.-person export control, 'no sponsorship incl. CPT/OPT', 'authorized for any employer
without sponsorship', required graduation year, undergraduate-only).

This is a screening aid, not legal advice: wording like 'without sponsorship' can depend on the
employer's interpretation, so findings carry a confidence and the user can override per job.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september",
                                      "october", "november", "december"], start=1)}
SEASON_MONTH = {"spring": 5, "summer": 8, "fall": 12, "autumn": 12, "winter": 12}


@dataclass
class Finding:
    rule: str            # e.g. citizenship_required
    severity: str        # block | warn | info
    confidence: str      # high | medium
    quote: str
    explanation: str


_ABBR = re.compile(r"\b(?:[A-Za-z]\.){2,}|\b(?:e\.g|i\.e|etc|incl|approx|vs|No|Inc|Jr|Sr|St|Dr|Mr|Ms)\.")


def _sentences(text: str) -> list[str]:
    # protect abbreviations so "To conform to U.S. Government export regulations" stays one sentence (it used to be cut
    # at "U.S." and the finding quoted half a sentence)
    prot = _ABBR.sub(lambda m: m.group(0).replace(".", "\u2024"), text)
    parts = [p.strip(" -•*·\t") for p in re.split(r"(?<=[.!?])\s+(?=[A-Z(\-•])|\n+", prot)]
    parts = [p.replace("\u2024", ".") for p in parts if len(p) > 3]
    merged = []
    for p in parts:      # a line that ends in 'U.S.' continues on the next ('must be a U.S.' / 'Citizen.')
        if merged and re.search(r"\bU\.S\.?$", merged[-1]) and re.match(r"^\W*(citizen|person|national|permanent)", p, re.I):
            merged[-1] = merged[-1] + " " + p
        else:
            merged.append(p)
    parts = merged
    out, i = [], 0
    while i < len(parts):
        p = parts[i]
        # a short heading such as 'Security Clearance:' or 'ITAR REQUIREMENTS' belongs to the next sentence
        if i + 1 < len(parts) and len(p) < 60 and (p.endswith(":") or p.isupper()):
            p = p + " " + parts[i + 1]
            i += 1
        out.append(p)
        i += 1
    return out


def _quote(s: str) -> str:
    return s[:300]


_NEG = r"(?:not|no|cannot|can ?not|can'?t|unable|unavailable|won'?t|will not|without|does not|do not|don'?t|doesn'?t|regrets?|isn'?t|aren'?t|never)"
_US = r"U\.?S\.?A?\.?"
# Retrained 2026-10-20 on 7,412 real postings (training/public/eval_eligibility.py, gold set eligibility_gold.json).
RULES = [
    ("citizenship_required",
     rf"must (either |also )?be (a |an )?(\(?[ivx0-9]{{1,3}}\)\s*)?[\"“']?{_US} (citizen|person|national)|"
     rf"\b(ITAR|export)\b[^.]{{0,200}}\bmust\b[^.]{{0,80}}\b(citizen|{_US} persons?|permanent residen)|\byou are a {_US} citizen|limited to {_US} citizens|"
     rf"{_US} citizens?(hip)?,? (or |and |, )?(a )?(lawful )?(U\.?S\.? )?permanent residen|"
     rf"{_US} citizen(ship)?\b[^.]{{0,80}}\b(required|only|must)\b|permanent work authori[sz]ation|"
     rf"(only|limited) to (individuals|persons|candidates|those)[^.]{{0,60}}{_US} persons?|only (hire|employ|consider)[^.]{{0,40}}{_US} (persons?|citizens?)|"
     rf"requir\w*[^.]{{0,40}}[\"“']?{_US} persons?[\"”']? status|\bITAR\b[^.]{{0,60}}\b(must|required|requirement)\b|"
     r"\b(security|secret|TS/SCI|top secret|government|DoD)\b[^.]{0,20}clearance|clearance[^.]{0,30}\b(TS/SCI|secret|DoD|SCI)\b|"
     rf"{_US} persons? (status )?(is |are )?(required|only)|\brequires? {_US} citizenship\b|{_US} (citizenship|permanent residency|green card)[^.]{{0,20}}\b(is )?required\b|\blimited to [\"“']?protected individuals|\bonly (individuals|persons|candidates|applicants|those)[^.]{{0,40}}\b{_US} persons?\b[^.]{{0,80}}\beligible\b|"
     rf"(contingent (up)?on|requires?|must)[^.]{{0,60}}\b(status of|be|as) an? {_US} person|(unable|not able|cannot|will not|won'?t|does not|not) (to )?sponsor.{{0,50}}export (control )?licen|"
     rf"\bonly {_US} (citizens?|persons?)\b(?! (and|or) (non|foreign))|^\W*([\w ]{{0,30}}:\s*){_US} citizens?(hip)?\W*$|^\W*([\w ]{{0,25}}:\s*)?{_US} citizen(ship)? (with|and|is required|required|only)\b",
     "block", "high", "Requires U.S. citizenship / permanent residency, U.S.-person status (export control) or a government "
                      "security clearance. F-1 status does not qualify."),
    ("no_sponsorship_incl_cpt_opt",
     rf"sponsor\w*[^.]{{0,200}}\b(STEM OPT|OPT|CPT|F-1)\b|(unable to|cannot|can ?not|will not|do(es)? not) (accommodate|accept|support|consider)[^.]{{0,80}}\b(CPT|OPT|student work authori\w*|F-1)\b|\b(OPT|CPT)\b[^.]{{0,120}}(not|no)\b[^.]{{0,40}}(support|eligible|accepted)",
     "block", "high", "Excludes work authorization that needs employer paperwork, explicitly including CPT/OPT."),
    ("no_sponsorship_now_or_future",
     rf"(sponsor\w*|visa support)[^.]{{0,150}}(now or in the future|now or future|current or future|"
     rf"present or future|at any time)|(now or in the future|current or future|present or future)[^.]{{0,40}}(sponsor|visa)|"
     rf"(support|provide|offer)\w* future (H-?1B |visa |immigration |employment )?sponsorship|"
     rf"future (visa |immigration |work authori[sz]ation )?sponsorship[^.]{{0,40}}(unavailable|not (be )?(available|offered|provided))|"
     rf"indefinite (U\.?S\.? )?(work|employment) authori[sz]",
     "block", "high", "Will not sponsor now or in the future; you will need sponsorship later."),
    ("no_sponsorship_any_employer",
     r"authori[sz]ed to work[^.]{0,80}for any employer[^.]{0,40}without[^.]{0,20}sponsorship|"
     r"(cannot|can not|will not|won'?t|unable to|not able to|do(es)? not|not)\s+(transfer (nor|or) )?(provide |offer )?sponsor|"
     r"not (be )?eligible for (new )?(visa |immigration |employment |work )?sponsorship|\bno (employment |work )?visa sponsorship|\bno sponsorship\b|\bno ((H-?1-?B|visa|immigration|employment|work|green card)[ /-]*){1,3}sponsorship|"
     r"sponsorship[^.]{0,40}\b(is|are|will) not (be )?(available|offered|provided)|\b(visa |immigration |employment |work )+sponsorship (is )?not (offered|provided|available|supported)\b|"
     r"^\W*sponsorship not (offered|provided|available)\b|without the need for (employer|visa|employment)[^.]{0,20}sponsorship|"
     r"without (the need for |requiring |needing )?(any )?((future|current|present|company|employer|visa|immigration|employment)[ /-]+){0,3}sponsorship|does not (provide|offer) [^.]{0,40}sponsorship|"
     # fresh batch B01: 'is not offering visa sponsorship', 'does not currently provide employment sponsorship',
     # 'must not require sponsorship', 'authorization ... without restrictions'
     r"(unable|not able) to consider [^.]{0,40}\b(require|need)\w* (visa |employment |immigration )?sponsorship|sponsorship (will|would) not be considered|without requiring [^.]{0,40}\bto (commence or )?sponsor\b|sponsor an immigration case|not eligible for (candidates|applicants|individuals) (who )?(requir|need)\w* (visa |employment |immigration )?sponsorship|\bno\b[^.]{0,60}\bvisa sponsorship\b[^.]{0,40}\b(available|offered|provided)\b|^\W*(visa |immigration )?sponsorship\s*:\s*(not available|unavailable|none|no|n/?a)\b|"
     r"authori[sz]\w*[^.]{0,80}\bwithout (any )?restrictions?|full (U\.?S\.? )?work authori[sz]ation now and (in the )?future|unrestricted (U\.?S\.? )?(work|employment) authori[sz]",
     "block", "medium", "Will not sponsor a work visa. You are fine on CPT now, but you will need sponsorship after graduation, "
                        "so this usually rules the job out unless the employer confirms otherwise."),
]
_NEG_RE = re.compile(r"\b" + _NEG + r"\b", re.I)
_NEEDS_NEG = {"no_sponsorship_incl_cpt_opt"}   # now_or_future patterns carry their own negation   # 'we sponsor OPT now or in the future' is good news
SPONSORSHIP_OFFERED = re.compile(r"(open to|happy to|glad to|we (will|can|do)|able to) sponsor|\bprovides? (visa )?sponsorship|"
                                 r"(provide|offer)s? (support|assistance) for [^.]{0,30}\bvisas?\b|visa (support|assistance) (is )?(available|provided|offered)|"
                                 r"sponsorship (is )?(available|offered|provided)|we sponsor\b", re.I)
_UNDERGRAD = re.compile(r"(enrolled (in|for)|pursuing|working towards?|student in|enrollment in|candidates? for|in pursuit of|attending (school|college|university) for|"
                        r"in (the )?process of (obtaining|receiving|earning|completing)|^\W*undergrad(uate)? enrolled in) (an? )?(\S+ ){0,2}(undergraduate|bachelor'?s|"
                        r"associate'?s|b\.?s\b\.?|b\.?a\b\.?|bachelor of|four[- ]year)|rising (junior|senior|sophomore)s?|"
                        r"(enrolled|enrollment|pursuing|working towards?) (in )?(a |an )?four[- ]year (college |university )?(degree|program)|"
                        r"\b(be|are) an? (freshman|sophomore|junior|senior)\b|\bsophomore, junior,? (or|and) senior\b|"
                        r"\b(junior|senior|sophomore)[- ]status (college )?students?\b|^\W*(juniors|seniors|sophomores) working towards?\b|"
                        r"(penultimate|final|third|freshman|sophomore|junior|senior) year of (an? |your |their )?(undergraduate|undergrad\b|bachelor'?s|college)|"
                        r"enrollment in [^.]{0,60}\bbaccalaureate (degree )?program|"
                        r"\btowards? an? (four[- ]year,? )?(undergraduate|bachelor'?s) degree|"
                        r"\bpursuing or (recently )?(completed|completing|obtained|finished) an? (associate'?s?( or bachelor'?s)?|bachelor'?s|undergraduate)|"
                        r"\b(bachelor'?s|undergraduate) degree in progress\b|^\W*undergraduate (degree )?students?\b|\bundergraduate (degree )?students? (majoring|pursuing|enrolled|studying)\b|\bcurrent(ly)? (an? )?undergraduate (degree )?students?\b|\bbachelor'?s (degree )?candidates?\b|\bbachelor'?s degree\b[^.]{0,100}\((2nd|second|3rd|third|4th|fourth) year|\bas an? undergraduate\b|"
                        r"enrolled in,? or recently graduated from,? an? (bachelor|undergraduate)|graduating[^.]{0,80}\bwith an? (undergraduate|bachelor'?s) degree|"
                        r"\bentering (their |your )?(sophomore|junior|senior)( or (junior|senior))? year\b(?! or (beyond|above|higher|later|more))|^\W*(bachelor'?s|undergraduate) degree (expected|anticipated)\b|"
                        r"^\W*degree level\W+(freshman|sophomore|junior|senior)\b|"
                        r"undergraduate (students?|juniors?|seniors?|level program|program)|"
                        r"juniors? (and|or) seniors?(?!\s+(team|members?|staff|engineers?|leaders?|leadership|management|colleagues|developers|traders))|"
                        r"\b(current|rising|entering|in (their|your)) (sophomore|junior|senior) year\b|\bcurrent (sophomore|junior|senior)s?\b|"
                        r"(scheduled|expected|working) to (obtain|earn|complete|receive) an? (bachelor'?s|undergraduate)|"
                        r"^\W*pursuing an? (bachelor'?s|undergraduate)|enrolled as an? (sophomore|junior|senior)|"
                        r"\b(be|are) an? (current )?undergraduate\b|^\W*([\w' ]{0,30}:\s*)?(expected|anticipated) (an? )?(bachelor'?s|undergraduate) degree|"
                        r"\bprogress (towards?|to) an? (bachelor'?s|undergraduate)|\(undergraduate[- ]level\)|"
                        r"^\W*([\w /&-]{0,40}:\s*)?undergraduates? (working|studying|pursuing)\b|\b(freshman|sophomore) (students?|standing)\b|"
                        r"^\W*(seeking|working on|studying for) an? (bachelor'?s|undergraduate|b\.?s\.?\b)|\bcompletion of (your |their )?(freshman|sophomore|junior) year\b|"
                        r"^\W*([\w ]{0,30}:\s*)?(freshman|sophomore|junior|senior)s?\s*(or|and|,|/)\s*(freshman|sophomore|junior|senior)s? (pursuing|enrolled|students?|standing|year)\b", re.I)
_HIGH_SCHOOL = re.compile(r"\bhigh[- ]school (students?|internship|juniors?|seniors?|graduates? (in|of) 20\d\d)\b|"
                          r"currently (enrolled )?in high school|graduating (from )?high school", re.I)
_GRAD_OK = re.compile(r"master|post-?graduate|\bor advanced\b|(?<!under)graduate (student|degree|program|level)|(?<!under)graduate students?|(?<!under)graduate,|advanced degree|\bms\b|m\.s\.|phd|"
                      r"ph\.d|(degree|bachelor'?s|b\.?s\.?|program|level)\)?[^.,;]{0,12}\bor (higher|above|greater)\b|\(or (higher|above|greater)\)|doctoral|doctorate", re.I)
_PHD_ONLY = re.compile(r"(pursuing|enrolled (full[- ]time )?in|candidate for|working towards?|in the process of (obtaining|completing|earning)),?( or (recently )?(completed|obtained|earned|holding|hold))? (an? )?(\w+ ){0,2}(phd|ph\.d\.?|doctoral)|^\W*current (phd|ph\.d\.?)\b,?|graduating with an? (phd|ph\.d\.?|doctora\w*)|\bpursuit of an? (phd|ph\.d\.?|doctora\w*)|must have (received|earned|completed) (their |a |an )?(phd|ph\.d\.?|doctora\w*)|soon[- ]to[- ]be[- ]completed (phd|ph\.d)|\b(phd|ph\.d\.?|doctoral) (students?|candidates?)\b|\brecent (phd|ph\.d\.?|doctoral) (graduate|recipient)|^\W*((minimum|basic|required)[\w ]{0,20}:\s*)?(phd|ph\.d\.?|doctoral|doctorate)[- ]level degree\b", re.I)
_PAY = re.compile(r"\$\s?\d|hourly|per hour|/hr\b|compensation|pay (rate|range)|salary", re.I)
_EXPORT = re.compile(r"export[- ]control|\bITAR\b|(?-i:\bEAR\b)|export administration regulations|export licen", re.I)
_ALT_PATH = re.compile(r",? or (demonstrated|equivalent|comparable) (\w+ ){0,2}(experience|skills?|abilit\w+|background|work|proficiency)", re.I)
_MAX_FT_MONTHS = re.compile(r"(no more than|less than|fewer than|at most|maximum of) (\d+) months of (prior |relevant )?(full[- ]time |professional |work )+(work )?experience", re.I)
_MAX_FT = re.compile(r"(no more than|less than|fewer than|under|at most|maximum of) (\d+|one|two|three|four|five) years? of (relevant )?"
                     r"(full[- ]time|professional|industry|work)[^.]{0,30}experience|(\d+) years? or less of (full[- ]time|professional) "
                     r"(work )?experience", re.I)
_PRIOR_INTERN = re.compile(r"(at least (one|1)|a|one or more) (previous|prior) (software (engineering|development) |engineering |technical )?"
                           r"(internship|co-?op)|prior internship experience|\bat least (\d+|one|two|three) (months?|weeks?) of (previous |prior )?(relevant )?(internship|co-?op)|previous (software (engineering|development) )?internship(?!\s+projects)|"
                           r"^\W*(prior|previous) (related |relevant )?(internship|co-?op)\b(?!\s+projects)|^\W*you have (prior |previous )?internship or co-?op experience", re.I)
_CPT_OK = re.compile(r"(F-1|international) students?[^.]{0,40}(are )?eligible[^.]{0,40}\b(CPT|curricular practical training)\b|"
                     r"\bCPT\b[^.]{0,30}(is |are )?(accepted|supported|welcome|eligible)", re.I)
_LOCAL_ONLY = re.compile(r"(candidates|applicants) must (be local|live|reside)|\b(students|candidates|applicants) who are local to\b|\bmust (live|reside|be) local\b|local candidates only|must (live|reside) (in|within|near)|"
                         r"^\W*(be |must be )?local to\b|not within (a )?(reasonable )?commut\w* distance[^.]{0,80}not be considered|"
                         r"must (be|live) within (a )?(reasonable )?commut|based within (a )?(reasonable )?commut\w* distance|"
                         r"reside within (a )?(reasonable )?commut|must (be|live|reside) (in|within) (a )?(reasonable )?commut|"
                         r"must be located (near|in|within)|(must|be) able to commute to|^\W*(must be )?commutable to\b", re.I)
_GPA = re.compile(r"(minimum|cumulative|overall)?\s*GPA (of )?(\d\.\d+)\s*(or (above|higher|better)|\+|minimum)?|"
                  r"(?<![/\d.])(?<!on )(?<!of )(?<!on a )(?<!out of )(\d\.\d+)(?:\s*/\s*\d\.\d+)?\+? (cumulative )?GPA", re.I)
_SCHOOL_ONLY = re.compile(r"(must be|current(ly)?)[^.]{0,60}\bstudents? (at|of) (the )?(University|College|Institute) of [A-Z]|"
                          r"(must be|current(ly)?)[^.]{0,60}\bstudents? (at|of) (the )?(?!an? |any )([A-Z][\w&.'-]*\s+){1,4}(University|College|Institute)\b|"
                          r"(?i:must be|currently) (currently )?enrolled at (?!an? |any |the time|least|accredited)[A-Z][\w&'-]*( [A-Z][\w&'-]*){0,3}\b|"
                          r"\bone of [^.]{0,30}\bpartner (institutions|schools|universities|campuses)|"
                          r"(?i:currently enrolled) (?!(?i:undergrad\w*|graduate|full|part|master|ph\.?d|bachelor|college|university|mba|bs|ms|in|at|as|students?)\b)([A-Z][\w&.'-]*\s+){1,3}(?i:students?)\b|"
                          r"\b(?i:current) (?!MS\b|BS\b|MBA\b|US\b|USA\b|PhD\b)[A-Z]{2,5} students?\b|"
                          r"(?i:enrolled in an?) [^.]{0,160}\b(?i:program) [^.]{0,120}\bat (the )?University of [A-Z][a-z]+|"
                          r"(only|exclusively)[^.]{0,40}\bstudents?\b[^.]{0,60}\b(through|at|of|from) (?!an? |any |accredited)([A-Z][\w&.'-]*\s+){1,4}(University|College|Institute)\b|"
                          r"\b(?i:must be an?) ([\w-]+ ){0,2}(?i:student) enrolled at (?!an? |any |accredited)[A-Z][\w&'-]*|"
                          r"(only|exclusively)[^.]{0,30}\bstudents? (currently )?enrolled (at|in) (?!an? |any |accredited)([A-Z][\w&.'-]*\s+){1,4}(University|College|Institute)\b|"
                          r"enrolled in an? [^.]{0,40}\bprogram at (?!an? |any )([A-Z][\w&.'-]*\s+){1,4}(University|College|Institute)\b|(open|available|limited)\s+(exclusively|only)\s+to\s+((?:current|enrolled)\s+)?(?!accredited|any\b)([A-Z][\w&.'-]*\s+){1,5}"
                          r"(University|College|Institute|School)\b|(exclusively|only) for (current )?(students (at|of|from) )?"
                          r"(?!accredited|any\b)[A-Z][\w&.'-]*( [A-Z][\w&.'-]*){0,4} (University|College|Institute) (co-?op )?students")
_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


_CIT_ALT = re.compile(r"\bor\b(?! permanent)[^.]{0,60}\b(F-?1|CPT|OPT|student visa|(?<!permanent )work authori[sz]ation|authori[sz]ed to work|(MS|master'?s|graduate) students?)\b", re.I)
_SOME = re.compile(r"^\W*(\w+:\s*)?(some|certain|select)\b[^.]{0,40}\b(positions?|roles?)\b", re.I)
# generic 'is not offering visa sponsorship' / 'does not currently provide employment sponsorship' / 'must not require
# sponsorship' (fresh batch B01); applied only when no positive offer is in the same sentence
_NEG_SPONSOR = re.compile(r"\b(not|unable to|cannot|can ?not|can'?t|won'?t|don'?t|doesn'?t|never)\b(?:\W+(?!regard|discriminat)\w+){0,4}?\W+"
                          r"(sponsor\w*\b|visa support)(?!\s+(coordinator|manager|relations|program|role|team|activation))", re.I)


def _offered(s: str) -> bool:
    """A sponsorship OFFER not preceded by a negation ('unable to provide visa sponsorship' is not an offer)."""
    for m in SPONSORSHIP_OFFERED.finditer(s):
        if not re.search(r"\b" + _NEG + r"\b(\W+\w+){0,3}\W*$", s[:m.start() + 1], re.I):
            return True
    return False


_DEFINITION = re.compile(r"^\W*(generally,?|for purposes of|as used here|as defined)|\bis defined as\b|\bmeans\b|\binclude[sd]?\b|\bis an? (U\.?S\.? )?citizen", re.I)


def classify_sentence(s: str) -> list[str]:
    """Rules one sentence triggers, most specific first (used by check() and by the gold-set evaluation)."""
    s = s.replace("\u2019", "'").replace("\u2018", "'")
    s = re.sub(r"[\u00a0\u2007\u2009\u200a\u202f\u205f\u3000]", " ", s)
    s = re.sub(r"\b(etc|e\.g|i\.e|incl)\.", lambda m: m.group(1).replace(".", ""), s)   # keep [^.] spans inside one clause
    s = re.sub(r"\bU\.S\.(A\.)?(C\.)?", lambda m: "US" + ("A" if m.group(1) else "") + ("C" if m.group(2) else ""), s)  # 'in the U.S. without ...'
    neg = bool(_NEG_RE.search(s))
    pay = bool(_PAY.search(s))
    hits = [rule for rule, pattern, *_ in RULES if (neg or rule not in _NEEDS_NEG) and re.search(pattern, s, re.I)
            and not (rule.startswith("no_sponsorship") and re.search(r"export (control )?licen", s, re.I))]
    if "citizenship_required" in hits and (re.search(r"citizens of (China|Russia|Iran|North Korea)", s, re.I) or
                                           (re.search(r"clearance", s, re.I) and not re.search(
                                               r"requir|must|abilit|able to|obtain|eligib|active|hold|possess|need|citizen|U\.?S\.? person", s, re.I))):
        hits.remove("citizenship_required")    # NDAA country-specific bars / a bare 'Security Clearance' heading
    if "citizenship_required" in hits and re.search(r"clearance( level| type| requirement)?s?\s*(:|-)?\s*(none|n/?a|no|not required|not applicable)\b", s, re.I) \
            and not re.search(r"\bcitizen", s, re.I):
        hits.remove("citizenship_required")    # 'Security Clearance Requirement: None'
    if "citizenship_required" in hits and _DEFINITION.search(s) and \
            not re.search(r"\b(must|required?|requires|only|limited to|need|eligible)\b", s, re.I):
        hits.remove("citizenship_required")    # 'Generally, a "U.S. Person" is a U.S. citizen, lawful permanent resident ...'
        if _EXPORT.search(s) or re.search(r"U\.?S\.? person", s, re.I):
            hits.append("export_control_review")
    if "citizenship_required" in hits and re.search(r"clearance", s, re.I) and \
            re.search(r"(not|n't) (require|need)\w*[^.]{0,20}clearance|no (security )?clearance|clearance (is )?not required", s, re.I) \
            and not re.search(r"citizen|U\.?S\.? person|permanent resid", s, re.I):
        hits.remove("citizenship_required")    # 'This position does not require a Security Clearance'
    if "citizenship_required" in hits and (re.search(r"\b(desired|preferred|a plus|nice to have|bonus)\b", s, re.I) or
                                           re.search(r"(eligible|able|likely) to (access|obtain|receive)[^.]{0,80}\b(export (authori[sz]ation|licen[cs]e)|licen[cs]e)", s, re.I) or
                                           re.search(r"eligible for (a |an )?([\w-]+ ){0,3}(export|licen)|^\W*except for\b|may be subject to (an )?export licen|"
                                                     r"(eligible|able) to (obtain|receive) the required (export )?(authori[sz]ations?|licen[cs]es?)|"
                                                     r"\bmay (have to|be required to|need to) (go through|undergo|obtain|complete)[^.]{0,40}export licen", s, re.I)):
        hits.remove("citizenship_required")    # 'TS/SCI clearance desired' / '(B) eligible to access ... without export authorization'
        licence_path = not re.search(r"\b(desired|preferred|a plus|nice to have|bonus)\b", s, re.I)
        if (_EXPORT.search(s) or licence_path or re.search(r"export", s, re.I)) and "export_control_review" not in hits:
            hits.append("export_control_review")      # a U.S.-person rule with a licence path is an export-control matter
    if "citizenship_required" in hits and (re.search(r"citizenship and immigration services|e-verify", s, re.I) and
                                           not re.search(r"\bmust be\b|\brequired\b(?! to)", re.sub(r"(?i)e-verify[^.]*", "", s))):
        hits.remove("citizenship_required")
    if "citizenship_required" in hits and re.search(r"\bmay be required\b|depending on (the )?(work )?location|if required by", s, re.I) \
            and not re.search(r"\b(only|must be a)\b", s, re.I):
        hits.remove("citizenship_required")
    if "citizenship_required" in hits and re.search(r"sponsor", s, re.I) and re.search(r"permanent work authori", s, re.I) \
            and not re.search(r"citizen|U\.?S\.? persons?|permanent resid|green card|clearance", s, re.I):
        hits.remove("citizenship_required")
    if "citizenship_required" in hits and (_CIT_ALT.search(s) or _SOME.search(s)):
        hits.remove("citizenship_required")    # 'citizen, PR or an MS student on CPT' / 'some of these positions must ...'
    if _EXPORT.search(s) and "citizenship_required" not in hits:
        hits.append("export_control_review")        # mentions export control without a mandatory U.S.-person rule
    if not any(h.startswith("no_sponsorship") for h in hits) and _NEG_SPONSOR.search(s) and not _offered(s) \
            and not re.search(r"\bcan sponsor|will sponsor|export (control )?licen|sponsored (benefits?|health|medical|insurance|plans?|events?|activities|retirement|401)", s, re.I):
        hits.append("no_sponsorship_any_employer")
    # one sponsorship finding per sentence: CPT/OPT-specific > now-or-future > generic
    spons = [h for h in hits if h.startswith("no_sponsorship")]
    hits = [h for h in hits if not h.startswith("no_sponsorship")] + spons[:1]
    if not spons and _offered(s) and not s.rstrip().endswith("?") and not re.search(r"\b" + _NEG + r"\b[^.]{0,30}sponsor", s, re.I):
        hits.append("sponsorship_offered")
    s_g = re.sub(r"\b(plan|intend|intent|looking|interest)\w*( in| to)? (continue|pursu|go on|progress)\w*( on)?( to| onto| with| into)? (a |an |the |their |your )?"
                 r"(masters?|master'?s|graduate|advanced|higher)\b[^.;]*", "", s, flags=re.I)
    s_ng = re.sub(r"\d\.\d+\s*(/\s*\d\.\d+\s*)?(on a \d\.\d+ scale\s*)?(or|and) (above|higher|better)", "", s, flags=re.I)   # 'GPA of 3.0 or higher' is not a degree level
    if _UNDERGRAD.search(s) and not _GRAD_OK.search(s_g) and not (re.search(r"\b(or|and) (beyond|above|higher)\b", s_ng, re.I) and not re.search(r"\bundergraduate students?\b|"
                                                     r"(pursuing|enrolled in|working towards?) an? (\S+ ){0,2}bachelor'?s\b(?![^.;]{0,15}\bor (higher|above))", s, re.I)) \
            and not re.search(r"^\W*if\b|\bat (a )?minimum\b", s, re.I) \
            and not (pay and not re.search(r"\b(must|required?|pursuing|enrolled)\b", s, re.I)) and \
            not re.search(r"(rising|current) (sophomore|junior|senior)s?,? or (students?|those|candidates|anyone)\b", s, re.I):
        s_np = re.sub(r"\([^)]*\)", "", s)
        hits.append("degree_level_undergraduate_preferred" if _ALT_PATH.search(s) or re.search(r"\bpreferred\W*$|\bis preferred\b|[–—-]\s*preferred\b|\ba plus\W*$|\bideally\b|(are |is )?(encouraged|welcome) to apply", s_np, re.I)
                    else "degree_level_undergraduate")
    if _HIGH_SCHOOL.search(s) and not re.search(r"high school diploma|or equivalent|GED", s, re.I):
        hits.append("degree_level_high_school")
    if _PHD_ONLY.search(s) and not pay and not re.search(r"master|\bms\b|\bbs\b|\bm\.s\b|\bb\.s\b|bachelor|undergraduate|(?<!post)graduate,|advanced degree|"
                                                          r"\bph\.?d\.? (is )?(strongly )?preferred|preferred:?\s+ph\.?d|(are |is )?also (considered|welcome|eligible)", s, re.I):
        hits.append("degree_level_phd")
    if _MAX_FT.search(s) and not re.search(r"not be considered|will not be|are not (eligible|considered)|disqualif|minimum", s, re.I):
        hits.append("max_fulltime_experience")   # "those with less than 1 year ... will not be considered" is a MINIMUM, not a cap
    if _PRIOR_INTERN.search(s) and not re.search(r"^\W*(desired|preferred|nice to have|bonus|a plus)\b|\b(an?|strong|big|huge) (\w+ )?(asset|plus)\b|is preferred|or (equivalent|comparable|relevant) (\w+ )?experience|beneficial|helpful|number of (previous|prior) internships|compensation|"
                                                 r"or (work|professional) experience(?![^.]{0,80}\brequired\b)|"
                                                 r"preferred\W*$|,? or (previous|prior) intern|projects?,|coursework|hackathon|"
                                                 r"(internship|co-?op)s?\s*(,|/)\s*\w+[^.]{0,40}\bor\b|(project|open[- ]source|contribution|research)s?\b[^.]{0,120}(previous|prior) internship", s, re.I):
        hits.append("prior_internship_required")
    if re.search(r"\bmust have (been|completed) an? (\w+ ){0,3}(summer |fall |spring )?(20\d\d )?(intern|internship|co-?op)\b|"
                 r"\b(open|available|limited) (only )?to (our )?(former|returning|previous|past) interns\b", s, re.I) \
            and not re.search(r"\b(any|an?) (previous|prior)\b|or (equivalent|relevant)|preferred|\bplus\b", s, re.I):
        hits.append("returning_intern_only")
    if _CPT_OK.search(s):
        hits.append("cpt_accepted")
    if _LOCAL_ONLY.search(s) and not re.search(r"(located|live|reside) (in|within) (the )?(United States|U\.?S\.?\b|USA|country|North America|Americas)|or (be )?willing to relocate|relocat\w+ (is )?(available|provided|assistance)|commute to (various|multiple|other)", s, re.I):
        hits.append("local_candidates_only")
    if _SCHOOL_ONLY.search(s):
        hits.append("school_restricted")
    if re.search(r"\benrolled at an? (Dutch|German|French|British|UK|European|EU|Australian|Indian|Japanese)[- ]?(university|institution|school)", s, re.I):
        hits.append("school_country_restricted")
    if re.search(r"\bstudents who are (a )?part of (the )?[A-Z][^.]{0,80}\b(Program|Programme|Alliance|Fellowship|Scholars?)\b", s):
        hits.append("program_restricted")
    if re.match(r"^\W*(visa|immigration) sponsorship\W*$", s, re.I):
        hits.append("sponsorship_offered")
    return hits


_ABBR_MONTH = {"jan": "January", "feb": "February", "mar": "March", "apr": "April", "jun": "June", "jul": "July", "aug": "August",
               "sep": "September", "oct": "October", "nov": "November", "dec": "December"}
_SEASON_RANGE = {"spring": (1, 5), "summer": (5, 8), "fall": (8, 12), "autumn": (8, 12), "winter": (12, 2)}
_DATE_WORD = r"january|february|march|april|may|june|july|august|september|october|november|december|spring|summer|fall|autumn|winter"


def _years_and_months(s: str) -> list[tuple[int, int]]:
    """(year, month) for every date; 'spring or summer 2028' and 'May/June 2028' give one entry per named part."""
    out = []
    for m in re.finditer(rf"\b((?:(?:{_DATE_WORD})\s*(?:or|/|,|and|&)\s*)*)({_DATE_WORD})?\s*(?:of\s+)?(20\d\d)\b", s, re.I):
        year = int(m.group(3))
        words = re.findall(_DATE_WORD, (m.group(1) or "") + " " + (m.group(2) or ""), re.I)
        if not words:
            out.append((year, 0))
        for w in words:
            w = w.lower()
            out.append((year, MONTHS.get(w) or SEASON_MONTH.get(w) or 0))
    return out


def _grad_requirement(s: str, gy: int, gm: int):
    """Return (ok: bool, label) when the sentence states a graduation requirement, else None."""
    s = re.sub(r"\bgrad(uation)?\.? date\b", "graduation date", s, flags=re.I)
    s = re.sub(r"\b(jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.?(?=\s*20\d\d)", lambda m: _ABBR_MONTH[m.group(1).lower()[:3]], s, flags=re.I)
    if not re.search(r"(?<!under)(?<!post)graduat|\bclass of 20\d\d", s, re.I):
        return None
    if re.search(r"(encouraged|welcome) to apply", s, re.I) and not re.search(r"\bmust\b|\brequired\b", s, re.I):
        return None
    if re.search(r"\bif (you are |you're )?graduating\b|\bincluding [^.]{0,30}\bgraduates\b", s, re.I):
        return None
    if re.search(r"\bgraduated (in|from)\b|have graduated|recent(ly)? graduat", s, re.I) and \
            not re.search(r"graduating|graduation (date|year)|expected graduation", s, re.I):
        return None
    m = re.search(r"\bclass of (20\d\d)\b", s, re.I)
    if m and not re.search(r"graduat", s, re.I):
        if not re.search(r"pursuing|students?|candidates?|degree|enrolled|eligib|must|\byou\b|\bare\b", s, re.I):
            return None
        return (int(m.group(1)) == gy, m.group(1))
    dates = _years_and_months(s)
    if not dates:
        return None
    seasons = re.findall(rf"({_DATE_WORD})\s*(?:or|/|,|and|&|\s)*(?:of\s+)?(20\d\d)?", s, re.I)
    if len(dates) >= 2:
        lo, hi = min(dates), max(dates)
        lo_m = (lo[0], lo[1] or 1)
        words = [w.lower() for w, _y in seasons]
        if words and words[0] in _SEASON_RANGE and SEASON_MONTH.get(words[0]) == lo[1]:
            start = _SEASON_RANGE[words[0]][0]
            lo_m = (lo[0], start if start <= lo[1] else lo[1])      # 'Fall 2027' starts in August, not December
        hi_word = None
        for w, _y in seasons:
            if w.lower() in _SEASON_RANGE:
                hi_word = w.lower()
        hi_m = (hi[0], hi[1] or 12)
        if hi_word and SEASON_MONTH.get(hi_word) == hi[1]:
            hi_m = (hi[0], max(hi[1], _SEASON_RANGE[hi_word][1]))
        return (lo_m <= (gy, gm) <= hi_m, f"{lo_m[1]:02d}/{lo_m[0]}–{hi_m[1]:02d}/{hi_m[0]}")
    (y, mth), = dates
    m = re.search(rf"graduat\w*\s+(before|prior to|no later than)\s+((?:{_DATE_WORD})\s+)?(20\d\d)", s, re.I)
    if m and re.search(r"\bnot\s+(have\s+)?graduat\w*\s+(before|prior to)", s, re.I):
        y2, m2 = int(m.group(3)), MONTHS.get((m.group(2) or "").strip().lower()) or SEASON_MONTH.get((m.group(2) or "").strip().lower()) or 1
        return ((gy, gm) >= (y2, m2), f"from {m2}/{y2}")
    if m:
        y2, m2 = int(m.group(3)), MONTHS.get((m.group(2) or "").strip().lower()) or SEASON_MONTH.get((m.group(2) or "").strip().lower()) or 1
        return ((gy, gm) < (y2, m2) if m.group(1).lower() == "before" or m.group(1).lower() == "prior to" else (gy, gm) <= (y2, m2),
                f"by {m2}/{y2}")
    s = re.sub(r"\bi n\b", "in", s)                       # PDF spacing artefact 'graduate i n May 2028'
    s = re.sub(r"\bgrad date\b", "graduation date", s, flags=re.I)
    s = re.sub(r"\bnot later th[ae]n\b", "no later than", s, flags=re.I)
    if not re.search(r"graduat\w*\s+(date\s+)?(in|of|by|during|between)\b|expected graduation|graduation (date|year)|graduating|expect\w* to graduate", s, re.I):
        return None
    if re.search(rf"\bby\s+(the end of\s+)?({_DATE_WORD}|20\d\d)|or later|or after|and later|onward|on or after|or beyond|and beyond|no later th[ae]n|or (sooner|earlier|before)|no (sooner|earlier) th[ae]n", s, re.I):
        later = re.search(r"or later|or after|and later|onward|or beyond|and beyond|no (sooner|earlier) th[ae]n", s, re.I)
        return ((gy, gm) >= (y, mth or 1) if later else (gy, gm) <= (y, mth or 12), f"{'from' if later else 'by'} {mth or ''}/{y}")
    if mth == 0:
        return (gy == y, str(y))
    word = next((w.lower() for w, _y in seasons if w.lower() in _SEASON_RANGE), None)
    a, b = _SEASON_RANGE[word] if word else (mth - 1, mth + 1)
    ok = gy == y and (a <= gm <= b if a <= b else (gm >= a or gm <= b))
    return (ok, f"{word or mth}/{y}")


_INFO = {
    "sponsorship_offered": ("info", "The posting says the employer sponsors visas."),
    "cpt_accepted": ("info", "The posting explicitly accepts F-1 students on CPT."),
    "export_control_review": ("warn", "Mentions U.S. export controls without a firm U.S.-person rule; some roles may need an export "
                                      "licence or U.S.-person status - ask the recruiter before investing time."),
    "prior_internship_required": ("warn", "Asks for a previous internship / co-op. Your full-time experience may count as equivalent; "
                                          "make it obvious on the resume."),
    "local_candidates_only": ("warn", "Only considers local candidates."),
    "degree_level_undergraduate_preferred": ("warn", "Written for bachelor's students, with an alternative path (equivalent skill); "
                                                     "a master's student may still be considered."),
}
_TERM = re.compile(r"\b(winter|spring|fall|autumn)\b(?![- ]?(break|semester start))|\bwiner\b|\bco-?op\b|semester[- ]long|"
                   r"\b(january|february) (to|-|–|through) (april|may)\b", re.I)
_SUMMER = re.compile(r"\bsummer\b", re.I)
_TITLE_GRAD = re.compile(r"\b(20\d\d) (new )?grads?\b|class of (20\d\d)|\b(20\d\d) graduates?\b", re.I)
_TITLE_PHD = re.compile(r"\bph\.?d\b", re.I)
_TITLE_UNDERGRAD = re.compile(r"^\W*undergrad(uate)?\b|\bundergrad(uate)? (student )?(intern|internship|co-?op)\b|[-–(]\s*undergrad(uate)?\W*$", re.I)
_MON = r"january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec"
_MONTH_RANGE = re.compile(r"(?:\b(?:early|mid|late)[- ])?\b(january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b\.?"
                          r"(?:\s+\d{1,2}(?:st|nd|rd|th)?(?:\s+or\s+\d{1,2})?)?(?:,?\s+20\d\d)?\s*(?:to|through|thru|until|-|–|—)\s*"
                          r"(?:(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday),?\s+)?(?:(?:early|mid|late)[- ])?"
                          r"(january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b", re.I)
_MS_ALT = re.compile(r"(pursuing|enrolled in|candidate for|working towards?) (an? )?(\S+ ){0,3}(master'?s|graduate degree|m\.?s\.?\b)|"
                     r"\b(undergraduate|undergrad|bachelor'?s|baccalaureate) or (graduate|master'?s|advanced)( degree| students?| level| program)?\b|\bor graduate students?\b|"
                     r"master'?s (degree )?(students|candidates) (are |will be )?(also )?(considered|welcome|eligible)|"
                     r"\bgraduate students\b[^.]{0,60}\b(are|will) (also )?(be )?(considered|welcome|eligible)|"
                     r"\b(enrolled|enrollment)\b[^.]{0,60}\bin an? (full-time )?master'?s (degree )?program", re.I)


_EEO = re.compile(r"without regard|regardless of|discriminat|equal (employment )?opportunit|protected (veteran|class|characteristic)|e-verify|"
                  r"citizenship and immigration services|fraud|scam|privacy|benefits?\b|401\(k\)|medical plan", re.I)
_REQ = re.compile(r"\b(must|required?|requires|only|eligible|ineligible|not (be )?considered|unable|cannot|can ?not|will not|won'?t|do(es)? not|"
                  r"no longer|limited to|restricted to|need(s|ed)? to|should)\b", re.I)
_REVIEW = {
    "sponsorship": (re.compile(r"sponsor\w*|\bvisas?\b|work (authori[sz]ation|permit)|\b(CPT|OPT|F-?1|H-?1-?B|green card|immigration)\b", re.I),
                    ("no_sponsorship", "sponsorship_offered", "cpt_accepted", "sponsorship_conditional")),
    "citizenship": (re.compile(r"\bcitizens?(hip)?\b|U\.?S\.? persons?|permanent residen|(security|secret|government|federal|dod|ts/sci|top secret|public trust) clearance|"
                               r"clearance (is )?required|protected individual", re.I),
                    ("citizenship_required", "export_control_review")),
    "degree": (re.compile(r"\b(bachelor'?s?|undergrad\w*|baccalaureate|freshman|sophomore|junior|senior|ph\.?d|doctora\w*|associate'?s degree|b\.?s\.?)\b", re.I),
               ("degree_level", "graduation", "school_restricted", "terms_remaining")),
    "school": (re.compile(r"\b[A-Z][\w&.'-]+ (University|College|Institute of Technology)\b|\b(RIT|MIT|UIUC|UCLA|USC|NYU|CMU|Georgia Tech|Virginia Tech)\b"),
               ("school_restricted", "program_restricted", "school_country_restricted")),
}
_DEG_CTX = re.compile(r"\b(pursu\w*|enrolled|enrollment|currently|candidates?|working toward|progress toward|in progress|must|required?|eligible|"
                      r"open to|designed for|only|intended for|seeking|looking for|standing|degree level)\b", re.I)
_MS_DEG = re.compile(r"master'?s|\bm\.?s\.?\b(?!\s*(office|word|excel|teams|project|access|powerpoint|outlook|sql|dynamics))|\bmba\b|graduate (students?|degree|program|level)|"
                     r"(?<!under)graduate,|advanced degree|post-?graduate|or higher|or above|or greater|\bany (degree|level)\b", re.I)


def _review_flags(sents: list[str], findings: list) -> list[str]:
    """Requirement-style sentences on sponsorship / citizenship / degree level that no rule recognised. The rules cover
    known phrasings; this safety net makes an unseen phrasing show up as 'check this' instead of a clean 'eligible'."""
    have = " ".join(f.rule for f in findings)
    text = " ".join(sents)
    out = []
    for fam, (pat, rules) in _REVIEW.items():
        if any(r in have for r in rules):
            continue
        ms_posting = any(_MS_ALT.search(re.sub(r"\([^)]*\)", "", y)) or (_MS_DEG.search(y) and _DEG_CTX.search(y)) for y in sents)
        for x in sents:
            ctx = _DEG_CTX if fam in ("degree", "school") else _REQ
            if not pat.search(x) or not (ctx.search(x) or re.search(r":\s*(U\.?S\.?|US) citizen", x, re.I)) or _EEO.search(x) or len(x) > 400:
                continue
            if fam == "sponsorship" and (_offered(x) or re.search(r"\bauthori[sz]ed to work in the (U\.?S\.?|United States)\W*$", x, re.I)
                                         or re.search(r"\bVisa('s)? (requires|is|will|offers|employees|interns|team)\b|\bat Visa\b", x)
                                         or not re.search(r"sponsor|visa\b|immigra|\b(CPT|OPT|F-?1|H-?1-?B)\b|work authori|work permit", x, re.I)
                                         or not re.search(r"\b(not|no|unable|cannot|never|without|only|ineligible|unavailable)\b|n't\b", x, re.I)):
                continue
            if fam == "citizenship" and re.search(r"citizens of (China|Russia|Iran|North Korea)|NDAA|Canadian|UK\b|United Kingdom", x, re.I):
                continue
            if fam == "degree" and re.search(r"\b(junior|senior)\s+(?!(or|and|standing|year|status|level|students?|class|undergrad\w*|in|at)\b)[A-Za-z]{3,}", x, re.I) \
                    and not re.search(r"\b(bachelor|undergrad|ph\.?d|doctora)", x, re.I):
                continue      # 'a Junior Buyer', 'senior leadership' - job level, not class standing
            if fam == "degree" and (re.search(r"\b(senior|junior)\s+(or|/)\s*(lead|staff|principal|mid|manager)\b|\bor graduate\b|graduate\)", x, re.I)
                                    or (re.search(r"\b(BS|B\.S\.?|bachelor'?s)\b", x, re.I)
                                        and not re.search(r"pursu|current|enroll|student|candidate|undergrad|class|year|expected|working toward", x, re.I))):
                continue      # 'Senior or Lead' (job level), 'Bachelors or Graduate', a completed BS the user already holds
            if fam == "degree" and (ms_posting or _MS_DEG.search(x) or _PAY.search(x) or
                                    re.search(r"senior (engineer|leader|management|staff|developer|director|executive)|junior (engineer|developer)|"
                                              r"\b(earned|received|hold|holds|completed) (a |an |their )?(bachelor|undergraduate)|"
                                              r"(\w+ ){0,3}(students|interns) (who|that)|interns?,|freshman (orientation|year experience)", x, re.I)):
                continue
            if fam == "school" and not re.search(r"\b(only|exclusively|must be (a |an )?(student |enrolled )?(at|enrolled at)|enrolled (at|through)|through [A-Z]|"
                                                 r"partner (schools|universities|institutions)|students of|students from)\b", x):
                continue
            out.append(f"{fam}: {x[:220]}")
            break
    return out


def _month_no(w: str) -> int:
    return MONTHS.get(w.lower()) or MONTHS[_ABBR_MONTH[w.lower()[:3]].lower()]


def _long_range(s: str):
    """A dated range of more than five months that runs into the spring or fall semester (Jan-Jul co-op, Jun-Dec co-op)."""
    rng = _MONTH_RANGE.search(s)
    if not rng or re.search(r"graduat|enrolled|enrollment|apply|application|interview|employment|\bbegin\b|ready for|degree|candidates (for|graduating|who)", s, re.I) or _PAY.search(s):
        return None
    if not re.search(r"program|internship|co-?op|duration|dates?|term|residency|position|full[- ]time|\bwork\b|hours|spend\w*|session|cycle", s, re.I):
        return None
    a, b = _month_no(rng.group(1)), _month_no(rng.group(2))
    months = set(range(a, b + 1)) if a <= b else set(range(a, 13)) | set(range(1, b + 1))
    return rng if len(months) > 5 and months & {1, 2, 3, 10, 11, 12} else None


def check(jd_text: str, answers: dict, title: str | None = None) -> dict:
    """answers: {'citizen_or_pr': False, 'visa': 'F-1', 'authorized_via': 'CPT', 'sponsorship_now': False,
                 'sponsorship_future': True, 'graduation': (2027, 12), 'degree_level': 'masters',
                 optional: 'fulltime_years': 3.1, 'gpa': 3.66, 'available_terms': ['summer 2027']}
    title: the posting title (defaults to the first line of jd_text) - title-only signals such as '2028 Grads' or
    'PhD Intern' are checked on it."""
    findings: list[Finding] = []
    jd_text = jd_text.replace("\u2019", "'").replace("\u2018", "'")
    jd_text = re.sub(r"[\u00a0\u2007\u2009\u200a\u202f\u205f\u3000]", " ", jd_text)   # no-break / thin spaces ('two additional\u202fquarters')
    if title is None:      # first line counts as the title only if it looks like one (short, not a sentence)
        first = (jd_text.strip().splitlines() or [""])[0].strip()
        title = first if len(first) <= 120 and not first.endswith((".", "!", "?")) else ""
    sents = _sentences(jd_text)
    needs_sponsor = answers.get("sponsorship_now") or answers.get("sponsorship_future") or answers.get("authorized_via") in ("CPT", "OPT")
    meta = {r: (sev, conf, why) for r, _, sev, conf, why in RULES}
    seen = set()

    def add(rule, sev, conf, quote, why):
        if rule not in seen:
            seen.add(rule)
            findings.append(Finding(rule, sev, conf, _quote(quote), why))

    from jarvis.analysis.keywords import _sections
    spans = _sections(jd_text)

    def preferred(sent: str) -> bool:
        # locate THIS sentence: the whole sentence first, then its start, then its end. Two lines can share an ending
        # ('...a Master's / a PhD degree in EE, CE or related areas'), so the end alone may find the wrong one.
        i = -1
        for probe in (sent, sent[:60], sent[-35:]):
            if len(probe.strip()) >= 20 and jd_text.count(probe) == 1:
                i = jd_text.find(probe)
                break
        if i < 0:
            i = jd_text.find(sent[-35:])
        return i >= 0 and any(a <= i < b and lab == "preferred" for a, b, lab in spans)

    itar = any(re.search(r"\bITAR\b|International Traffic in Arms|22 C\.?F\.?R|Department of State", x, re.I) for x in sents)
    for si, s in enumerate(sents):
        rules = classify_sentence(s)
        orig_cit = "citizenship_required" in rules
        # an enumerated rule split across lines: '(A) a U.S. person ... 8 U.S.C.' + '1158, (B) eligible ... or (C) ...'
        if "citizenship_required" in rules:
            merged, j = s, si + 1
            while j < len(sents) and j <= si + 3 and re.match(r"^\W*(\d|\(?[a-z]{1,3}\)|or\b|and\b)|.*\((B|b|ii)\)", sents[j]):
                merged += " " + sents[j]
                j += 1
            if j > si + 1:
                rules = list(dict.fromkeys(classify_sentence(merged)))
                s = merged
        # ITAR: a mandatory U.S.-person rule stays a blocker even when it mentions a licence path - ITAR authorisations
        # are practically never obtained for interns (EAR-only licence paths stay a warning)
        if ("export_control_review" in rules or (orig_cit and "citizenship_required" not in rules)) and itar \
                and re.search(r"\b(must|required|requires|is required)\b", s, re.I) \
                and re.search(r"U\.?S\.? persons?|U\.?S\.? citizen", s, re.I) and not _SOME.search(s) \
                and not re.search(r"\b(may|certain|some)\b[^.]{0,30}\b(require|positions?|roles?)\b|contingent|may still be considered", s, re.I):
            rules = [r for r in rules if r != "export_control_review"] + ["citizenship_required"]
        pref_line = bool(re.match(r"^\W*(preferred|desired|bonus|nice[- ]to[- ]have|a plus|plus|ways to stand out)\b[^:.]{0,30}:", s, re.I))
        for rule in rules:
            if rule in ("prior_internship_required",) and preferred(s):
                continue        # 'Preferred but not required: at least 1 previous internship' is not a requirement
            if rule == "degree_level_phd" and (pref_line or preferred(s)):
                continue        # 'Preferred: PhD candidates within one year of graduation'
            if rule == "degree_level_undergraduate" and pref_line:
                rule = "degree_level_undergraduate_preferred"
            if rule == "citizenship_required" and answers.get("citizen_or_pr"):
                continue
            if rule.startswith("no_sponsorship") and not needs_sponsor:
                continue
            if rule in _INFO:
                sev, why = _INFO[rule]
                if rule == "export_control_review" and answers.get("citizen_or_pr"):
                    continue
                add(rule, sev, "medium", s, why)
            elif rule in meta:
                sev, conf, why = meta[rule]
                add(rule, sev, conf, s, why)
            elif rule == "school_country_restricted":
                add(rule, "block", "medium", s, "Requires enrolment at a university in a specific country.")
            elif rule == "returning_intern_only":
                add(rule, "block", "medium", s, "Open only to people who already interned at this company.")
            elif rule == "program_restricted":
                add(rule, "block", "medium", s, "Open only to members of a named academic programme.")
            elif rule == "school_restricted":
                add(rule, "block", "medium", s, "Open only to students of a named school; check whether yours qualifies.")
            elif rule == "degree_level_undergraduate" and answers.get("degree_level") == "masters":
                add(rule, "block", "medium", s, "Targets undergraduates (bachelor's / rising juniors or seniors); you are a master's student.")
            elif rule == "degree_level_high_school" and answers.get("degree_level") in ("masters", "bachelors", "phd"):
                add(rule, "block", "high", s, "High-school program; you are a graduate student.")
            elif rule == "degree_level_phd" and answers.get("degree_level") == "masters":
                add(rule, "block", "medium", s, "PhD-only role.")
            elif rule == "max_fulltime_experience":
                m = _MAX_FT.search(s)
                n = m.group(2) or m.group(6)
                n = int(_WORD_NUM.get(str(n).lower(), n))
                yrs = answers.get("fulltime_years")
                if yrs is not None and yrs >= n:
                    add(rule, "block", "high", s, f"Allows at most {n} year(s) of full-time experience; you have about {yrs:g}. "
                                                  "Most ATS knock-out questions ask this directly.")
    # a class-standing rule ('Students entering their Junior or Senior year') outranks a generic 'undergraduate or graduate
    # program' line unless graduate students are named as welcome
    standing = any("degree_level_undergraduate" in classify_sentence(x) and re.search(r"\b(freshman|sophomore|junior|senior)s?\b", x, re.I)
                   and not re.search(r"\boffer\b|launchpad|developers|leadership|at least|or (beyond|above|higher|later)|minimum|for undergraduate|preferred", x, re.I)
                   for x in sents) and any(f.rule == "degree_level_undergraduate" for f in findings)
    ms_named = any(re.search(r"(graduate|master'?s) students? (are |will be )?(also )?(welcome|considered|eligible|encouraged)|"
                                 r"(graduate|master'?s) students?\b[^.]{0,60}\b(are|will) (also )?(be )?(welcome|considered|eligible|encouraged)|or (current )?master'?s (students?|programs?|level)", x, re.I) for x in sents)
    if any(f.rule == "degree_level_undergraduate" for f in findings) and any(_MS_ALT.search(re.sub(r"\([^)]*\)", "", x)) for x in sents) \
            and not (standing and not ms_named) \
            and not any(_MS_ALT.search(x) and re.search(r"must have earned|only", x, re.I) for x in sents):
        findings = [f for f in findings if f.rule != "degree_level_undergraduate"]   # separate bachelor's AND master's lines
    if answers.get("degree_level") == "masters" and re.search(r"\bMBA\b", title or "") and not re.search(r"non-MBA|or MBA|MBA or", title or "", re.I) \
            and not answers.get("mba"):
        add("degree_level_mba", "block", "high", title, "The title says the role is for MBA students.")
    tm = re.match(r"^\W*((?:[A-Z][\w&.'-]*\s+){1,3})(University|College|Institute)\b(?!\s+(Relations|Recruiting|Programs?))", title or "") or \
        re.search(r"\b(Northeastern|Drexel|RIT|Waterloo|Kettering|Cincinnati)\s+(Co-?op|Students?)\b", title or "", re.I) or \
        re.search(r"[-–]\s*((?:[A-Z][\w&.'-]*\s+){1,3})(University|College)\s*$", title or "")
    if tm and not re.search(re.escape(tm.group(1).strip()), answers.get("school", "") or "", re.I):
        add("school_restricted", "block", "medium", title, f"The title names {tm.group(0).strip()}; the role is likely only for its students.")
    if answers.get("degree_level") == "masters" and _TITLE_UNDERGRAD.search(title or "") and "degree_level_undergraduate" not in seen:
        add("degree_level_undergraduate", "block", "high", title, "The title says the role is for undergraduates.")
    if any(re.search(r"(full-time|future|post-graduation|return|conversion)[^.]{0,220}\b(is |are |will be )?eligible for (employer )?"
                     r"(immigration |visa |employment )?sponsorship", x, re.I) for x in sents):
        drop = [f for f in findings if f.rule == "no_sponsorship_any_employer" and re.search(r"internship|this position|limited-time", f.quote, re.I)]
        if drop:
            findings = [f for f in findings if f not in drop]
            add("sponsorship_offered", "info", "medium", next(x for x in sents if re.search(r"eligible for (employer )?(immigration |visa )?sponsorship", x, re.I)),
                "No sponsorship for the internship itself (CPT needs none), but the full-time role is eligible for sponsorship.")
    spons = [f for f in findings if f.rule.startswith("no_sponsorship")]
    if spons and answers.get("stem_degree", True):
        joined = " ".join(sents)
        for f in spons:
            i = joined.find(f.quote[:60])
            ctx = joined[i:i + len(f.quote) + 300] if i >= 0 else f.quote
            if re.search(r"\bunless\b[\s\S]{0,300}?(STEM|science, technology, engineering)", ctx, re.I | re.S):
                findings = [x for x in findings if x is not f]
                add("sponsorship_conditional", "warn", "medium", f.quote,
                    "No sponsorship unless your degree is in a STEM field; a CS degree usually qualifies - confirm with the recruiter.")
    if any(f.rule.startswith("no_sponsorship") for f in findings):
        findings = [f for f in findings if f.rule not in ("sponsorship_offered", "cpt_accepted")]
    if any(f.rule == "citizenship_required" for f in findings):
        findings = [f for f in findings if f.rule != "export_control_review"]

    # title-only signals
    if answers.get("degree_level") == "masters" and _TITLE_PHD.search(title) and not re.search(r"master|\bms\b", title, re.I) \
            and "degree_level_phd" not in seen:
        add("degree_level_phd", "block", "high", title, "The title says the role is for PhD students.")
    gy, gm = answers.get("graduation", (None, None))
    tg = _TITLE_GRAD.search(title)
    if tg and gy:
        year = int(next(g for g in tg.groups() if g and g.isdigit()))
        if year != gy:
            add("graduation_year", "block", "high", title, f"The title targets {year} graduates; you graduate {gm:02d}/{gy}.")

    # GPA minimum
    gpa = answers.get("gpa")
    if gpa:
        for s in sents:
            m = _GPA.search(s)
            if m and not re.search(r"prefer|plus|bonus|nice|typically|usually|competitive|average|strong(ly)? encourag", s, re.I):
                need = float(m.group(3) or m.group(6))
                if 2.0 <= need <= 4.0 and gpa < need:
                    add("gpa_minimum", "block", "high", s, f"Requires GPA {need}; yours is {gpa}.")
                break

    # term: the user wants specific terms (e.g. summer 2027)
    wanted = [t.lower() for t in answers.get("available_terms", [])]
    if wanted and all("summer" in t for t in wanted):
        t_hit = _TERM.search(re.sub(r"intern(ship)?\s*/\s*co-?op|co-?op\s*/\s*intern(ship)?", "", title, flags=re.I))
        summer_text = any(_SUMMER.search(x) and re.search(r"intern|co-?op|term|program|20\d\d", x, re.I)
                          and not re.search(r"graduat", x, re.I) for x in sents)
        summer_text = summer_text or any(re.search(r"\b0?[56]/20\d\d\s*[-–]\s*0?[78]/20\d\d", x) for x in sents)
        for x in sents:
            m = _MONTH_RANGE.search(x)
            if m and not summer_text and re.search(r"co-?op|intern|term|program", x, re.I) and not re.search(r"graduat|appl|interview", x, re.I):
                a_, b_ = _month_no(m.group(1)), _month_no(m.group(2))
                summer_text = 5 <= a_ <= b_ <= 9 and {6, 7} <= set(range(a_, b_ + 1))   # 'co-op (5/2027- 8/2027)'
        if t_hit and t_hit.group(0).lower().startswith("co") and (summer_text or any(
                re.search(r"intern(ship)?\s*/\s*co-?op|co-?op\s*/\s*intern", x, re.I) for x in sents)):
            t_hit = None                                   # 'Software Engineer Co-op' for the Summer 2027 term
        term_lines = [x for x in sents if re.match(r"^\W*(spring|fall|winter|autumn)( semester| term)?\s+20\d\d\b\W*(:|$|\s*[–-]\s*\w+)", x, re.I)
                      or re.search(r"(available|able) to (work|start)[^.]{0,30}\b(starting|beginning) (in )?(january|february|march|april|september|october|november)\b", x, re.I)
                      or (re.search(r"\b(through|into|during) (the )?(fall|winter|spring) (of )?20\d\d", x, re.I)
                          and re.search(r"intern|co-?op|role|position|program|run|work", x, re.I)
                          and not re.search(r"interview|application|recruit|apply|campus|extend|part[- ]time", x, re.I))
                      or re.search(r"\b(fall|winter|spring) 20\d\d\s*[-–]\s*(fall|winter|spring) 20\d\d", x, re.I)
                      or (re.search(r"\b(starting|beginning|starts|begins) (in )?(january|february|march|september|october) 20\d\d", x, re.I)
                          and re.search(r"term|co-?op|intern|program|position", x, re.I) and not re.search(r"interview|appl|graduat", x, re.I))
                      or (re.search(r"\b(internship|co-?op|program)\b[^.]{0,30}\bstarts? in (september|october|january|february)\b", x, re.I)
                          and not re.search(r"interview|appl", x, re.I))
                      or re.match(r"^\W*start date\W+(january|february|march|april|september|october|november|december)\b", x, re.I)]
        if t_hit and not _SUMMER.search(title):
            add("term_not_available", "warn", "high", title, f"Not a summer internship ({t_hit.group(0)}); you are looking for {', '.join(wanted)}.")
        elif term_lines and not summer_text:
            add("term_not_available", "warn", "medium", term_lines[0], "The internship runs outside the summer.")
        elif not _SUMMER.search(title) and not summer_text:
            for s in sents:
                if re.search(r"\b(fall|spring|winter|autumn)\b(\s*(/|and|or|&)\s*(fall|spring|winter|autumn))?\s+([A-Z]{2,5}\s+)?(internship|intern\b|co-?op|term|session|opportunity|program|quarter)\b", s, re.I) \
                        and not _SUMMER.search(s) and not re.search(r"graduat|enrolled|return(ing)? to", s, re.I):
                    add("term_not_available", "warn", "medium", s, "The internship runs outside the summer.")
                    break
                def _term_ok(tm):
                    win = s[max(0, tm.start() - 80): tm.end() + 80]
                    return bool(re.search(r"internship|\binterns?\b|program|season|semester|co-?op|work term|position|duration|opportunity", win, re.I)) and not \
                        re.search(r"graduat(ion|ing|es? (in|by|between|before)\b)|enrolled|enrollment|return(ing)? to (school|university)|extend|part[- ]time", win, re.I)
                tm = next((m for m in _TERM.finditer(s) if _term_ok(m)), None)
                if tm and not _SUMMER.search(s) \
                        and re.search(r"20\d\d|semester|season", s, re.I) and not _PAY.search(s) and not preferred(s):
                    add("term_not_available", "warn", "medium", s, "The internship runs outside the summer.")
                    break
                rng = _MONTH_RANGE.search(s)
                if rng and not re.search(r"graduat|enrolled|enrollment|apply|application|interview|degree candidates", s, re.I) and re.search(r"program|internship|co-?op|duration|dates?|term|residency|position|full[- ]time|\bwork\b|hours|spend\w*", s, re.I) and not _PAY.search(s):
                    a, b = _month_no(rng.group(1)), _month_no(rng.group(2))
                    months = set(range(a, b + 1)) if a <= b else set(range(a, 13)) | set(range(1, b + 1))
                    if not months & {6, 7} or (len(months) > 5 and months & {1, 2, 3, 10, 11, 12}):
                        add("term_not_available", "warn", "medium", s, "The program dates are outside the summer.")
                        break

        if "term_not_available" not in seen:
            for s in sents:
                if _long_range(s):
                    add("term_not_available", "warn", "medium", s, "The dates run beyond the summer into a school semester.")
                    break
                if re.search(r"\b(two|2|three|3)[- ]semester (co-?op|program|rotation|term|internship)|\((spring|winter)\s*[-–/&]\s*summer\)|\(summer\s*[-–/&]\s*(fall|autumn)\)|"
                             r"\b(spring|winter)\s*[-–/]\s*summer (co-?op|term|session|rotation)|\bsummer\s*[-–/]\s*(fall|autumn) (co-?op|term|session|rotation)", s, re.I) \
                        and not re.search(r"graduat|interview|appl", s, re.I):
                    add("term_not_available", "warn", "medium", s, "A multi-semester co-op that runs into a school semester.")
                    break

    by = answers.get("bachelor_year")
    if by:
        for s in sents:
            m = re.search(r"(undergraduate|bachelor'?s) degree (conferred|completed|earned|received|awarded) (in|between) (20\d\d)((?:\s*(?:,|or|and|-|–)\s*20\d\d)*)", s, re.I)
            if m:
                years = [int(y) for y in re.findall(r"20\d\d", m.group(0))]
                if by not in years and not (len(years) == 2 and years[0] <= by <= years[1] and re.search(r"between|-|–", m.group(0))):
                    add("bachelor_year", "block", "high", s, f"Requires a bachelor's conferred in {', '.join(map(str, years))}; yours was {by}.")
                break

    yrs = answers.get("fulltime_years")
    if yrs is not None and "max_fulltime_experience" not in seen:
        for s in sents:
            m = _MAX_FT_MONTHS.search(s)
            if m and not re.search(r"not be considered|minimum|at least", s, re.I) and yrs * 12 >= int(m.group(2)):
                add("max_fulltime_experience", "block", "high", s, f"Allows at most {m.group(2)} months of work experience; you have about {yrs:g} years.")
                break

    # semesters still to go after a summer internship ('at least two additional quarters/semesters remaining')
    if gy:
        left = sum(1 for e in [(2027, 12), (2028, 5), (2028, 12), (2029, 5), (2029, 12), (2030, 5)] if e <= (gy, gm))
        left = answers.get("terms_after_internship", left)
        for s in sents:
            m = re.search(r"at least (two|three|four|2|3|4) (additional |more )?(academic )?(quarters?|semesters?|terms?)(\s*(/|or)\s*(quarters?|semesters?|terms?))?"
                          r"[^.]{0,60}\b(remaining|left|after|following|to complete)", s, re.I)
            if m:
                need = int(_WORD_NUM.get(m.group(1).lower(), m.group(1)))
                if left < need:
                    add("terms_remaining", "block", "medium", s, f"Needs at least {need} more semesters after the internship; you have {left}.")
                break

    # graduation requirement (window, single term, 'by', 'or later')
    for s in sents:
        if not gy:
            break
        g = _grad_requirement(s, gy, gm)
        if g is None:
            continue
        ok, rng = g
        if not ok:
            rule = "graduation_window" if "–" in rng or "from" in rng or "by" in rng else "graduation_year"
            add(rule, "block", "high", s, f"Graduation requirement {rng}; you graduate {gm:02d}/{gy}.")
        break
    missing = [k for k in ("degree_level", "graduation", "sponsorship_future", "gpa", "fulltime_years", "available_terms") if k not in answers]
    if missing:      # an empty / partial profile silently disables whole rule families - say so instead
        findings.append(Finding("profile_incomplete", "info", "high", "", "The eligibility profile is missing " + ", ".join(missing)
                                + "; rules that need these answers were skipped."))
    status = "blocked" if any(f.severity == "block" for f in findings) else "eligible"
    review = [] if status == "blocked" else _review_flags(sents, findings)
    for r in review:
        findings.append(Finding("needs_review", "warn", "low", r.split(": ", 1)[1],
                                f"Possible {r.split(':')[0]} restriction in wording the checker does not recognise - read this line before applying."))
    return {"status": status, "needs_review": bool(review), "findings": [f.__dict__ for f in findings],
            "warnings": [f.__dict__ for f in findings if f.severity == "warn"],
            "note": "Screening aid from the posting text; not legal advice. Override per job if the employer confirms otherwise."}
