"""LLM routing across four providers: OpenAI (default, paid), Groq, Google Gemini and NVIDIA NIM.

Routing (2026-10-27, option A): Groq gpt-oss-20b runs the quick structured steps ('plan': supervisor plan, search
self-check, RAG query rewrite) for cost and latency; OpenAI runs the answer the user reads ('grounded', 'reason') and the
job-analysis brief ('live') for quality; Gemini stays first for the independent 'review'. Resume scoring uses NVIDIA and
Groq side by side (jarvis/resume/reviewers.py). The OpenAI model comes from OPENAI_MODEL (verified 2026-10-26: `gpt-6-luna`
is listed in OpenAI's model docs and returned by GET /v1/models for this key; it needs max_completion_tokens and only
accepts a custom temperature with reasoning_effort=none). Fallback policy is explicit (LLM_FALLBACK):
  - "explicit" (default): if OpenAI fails, the configured fallback runs AND the trace/UI marks it as a fallback,
    naming the OpenAI error - it is never silent.
  - "off": an OpenAI failure is returned as an error; no other provider is called for that step.
The original routes below (Groq / NVIDIA / Gemini) are kept unchanged as the configured fallbacks.

Routing is HYBRID (cost x capability) and every decision is returned as a trace record that the UI shows:

| Task                         | Primary (why)                                                     | Fallback             |
|------------------------------|-------------------------------------------------------------------|----------------------|
| plan     (supervisor JSON)   | Groq gpt-oss-120b - sub-second, $0.15/M, 17/17 on the command eval | OpenAI, then NVIDIA Lightning |
|  (OpenAI is placed first for grounded / live / reason; this table is then their fallback order)  |  |  |
| grounded (RAG answer)        | Groq gpt-oss-120b - fast, 131k context fits all retrieved chunks  | NVIDIA Ultra, then Gemini |
| live     (short digests)     | NVIDIA Nemotron 3.5 Lightning 30B - free, ~0.3 s TTFT             | Groq gpt-oss-20b     |
| reason   (multi-step/resume) | NVIDIA Nemotron 3 Ultra 550B - most capable free model            | Gemini 3.8 Flash     |
| review   (2nd opinion)       | Gemini 3.6 Flash - a different model family from the writer       | Groq Qwen 3.8, then NVIDIA DeepSeek V4.1 |
Measured on 2026-10-20 (docs/evaluation.md): Groq and NVIDIA Lightning answer in < 0.5 s, Nemotron Ultra ~5 s,
Gemini 3.8 Flash 12-37 s to first token - so Gemini is used where independence or a 1M-token window matters,
not on the latency-critical path. Very long grounded prompts (> LONG_CONTEXT_CHARS) go to Gemini first.

`choose()` upgrades or downgrades by measured request size: a 'grounded' request whose prompt exceeds
LONG_CONTEXT_CHARS stays on Gemini (largest context); a 'reason' request that is short and needs no
multi-step synthesis is downgraded to Gemini Flash (cheaper, faster). A provider whose key is missing or whose
call fails is skipped and the fallback is recorded in the trace - the graph never crashes on a provider error.
"""
from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from typing import AsyncIterator

from openai import AsyncOpenAI


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    key_env: str
    price_in: float    # USD per 1M input tokens (list price; free-tier/credit use costs $0 to the user)
    price_out: float


