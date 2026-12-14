"""Second, independent check on every resume bullet: an LLM entailment judge (a different model family from the
Builder) must show, for each claim in the bullet, a VERBATIM quote from the cited source that supports it.

The judge can hallucinate too, so its answer is itself verified: a claim marked supported whose quote is not an
exact substring of the source is treated as unsupported. A bullet passes only if every claim is supported.
Any parse error, timeout or missing model => the bullet does NOT pass (fail closed)."""
from __future__ import annotations

import json
import re

ENTAIL_PROMPT = """You are a strict fact-checker for resumes. For each CANDIDATE bullet you get the SOURCE text it must
be based on (the person's own verified records). Split the candidate into its atomic claims (what was done, tools,
numbers, scope, role, team vs solo, outcomes, status). For each claim decide:
  "supported"     - the SOURCE states it (paraphrase is fine, but no stronger role, bigger scope, extra tool, extra
                    number, or outcome the source does not state)
  "not_supported" - anything else, including claims that are merely plausible
For supported claims copy the exact supporting words from SOURCE into "quote" (verbatim, 3-25 words).
Return ONLY JSON: {"results": [{"id": "<bullet id>", "claims": [{"claim": "...", "verdict": "supported|not_supported",
"quote": "..."}]}]}"""

_WS = re.compile(r"\s+")


def _norm(t: str) -> str:
    return _WS.sub(" ", t.replace("’", "'").replace("–", "-").replace("—", "-")).strip().lower()


def parse_json(text: str) -> dict | None:
    if not text:
        return None
    t = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
    return None


def build_request(items: list[dict]) -> str:
    """items: [{"id", "bullet", "source"}]"""
    return "\n\n".join(f"### id: {it['id']}\nSOURCE:\n{it['source']}\nCANDIDATE:\n{it['bullet']}" for it in items)


def judge_results(items: list[dict], raw: str) -> dict[str, dict]:
    """Verify the judge's own output. Returns {id: {"ok": bool, "unsupported": [...], "bad_quotes": [...]}}."""
    data = parse_json(raw) or {}
    by_id = {str(r.get("id")): r for r in data.get("results", []) if isinstance(r, dict)}
    out = {}
    for it in items:
        r = by_id.get(str(it["id"]))
        if not r or not r.get("claims"):
            out[it["id"]] = {"ok": False, "unsupported": ["judge returned no claims"], "bad_quotes": []}
            continue
        src = _norm(it["source"])
        uns, bad = [], []
        for c in r["claims"]:
            verdict = str(c.get("verdict", "")).lower()
            q = _norm(str(c.get("quote", "")))
            if verdict != "supported":
                uns.append(c.get("claim", ""))
            elif len(q) < 8 or q not in src:
                bad.append(c.get("claim", ""))
        out[it["id"]] = {"ok": not uns and not bad, "unsupported": uns, "bad_quotes": bad}
    return out


async def entail(items: list[dict], llm) -> dict[str, dict]:
    """llm: async (messages) -> str. One batched call for all bullets; fails closed."""
    if not items:
        return {}
    try:
        raw = await llm([{"role": "system", "content": ENTAIL_PROMPT}, {"role": "user", "content": build_request(items)}])
    except Exception as e:  # noqa: BLE001 - any failure means 'not verified'
        return {it["id"]: {"ok": False, "unsupported": [f"judge error: {type(e).__name__}"], "bad_quotes": []} for it in items}
    return judge_results(items, raw)
