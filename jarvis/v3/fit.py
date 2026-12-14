"""Fit gate for v3: decides whether a job is worth a tailored resume and an automatic application.

- 'ineligible': outside the United States, or longer than one summer (the user is available May 15 - Aug 20).
- 'low': the title is outside the user's target role families (FDE, software, AI/ML, data, full-stack, quant) or names
  a hardware / physical-engineering domain; or both independent AI reviewers scored the built resume under 40.
- 'ok': everything else.
Low and ineligible jobs are never built by "Build all" nor submitted by "Auto apply all"; the user can still click."""
from __future__ import annotations

import re

from jarvis.resume import role_framing as rf

US_STATES = ("alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|"
             "kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|"
             "new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|"
             "south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|"
             "district of columbia")
US = re.compile(rf"\b(united states|usa|u\.s\.a?\.?|us-remote|remote,? us|{US_STATES})\b|,\s*(A[KLRZ]|C[AOT]|D[CE]|FL|GA|HI|I[ADLN]|K[SY]|LA|"
                r"M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[AT]|W[AIVY])\b|\b(san francisco|new york city|nyc|seattle|"
                r"austin|boston|chicago|los angeles|sunnyvale|mountain view|palo alto|menlo park|redmond|bay area)\b", re.I)
NON_US = re.compile(r"\b(united kingdom|england|scotland|wales|uk\b|london|cambridge, uk|silverstone|canada|toronto|vancouver|montreal|"
                    r"ontario|british columbia|quebec|india|bangalore|bengaluru|hyderabad|mumbai|pune|germany|berlin|munich|france|paris|"
                    r"ireland|dublin|netherlands|amsterdam|switzerland|zurich|singapore|japan|tokyo|china|shanghai|beijing|"
                    r"hong kong|taiwan|korea|seoul|australia|sydney|melbourne|israel|tel aviv|spain|madrid|barcelona|poland|"
                    r"warsaw|mexico|brazil|sweden|stockholm|denmark|copenhagen|italy|milan|emea|apac)\b|,\s*(ON|BC|QC|AB|MB|NS|NB|SK|NL)\b", re.I)
IN_SCOPE = re.compile(r"machine learning|\bml\b|\bai\b|artificial intelligence|software|\bdata\b|developer|back[- ]?end|front[- ]?end|"
                      r"full[- ]?stack|computer vision|\bnlp\b|\bllm|research (intern|assistant)|cloud|platform|infrastructure|devops|"
                      r"security engineer|product engineer|solutions|deployment|technical program", re.I)
LONG = re.compile(r"\b(1[0-2]|[6-9])[- ]?(month|mo)\b|\b(year[- ]long|placement year|industrial placement|sandwich year|gap year)\b|"
                  r"\b(fall|autumn|spring|winter) (20\d\d )?co-?op\b|\bco-?op\b.*\b(fall|spring)\b", re.I)
LONG_JD = re.compile(r"\b(1[0-2]|[6-9])[- ]?month (internship|placement|co-?op|programme|program|contract)\b|\bindustrial placement\b|"
                     r"\bplacement year\b|\byear[- ]long (internship|placement|program)\b|\b(fall|autumn|spring) (20\d\d )?co-?op\b", re.I)
DOMAIN = re.compile(r"\b(asic|rtl|verilog|systemverilog|vhdl|uvm|fpga|soc|silicon|semiconductor|design verification|dv engineer|"
                    r"physical design|analog|mixed[- ]signal|optic(al|s)|photonic|aerodynamic|cfd|mechanical|electrical engineer|"
                    r"chemical|civil|structural|hardware engineer|pcb|rf engineer|manufacturing|process engineer|materials)\b", re.I)


def assess(job: dict, app: dict | None = None) -> dict:
    title = job.get("title") or (app or {}).get("title") or ""
    loc = job.get("location") or (app or {}).get("location") or ""
    reasons, level = [], "ok"
    segs = [x.strip() for x in re.split(r";|\||\bor\b", loc) if x.strip()]
    if segs and not any(US.search(x) and not NON_US.search(x) for x in segs) and any(NON_US.search(x) for x in segs):
        level = "ineligible"
        reasons.append(f"outside the United States ({loc.split(';')[0][:60]})")
    m = LONG.search(title) or LONG_JD.search((job.get("description") or "")[:3000])
    if m:
        level = "ineligible"
        reasons.append(f"longer than one summer (\"{m.group(0)}\"; you are available May 15 - Aug 20)")
    if level == "ok":
        d = DOMAIN.search(title)
        if d:
            level = "low"
            w = d.group(0)
            reasons.append(f"{'an' if w[:1].lower() in 'aeiou' else 'a'} {w} role - outside your target roles (FDE, software, AI/ML, data)")
        elif rf.family_of(title) is None and not IN_SCOPE.search(title):
            level = "low"
            reasons.append("the title is outside your target roles (FDE, software, AI/ML, data, full-stack)")
    rev = [r.get("score") for r in ((app or {}).get("ai_reviews") or {}).get("reviews") or [] if r.get("status") == "ok"]
    if level == "ok" and len(rev) >= 2 and all(isinstance(x, (int, float)) and x < 40 for x in rev):
        level = "low"
        reasons.append(f"both AI reviewers scored the resume under 40 ({', '.join(str(x) for x in rev)})")
    return {"level": level, "reasons": reasons}