PROVIDERS = {
    "openai": Provider("OpenAI", os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"), "OPENAI_API_KEY", 0.10, 0.50),
    "groq": Provider("Groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", 0.075, 0.30),
    "gemini": Provider("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/", "GOOGLE_API_KEY", 0.75, 3.75),
    "nvidia": Provider("NVIDIA NIM", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", 0.0, 0.0),
}
M = lambda env, default: os.environ.get(env, default)
ROUTES = {
    # 2026-10-27 paced eval of the 58 command phrasings: Groq gpt-oss-120b 17/17 correct (20b dropped roles: 15/18);
    # Groq's free-tier token limit sends bursts to the fallback, so OpenAI (58/58 on the same set) is the first fallback.
    "plan": [("groq", M("GROQ_PLAN_MODEL", "openai/gpt-oss-120b")), ("openai", M("OPENAI_MODEL", "gpt-6-luna")),
             ("nvidia", M("NVIDIA_FAST_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"))],
    # RAGAS v3 showed the 30B Lightning model was the unfaithful one when it covered for a rate-limited Groq
    # (faithfulness ~0.73 vs 1.0), so the grounded fallback is now the 550B Ultra model.
    "grounded": [("groq", M("GROQ_MODEL", "openai/gpt-oss-120b")), ("nvidia", M("NVIDIA_MODEL", "nvidia/nemotron-3-ultra-550b-a55b")),
                 ("gemini", M("GEMINI_MODEL", "gemini-3.8-flash"))],
    # supervisor plan (2026-10-27, option A): OpenAI first - 58/58 on the command eval and 12/14 on the hard multi-intent /
    # knowledge-vs-search set where Groq scored 10/14; Groq gpt-oss-120b then NVIDIA Lightning as labelled fallbacks
    "supervise": [("openai", M("OPENAI_MODEL", "gpt-6-luna")), ("groq", M("GROQ_PLAN_MODEL", "openai/gpt-oss-120b")),
                  ("nvidia", M("NVIDIA_FAST_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"))],
    # escalation: the fast planner said "out of scope" -> the stronger model re-checks before Jarvis refuses
    "plan_check": [("openai", M("OPENAI_MODEL", "gpt-6-luna")), ("groq", M("GROQ_MODEL", "openai/gpt-oss-120b"))],
    "live": [("nvidia", M("NVIDIA_FAST_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")), ("groq", M("GROQ_FAST_MODEL", "openai/gpt-oss-20b"))],
    "reason": [("nvidia", M("NVIDIA_MODEL", "nvidia/nemotron-3-ultra-550b-a55b")), ("gemini", M("GEMINI_MODEL", "gemini-3.8-flash"))],
    # 2026-10-21 probe: gemini-3.8-flash 30-49 s / 503 "high demand", gemini-3.6-flash ~4 s, Groq Qwen 3.8 0.2 s
    "review": [("gemini", M("GEMINI_REVIEW_MODEL", "gemini-3.6-flash")), ("groq", M("GROQ_REVIEW_MODEL", "qwen/qwen3.8-27b")),
               ("nvidia", M("NVIDIA_REVIEW_MODEL", "deepseek-ai/deepseek-v4.1-flash"))],
}
# OpenAI writes what the user reads (grounded answer, multi-agent synthesis), the job-analysis brief ('live') and the
# supervisor plan ('supervise', own route above). The quick structured steps ('plan': search self-check, RAG query
# rewrite) go to Groq gpt-oss-120b -
# ~0.3 s first token at $0.075/M input vs a multi-second OpenAI call - with NVIDIA Lightning as the fallback (cost +
# latency). 'review' keeps Gemini first (independence). Decided with the user 2026-10-27 (routing option A).
OPENAI_TASKS = ("grounded", "live", "reason")
OPENAI_EFFORT = {"supervise": "none", "plan_check": "none", "plan": "none", "live": "none", "grounded": "low", "reason": "low", "review": "low"}


def openai_model() -> str:
    return os.environ.get("OPENAI_MODEL", "gpt-6-luna")


def fallback_policy() -> str:
    v = os.environ.get("LLM_FALLBACK", "explicit").lower()
    return "off" if v in ("off", "0", "false", "none") else "explicit"


def _openai_extra(model: str, task: str = "") -> dict:
    return {"reasoning_effort": os.environ.get("OPENAI_REASONING_EFFORT") or OPENAI_EFFORT.get(task, "low")}


# Provider-specific switches so reasoning models spend the token budget on the answer, not on hidden thinking.
EXTRA = {
    "openai": _openai_extra,
    "groq": lambda model: {"reasoning_effort": "low"} if "gpt-oss" in model else {"reasoning_effort": "none"} if "qwen" in model else {},
    "gemini": lambda model: {"reasoning_effort": "low"},
    "nvidia": lambda model: {"extra_body": {"chat_template_kwargs": {"thinking": False} if "deepseek" in model else {"enable_thinking": False}}},
}
WHY = {
    "plan": "short structured step (plan / self-check / query rewrite) -> Groq gpt-oss-120b, sub-second and $0.15/M input (cost + latency)",
    "supervise": "supervisor plan: which agents run, multi-intent and follow-up requests -> OpenAI gpt-6-luna (capability: 58/58 vs Groq 54/58 and 12/14 vs 10/14 on the hard set)",
    "plan_check": "fast planner judged the request out of scope -> escalated to the stronger model before refusing (capability)",
    "grounded": "answer must use many retrieved chunks with citations -> fast 120B model with 131k context (capability + latency)",
    "live": "short digest / brief -> free, fastest model (cost + latency)",
    "reason": "multi-step synthesis across agents -> most capable model (capability)",
    "review": "independent second opinion -> different model family than the writer (independence)",
}
OPENAI_WHY = {
    "grounded": "final answer the user reads, must stay faithful to the cited chunks",
    "reason": "multi-agent synthesis the user reads",
    "live": "job-analysis brief the user acts on",
}
LONG_CONTEXT_CHARS = 200_000
# seconds to wait for the first token before moving to the next provider (TTFT budget per task)
FIRST_TOKEN_TIMEOUT = {"supervise": 8, "plan_check": 10, "plan": 8, "grounded": 15, "live": 10, "reason": 30, "review": 20}
SHORT_REASON_CHARS = 2_500


def available(provider: str) -> bool:
    key = os.environ.get(PROVIDERS[provider].key_env, "")
    return bool(key) and "your-" not in key and "placeholder" not in key.lower()


def choose(task: str, prompt_chars: int, agents_used: int = 1) -> dict:
    """Pure decision function (unit-tested): returns the ordered candidates and the rationale."""
    route, why = list(ROUTES[task]), WHY[task]
    primary = None
    if task in OPENAI_TASKS and os.environ.get("JARVIS_PRIMARY_PROVIDER", "openai") == "openai":
        primary = ("openai", openai_model())
    if task == "reason" and prompt_chars < SHORT_REASON_CHARS and agents_used <= 1:
        route = [ROUTES["grounded"][0]] + route
        why = f"short single-agent synthesis ({prompt_chars} chars) -> downgraded to the cheaper, faster model (cost)"
    elif task == "grounded" and prompt_chars > LONG_CONTEXT_CHARS:
        route = [ROUTES["grounded"][2], ROUTES["grounded"][0], ROUTES["grounded"][1]]
        why = f"long prompt ({prompt_chars} chars) -> 1M-token-context model first (capability)"
    if primary:
        route = [primary] + (route if fallback_policy() == "explicit" else [])
        why = f"{OPENAI_WHY.get(task, 'quality-critical step')} -> OpenAI {primary[1]} (capability); " + (
            "configured fallback if it fails: " + " -> ".join(p for p, _ in route[1:]) if len(route) > 1 else "fallback is OFF")
    return {"task": task, "candidates": route, "why": why, "prompt_chars": prompt_chars, "primary": primary[0] if primary else route[0][0]}


def _client(provider: str) -> AsyncOpenAI:
    p = PROVIDERS[provider]
    # no SDK retries: a 429 / 5xx moves straight to the next provider in the route (free tiers rate-limit often),
    # and a provider that does not start streaming within FIRST_TOKEN_TIMEOUT is skipped the same way
    return AsyncOpenAI(api_key=os.environ[p.key_env], base_url=p.base_url, timeout=90, max_retries=0)


# Paid list prices, USD per 1M tokens (in, out), checked 2026-10-21 (sources in docs/evaluation.md).
# This deployment runs on free tiers (Groq free plan, Gemini free tier, NVIDIA build.nvidia.com: free, ~40 RPM),
# so the real bill is $0; the estimate shows what the same traffic would cost on paid plans.
MODEL_PRICES = {"gpt-6-luna": (0.10, 0.50), "openai/gpt-oss-20b": (0.075, 0.30), "openai/gpt-oss-120b": (0.15, 0.60), "gemini-3.8-flash": (0.75, 3.75)}


# ---------------------------------------------------------------- cost meter (Kairo: measure what a daily run costs)
import contextlib as _contextlib  # noqa: E402
import contextvars as _contextvars  # noqa: E402

_METERS: _contextvars.ContextVar = _contextvars.ContextVar("kairo_meters", default=())


class Meter:
    """Adds up every LLM call made inside `with meter():` (including tasks started inside it): calls, tokens and the
    list-price estimate per provider. Calls on free tiers still count, so the estimate is what paid plans would cost."""
    def __init__(self):
        self.calls, self.tokens_in, self.tokens_out, self.usd, self.by = 0, 0, 0, 0.0, {}

    def add(self, provider: str, model: str, tin: int, tout: int, usd: float) -> None:
        self.calls += 1
        self.tokens_in += int(tin or 0)
        self.tokens_out += int(tout or 0)
        self.usd += float(usd or 0)
        k = f"{provider}:{model}"
        b = self.by.setdefault(k, {"calls": 0, "tokens_in": 0, "tokens_out": 0, "usd": 0.0})
        b["calls"] += 1
        b["tokens_in"] += int(tin or 0)
        b["tokens_out"] += int(tout or 0)
        b["usd"] = round(b["usd"] + float(usd or 0), 6)

    def as_dict(self) -> dict:
        return {"calls": self.calls, "tokens_in": self.tokens_in, "tokens_out": self.tokens_out, "usd": round(self.usd, 5),
                "by_model": self.by}


@_contextlib.contextmanager
def meter():
    m = Meter()
    tok = _METERS.set(_METERS.get() + (m,))
    try:
        yield m
    finally:
        _METERS.reset(tok)


def record(provider: str, model: str, tin: int, tout: int) -> float:
    usd = cost(provider, tin, tout, model) if provider in PROVIDERS else 0.0
    for m in _METERS.get():
        m.add(provider, model, tin, tout, usd)
    return usd


def cost(provider: str, tokens_in: int, tokens_out: int, model: str = "") -> float:
    p = PROVIDERS[provider]
    pin, pout = MODEL_PRICES.get(model, (p.price_in, p.price_out))
    return round((tokens_in * pin + tokens_out * pout) / 1e6, 6)


async def stream(task: str, messages: list[dict], agents_used: int = 1, max_tokens: int = 1200,
                 temperature: float = 0.2, json_mode: bool = False) -> AsyncIterator[dict]:
    """Yields {'type': 'route', ...} once, then {'type': 'token', 'text': ...}, then {'type': 'usage', ...}.
    Falls back to the next candidate when a provider is unavailable or fails before the first token."""
    prompt_chars = sum(len(m["content"]) for m in messages)
    decision = choose(task, prompt_chars, agents_used)
    errors = []
    for provider, model in decision["candidates"]:
        if not available(provider):
            errors.append(f"{provider}: no API key configured")
            continue
        t0 = time.perf_counter()
        first = None
        out_chars = 0
        try:
            kwargs = dict(model=model, messages=messages, max_tokens=max_tokens, temperature=temperature, stream=True,
                          stream_options={"include_usage": True})
            if json_mode and provider in ("nvidia", "openai"):   # Groq rejects JSON mode when gpt-oss adds prose; we parse instead
                kwargs["response_format"] = {"type": "json_object"}
            if provider == "openai":
                extra = _openai_extra(model, task)
                kwargs["max_completion_tokens"] = kwargs.pop("max_tokens") + (0 if extra["reasoning_effort"] == "none" else 2000)
                if extra["reasoning_effort"] != "none":
                    kwargs.pop("temperature")              # this model only accepts a custom temperature with effort=none
                kwargs.update(extra)
            else:
                kwargs.update(EXTRA[provider](model))
            deadline = t0 + FIRST_TOKEN_TIMEOUT.get(task, 20)
            resp = await asyncio.wait_for(_client(provider).chat.completions.create(**kwargs), FIRST_TOKEN_TIMEOUT.get(task, 20))
            usage = None
            it = resp.__aiter__()
            while True:
                try:
                    if first is None:     # waiting for the first token: bounded, so a stalled provider is skipped
                        ev = await asyncio.wait_for(it.__anext__(), max(0.1, deadline - time.perf_counter()))
                    else:
                        ev = await it.__anext__()
                except StopAsyncIteration:
                    break
                if getattr(ev, "usage", None):
                    usage = ev.usage
                if not ev.choices:
                    continue
                text = ev.choices[0].delta.content or ""
                if not text:
                    continue
                if first is None:
                    first = time.perf_counter() - t0
                    yield {"type": "route", "task": task, "provider": provider, "provider_name": PROVIDERS[provider].name,
                           "model": model, "why": decision["why"], "fallback_from": errors, "prompt_chars": prompt_chars,
                           "is_fallback": bool(errors) and provider != decision["candidates"][0][0],
                           "primary": decision["candidates"][0][0]}
                out_chars += len(text)
                yield {"type": "token", "text": text}
            if first is None:
                raise RuntimeError("empty response")
            tin = getattr(usage, "prompt_tokens", None) or prompt_chars // 4
            tout = getattr(usage, "completion_tokens", None) or out_chars // 4
            yield {"type": "usage", "provider": provider, "model": model, "tokens_in": tin, "tokens_out": tout,
                   "ttft_s": round(first, 3), "total_s": round(time.perf_counter() - t0, 3), "usd": record(provider, model, tin, tout)}
            return
        except Exception as e:      # provider failure -> next candidate (only if nothing was streamed yet)
            if first is not None:
                yield {"type": "error", "where": f"llm:{provider}", "message": f"stream interrupted: {type(e).__name__}"}
                return
            errors.append(f"{provider}/{model}: {'first-token timeout' if isinstance(e, asyncio.TimeoutError) else type(e).__name__}: {str(e)[:120]}")
    msg = ("OpenAI failed and fallback is OFF (LLM_FALLBACK=off)" if fallback_policy() == "off" and decision["candidates"][0][0] == "openai"
           else "all providers failed")
    yield {"type": "error", "where": "llm", "message": msg, "details": errors}


async def complete(task: str, messages: list[dict], **kw) -> dict:
    """Non-streaming helper: returns {'text', 'route', 'usage', 'error'}."""
    text, route, usage, err = [], None, None, None
    async for ev in stream(task, messages, **kw):
        if ev["type"] == "token":
            text.append(ev["text"])
        elif ev["type"] == "route":
            route = ev
        elif ev["type"] == "usage":
            usage = ev
        elif ev["type"] == "error":
            err = ev
    return {"text": "".join(text), "route": route, "usage": usage, "error": err}
