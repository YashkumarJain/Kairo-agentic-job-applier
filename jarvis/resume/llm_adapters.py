"""Bind the Builder / entailment judge / rubric reviewers to real models.

  writers  -> OpenAI (router task "reason", labeled fallback) AND Gemini each draft every tailored bullet
  judges   -> crossed, never the writer's own family: OpenAI drafts are checked by Gemini (then DeepSeek on NVIDIA),
              Gemini drafts are checked by OpenAI
  scorers  -> NVIDIA Nemotron and Groq Qwen score the finished resume, side by side (advisory); neither wrote or checked it
  (default_reviewers keeps the older Gemini + Groq pair used by builder.build_and_check)
All adapters are async (messages | prompt) -> str and raise on failure, so callers fail closed."""
from __future__ import annotations

import asyncio
import os

from jarvis.llm import router


def task_llm(task: str = "reason", max_tokens: int = 3500, temperature: float = 0.2, json_mode: bool = True):
    async def call(messages):
        r = await router.complete(task, messages, max_tokens=max_tokens, temperature=temperature, json_mode=json_mode)
        if r.get("error") and not r.get("text"):
            raise RuntimeError(str(r["error"])[:200])
        call.last_route = r.get("route")
        call.usage.append(r.get("usage"))
        return r["text"]
    call.usage, call.last_route = [], None
    return call


def direct_llm(provider: str, model: str, max_tokens: int = 2500, temperature: float = 0.0, timeout: float = 60.0):
    """A specific provider/model, bypassing task routing (needed for model-family independence)."""
    async def call(messages):
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        if not router.available(provider):
            raise RuntimeError(f"{provider}: no API key")
        kw = dict(model=model, messages=messages, max_tokens=max_tokens, temperature=temperature)
        if provider == "openai":           # this model takes max_completion_tokens, and a temperature only with effort=none
            effort = router._openai_extra(model, "review")["reasoning_effort"]
            kw["max_completion_tokens"] = kw.pop("max_tokens") + (0 if effort == "none" else 2000)
            if effort != "none":
                kw.pop("temperature")
            kw["reasoning_effort"] = effort
        else:
            extra = getattr(router, "EXTRA", {}).get(provider)
            if extra:
                kw.update(extra(model))
        resp = await asyncio.wait_for(router._client(provider).chat.completions.create(**kw), timeout)
        u = getattr(resp, "usage", None)
        if u is not None:
            router.record(provider, model, getattr(u, "prompt_tokens", 0) or 0, getattr(u, "completion_tokens", 0) or 0)
        return resp.choices[0].message.content or ""
    call.provider, call.model = provider, model
    return call


def default_judge():
    """Fact-checks OpenAI's drafts: Gemini, then NVIDIA-hosted DeepSeek, then Nemotron Lightning (never OpenAI itself).
    Every quote it returns is verified by code (entail.judge_results). Fails closed if all are down."""
    chain = [direct_llm("gemini", os.getenv("GEMINI_REVIEW_MODEL", "gemini-3.6-flash"), timeout=45.0),
             direct_llm("nvidia", os.getenv("NVIDIA_REVIEW_MODEL", "deepseek-ai/deepseek-v4.1-flash"), timeout=30.0),
             direct_llm("nvidia", os.getenv("NVIDIA_JUDGE_BACKUP_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"), timeout=30.0)]

    async def judge(messages):
        judge.provider, err = "unavailable (every fact-checker failed)", None
        for i, j in enumerate(chain):
            try:
                out = await j(messages)
                judge.provider = f"{j.provider} ({j.model})" + ("" if i == 0 else ", Gemini unavailable")
                return out
            except Exception as e:  # noqa: BLE001
                err = e
        raise err
    judge.provider = "gemini"
    return judge


def default_reviewers():
    return (direct_llm("gemini", os.getenv("GEMINI_REVIEW_MODEL", "gemini-3.6-flash")),
            direct_llm("groq", os.getenv("GROQ_REVIEW_MODEL", "qwen/qwen3.8-27b")))


# 2026-10-27 live build: 3.6 Flash hit the free-tier quota (429) and 3.8 Flash timed out at 45-60 s, so Gemini wrote
# nothing. 3.5 Flash-Lite (own quota, ~2 s for 16 bullets) goes second; 3.8 Flash last with a short timeout.
GEMINI_WRITER_MODELS = ("gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash")
GEMINI_TIMEOUTS = {"gemini-3.6-flash": 30.0, "gemini-3.5-flash-lite": 25.0, "gemini-3.8-flash": 25.0}


def openai_judge():
    """Fact-checks Gemini's drafts. Fails closed (raises) when OpenAI is unavailable - no substitute judge."""
    j = direct_llm("openai", router.openai_model(), max_tokens=2500, timeout=90.0)
    j.provider = f"openai ({router.openai_model()})"
    return j


def gemini_writer():
    """Gemini drafts its own version of the bullets (3.6 Flash, then 3.5 Flash-Lite, then 3.8 Flash). Labeled with the model used."""
    models = [os.getenv("GEMINI_WRITER_MODEL")] if os.getenv("GEMINI_WRITER_MODEL") else list(GEMINI_WRITER_MODELS)

    async def call(messages):
        err = None
        for m in models:
            try:
                out = await direct_llm("gemini", m, max_tokens=3500, temperature=0.4, timeout=GEMINI_TIMEOUTS.get(m, 30.0))(messages)
                call.last_model = m
                return out
            except Exception as e:  # noqa: BLE001
                err = e
        raise err or RuntimeError("gemini: no model")
    call.last_model = None
    return call


def writers() -> list[dict]:
    """The two resume writers, each with the judge from the other family. Writers without a key are skipped."""
    out = []
    if router.available("openai") or any(router.available(p) for p in ("nvidia", "groq", "gemini")):
        def pick(provider):            # never the writer's own family (a labeled fallback may have answered for OpenAI)
            if provider == "gemini":
                return openai_judge() if router.available("openai") else None
            return default_judge() if (router.available("gemini") or router.available("nvidia")) else None
        out.append({"name": "OpenAI", "llm": task_llm("reason", max_tokens=3000, temperature=0.4), "judge": pick})
    if router.available("gemini"):
        out.append({"name": "Gemini", "llm": gemini_writer(),
                    "judge": lambda provider: openai_judge() if router.available("openai") else None})
    return out


SCORERS = (("NVIDIA", "nvidia", "NVIDIA_SCORER_MODEL", "nvidia/nemotron-3-ultra-550b-a55b"),
           ("Groq", "groq", "GROQ_SCORER_MODEL", "qwen/qwen3.8-27b"))


def scorers() -> list[dict]:
    """The two independent resume scorers (they never wrote or fact-checked the resume)."""
    return [{"name": name, "provider": prov, "model": os.getenv(env, default),
             "llm": direct_llm(prov, os.getenv(env, default), max_tokens=900, temperature=0.0, timeout=60.0)}
            for name, prov, env, default in SCORERS]
