"""Resume agent steps around the deterministic composer (no MCP import, so they run in scripts and on the laptop):

    tailor_step  OpenAI and Gemini each draft the tailored bullets; cross-family fact-check; best passing draft per bullet
    review_step  NVIDIA and Groq score the rendered resume side by side (advisory) and the score report gets both
"""
from __future__ import annotations

from pathlib import Path


async def tailor_step(c: dict, job_text: str, title: str, profile: dict, evidence: dict | None) -> dict:
    from jarvis.analysis.keywords import extract_job_keywords
    from jarvis.resume.builder import merged_evidence
    from jarvis.resume.llm_adapters import writers
    from jarvis.resume.tailor import tailor_dual
    ws = writers()
    if not ws:
        return {"note": "No LLM key configured: selection and order tailored, wording kept as verified."}
    try:
        return await tailor_dual(c["doc"], title, job_text, extract_job_keywords(job_text, title), profile,
                                 merged_evidence(profile, evidence or {}), ws)
    except Exception as e:  # noqa: BLE001 - the verified selection still stands
        return {"note": f"Wording step unavailable ({type(e).__name__}); selection and order tailored, wording kept as verified."}


async def review_step(resume_path: str | Path, job_text: str, report_path: str | Path | None, tailoring: dict | None) -> dict:
    import asyncio
    from jarvis.resume.docx_render import docx_text
    from jarvis.resume.llm_adapters import scorers
    from jarvis.resume.reviewers import add_to_report, review
    text = await asyncio.to_thread(docx_text, Path(resume_path))
    ai = await review(text, job_text, scorers())
    if report_path:
        try:
            await asyncio.to_thread(add_to_report, report_path, ai, tailoring)
        except Exception as e:  # noqa: BLE001 - the scores still go back to the board
            ai["report_error"] = type(e).__name__
    return ai
