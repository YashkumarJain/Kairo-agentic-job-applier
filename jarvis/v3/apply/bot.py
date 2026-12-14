"""Cloud auto-apply bot: opens the employer's own Greenhouse / Lever / Ashby form in headless Chromium, fills it with the
answer resolver, attaches the tailored resume and submits. Any doubt (new question, puzzle, CAPTCHA challenge, sign-in,
form error, unconfirmed result) stops the run and the job goes to "Needs you" with the reason. It never solves CAPTCHAs."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.request import Request, urlopen

from jarvis.discovery import ats
from jarvis.v3.apply import answers as A

CORE = (Path(__file__).resolve().parents[3] / "static" / "fillcore.js").read_text(encoding="utf-8")
SUPPORTED = ("greenhouse", "lever", "ashby")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36")


def _gh_token(company: str | None, job_id: str) -> str | None:
    """Company-hosted Greenhouse page (…?gh_jid=123): find the board token from the company name."""
    for slug in {re.sub(r"[^a-z0-9]", "", (company or "").lower()), re.sub(r"[^a-z0-9]+", "-", (company or "").lower()).strip("-")}:
        if not slug:
            continue
        try:
            with urlopen(Request(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}", headers={"User-Agent": UA}), timeout=15) as r:
                if r.status == 200:
                    return slug
        except Exception:  # noqa: BLE001
            continue
    return None


def form_target(apply_url: str | None, company: str | None = None) -> tuple[str | None, str | None, str]:
    """-> (ats kind, form URL, reason). kind None means 'not auto-submittable'."""
    from jarvis.v3 import practice
    if practice.is_practice_url(apply_url):                 # demo: the practice employer site on this deployment
        return "practice", apply_url, ""
    ref = ats.parse_ats_url(apply_url or "") if apply_url else None
    if not ref:
        return None, None, "this employer's site is not Greenhouse, Lever or Ashby"
    if ref.kind not in SUPPORTED:
        return None, None, f"{ref.kind.capitalize()} applications are filled by you with Jarvis Fill"
    if not ref.job_id:
        return None, None, "the link is not a single job posting"
    if ref.kind == "greenhouse":
        token = ref.token or _gh_token(company, ref.job_id)
        if not token:
            return None, None, "could not find this company's Greenhouse board"
        return "greenhouse", f"https://job-boards.greenhouse.io/embed/job_app?for={token}&token={ref.job_id}", ""
    if ref.kind == "lever":
        return "lever", f"https://jobs.lever.co/{ref.token}/{ref.job_id}/apply", ""
    return "ashby", f"https://jobs.ashbyhq.com/{ref.token}/{ref.job_id}/application", ""


async def _shot(page) -> str | None:
    try:
        return base64.b64encode(await page.screenshot(type="jpeg", quality=45, full_page=True, timeout=15000)).decode()
    except Exception:  # noqa: BLE001
        try:
            return base64.b64encode(await page.screenshot(type="jpeg", quality=45, timeout=10000)).decode()
        except Exception:  # noqa: BLE001
            return None


def _filled(f: dict) -> bool:
    v = f.get("value")
    if f.get("kind") == "combobox":
        return bool(v) and not re.fullmatch(r"(select|choose)\.*", str(v).strip(), re.I)
    if isinstance(v, list):
        return bool(v)
    if isinstance(v, bool):
        return v
    return bool(str(v or "").strip())


async def run(*, apply_url: str, job: dict, ctx: A.Ctx, resume: tuple[str, bytes] | None, dry_run: bool = False,
              essay_fn=None, draft_fn=None, launch=None, code_fn=None) -> dict:
    kind, url, why = form_target(apply_url, job.get("company"))
    from jarvis.v3 import practice
    demo_stop = practice.enabled() and kind != "practice"   # fictional candidate: never submit to a real employer
    out = {"ats": kind, "url": url, "at": time.time(), "dry_run": dry_run or demo_stop}
    if not kind:
        return {**out, "state": "needs_you", "reason": why}
    if not resume:
        return {**out, "state": "needs_you", "reason": "no tailored resume file yet"}
    from playwright.async_api import async_playwright
    tmpdir = tempfile.mkdtemp(prefix="jarvis_apply_")
    rpath = os.path.join(tmpdir, re.sub(r"[^\w.\- ]", "_", resume[0]) or "resume.docx")
    Path(rpath).write_bytes(resume[1])
    async with async_playwright() as p:
        browser = await (launch(p) if launch else p.chromium.launch(args=["--no-sandbox", "--disable-blink-features=AutomationControlled"]))
        try:
            ctxb = await browser.new_context(bypass_csp=True, locale="en-US", timezone_id="America/Los_Angeles", user_agent=UA,
                                             viewport={"width": 1280, "height": 900})
            page = await ctxb.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                try:
                    await page.wait_for_load_state("networkidle", timeout=12000)
                except Exception:  # noqa: BLE001
                    pass
            except Exception as e:  # noqa: BLE001
                return {**out, "state": "failed", "reason": f"could not open the application page ({str(e)[:120]})"}
            await page.evaluate(CORE + ";window.JarvisFillCore=JarvisFillCore;")
            sig = await page.evaluate("JarvisFillCore.signals()")
            if sig.get("closed"):
                return {**out, "state": "closed", "reason": "the posting is closed or no longer accepting applications", "shot": await _shot(page)}
            fields = await page.evaluate("JarvisFillCore.scan()")
            for _ in range(12):                       # Ashby & co. load the form after the page ("Fetching application form...")
                if len(fields) >= 2:
                    break
                await page.wait_for_timeout(2500)
                fields = await page.evaluate("JarvisFillCore.scan()")
            if len(fields) < 2:
                return {**out, "state": "needs_you", "reason": "no application form found on the page (waited 30 s)", "shot": await _shot(page)}
            for f in fields:
                if f["kind"] == "combobox" and not f.get("options"):
                    f["options"] = await page.evaluate("(id)=>JarvisFillCore.comboOptions(id)", f["id"])
            res = A.resolve(fields, ctx)
            if ctx.autopilot:                         # Kairo autopilot: new questions and essays answered from your records
                ap = await A.autopilot_answers(res["pending"], res["essays"], ctx)
                res["answers"] += ap["answers"]
                out["autopilot"] = {"answered": [_public(a) for a in ap["answers"]], "pending_before": len(res["pending"])}
                out["learned_pending"] = [p for p in res["pending"] if any(a["id"] == p["id"] for a in ap["answers"])]
                out["_auto_raw"] = [{k: a.get(k) for k in ("id", "value", "option", "options", "check")} for a in ap["answers"]]
                res["pending"], res["essays"] = ap["still"], []
            # essays: "why this company" goes out automatically when every check passes; others wait for your approval
            drafts = await (essay_fn or A.draft_essays)(res["essays"], ctx) if res["essays"] else {}
            for e in res["essays"]:
                d = drafts.get(e["id"]) or {}
                if e["auto"] and d.get("text") and not d.get("problems"):
                    res["answers"].append({"id": e["id"], "label": e["label"], "value": d["text"], "source": "written for this job"})
                else:
                    res["pending"].append({"id": e["id"], "label": e["label"], "kind": "textarea", "options": [], "required": e["required"],
                                           "key": e["key"], "category": None, "draft": d.get("text") or None,
                                           "why": ("check failed: " + "; ".join(d.get("problems") or [])) if d.get("problems") else
                                                  "answer about your experience - approve the draft once"})
            out.update({"fields": len(fields), "answers_used": [_public(a) for a in res["answers"]], "skipped": res["skipped"]})
            if res["human"]:
                return {**out, "state": "needs_you", "reason": "; ".join(sorted({h["reason"] for h in res["human"]})),
                        "human": res["human"], "pending": res["pending"], "shot": await _shot(page)}
            if res["pending"]:
                await (draft_fn or A.draft_pending)(res["pending"], ctx)
                return {**out, "state": "needs_answer", "reason": f"{len(res['pending'])} new question(s) need your answer once",
                        "pending": res["pending"]}
            # ---- fill
            files = [a for a in res["answers"] if a.get("file")]
            rest = [{k: v for k, v in a.items() if k in ("id", "value", "option", "options", "check", "search")} for a in res["answers"] if not a.get("file")]
            report = await page.evaluate("(a)=>JarvisFillCore.fill(a)", rest)
            for a in files:
                try:
                    await page.locator(f'[data-jfid="{a["id"]}"]').first.set_input_files(rpath, timeout=15000)
                except Exception as e:  # noqa: BLE001
                    report.append({"id": a["id"], "ok": False, "why": f"resume upload failed: {str(e)[:80]}"})
            await page.wait_for_timeout(1500)
            # questions that appear only after earlier answers (e.g. a signature block): resolve and fill them too (2 rounds max)
            known = {f["id"] for f in fields}
            for _round in range(2):
                now = await page.evaluate("JarvisFillCore.scan()")
                new = [f for f in now if f["id"] not in known]
                if not new:
                    break
                known |= {f["id"] for f in new}
                for f in new:
                    if f["kind"] == "combobox" and not f.get("options"):
                        f["options"] = await page.evaluate("(id)=>JarvisFillCore.comboOptions(id)", f["id"])
                r2 = A.resolve(new, ctx)
                if ctx.autopilot and (r2["pending"] or r2["essays"]):
                    ap2 = await A.autopilot_answers(r2["pending"], [e for e in r2["essays"] if e["required"]], ctx)
                    r2["answers"] += ap2["answers"]
                    r2["pending"], r2["essays"] = ap2["still"], []
                if r2["human"]:
                    return {**out, "state": "needs_you", "reason": "; ".join(sorted({h["reason"] for h in r2["human"]})), "shot": await _shot(page)}
                if r2["pending"] or [e for e in r2["essays"] if e["required"]]:
                    pend = r2["pending"] + [{"id": e["id"], "label": e["label"], "kind": "textarea", "options": [], "required": True,
                                             "key": e["key"], "category": None, "draft": None, "why": "new question"} for e in r2["essays"] if e["required"]]
                    await (draft_fn or A.draft_pending)(pend, ctx)
                    return {**out, "state": "needs_answer", "reason": f"{len(pend)} new question(s) need your answer once", "pending": pend}
                res["answers"] += r2["answers"]
                out["answers_used"] += [_public(a) for a in r2["answers"]]
                report += await page.evaluate("(a)=>JarvisFillCore.fill(a)", [{k: v for k, v in a.items() if k in ("id", "value", "option", "options", "check", "search")}
                                                                              for a in r2["answers"] if not a.get("file")])
                await page.wait_for_timeout(1000)
            after = {f["id"]: f for f in await page.evaluate("JarvisFillCore.scan()")}
            bad = [r for r in report if not r.get("ok")]
            missing = [f for f in after.values() if f.get("required") and not _filled(f)]
            out["fill_report"] = report
            if bad or missing:
                labels = [next((a["label"] for a in res["answers"] if a["id"] == r["id"]), r["id"]) + (f" ({r.get('why')})" if r.get("why") else "") for r in bad]
                labels += [f["label"] for f in missing if f["id"] not in {r["id"] for r in bad}]
                return {**out, "state": "needs_you", "reason": "could not fill: " + "; ".join(x[:80] for x in labels[:6]), "shot": await _shot(page)}
            if dry_run:
                return {**out, "state": "dry_run", "reason": "filled everything; not submitted (test run)", "shot": await _shot(page)}
            if demo_stop:
                return {**out, "state": "needs_you", "reason": "demo account: Kairo filled every field and stopped before Submit - the demo "
                        "candidate is fictional, so it never applies to a real employer (use the practice employer site to see Submit)",
                        "shot": await _shot(page)}
            # ---- submit (one click) and read the result
            btn = page.get_by_role("button", name=re.compile(r"submit application|submit|send application", re.I))
            n = await btn.count()
            if not n:
                btn = page.locator("button[type=submit], input[type=submit]")
                n = await btn.count()
            if not n:
                btn = page.get_by_role("button", name=re.compile(r"^\s*apply\b", re.I))
                n = await btn.count()
            if not n:
                return {**out, "state": "needs_you", "reason": "could not find the Submit button", "shot": await _shot(page)}
            start_url, start_ts = page.url, time.time()
            await btn.nth(n - 1).click(timeout=15000)
            state, reason = "unverified", "clicked Submit but the page did not confirm it - check your email before retrying"
            for i in range(90 if code_fn else 30):
                await page.wait_for_timeout(1000)
                try:
                    await page.evaluate(CORE + ";window.JarvisFillCore=JarvisFillCore;") if i % 5 == 0 else None
                    s2 = await page.evaluate("JarvisFillCore.signals()")
                except Exception:  # noqa: BLE001 - navigating
                    continue
                if s2.get("success") or re.search(r"confirm|thank|success", s2.get("url", ""), re.I) and s2.get("url") != start_url:
                    state, reason = "submitted", "submitted by the agent; the employer's confirmation page appeared"
                    break
                if s2.get("code_needed") and code_fn and not out.get("code_entered"):
                    # Greenhouse-style "enter the security code we emailed you": read it from your Gmail and enter it
                    code = await code_fn(start_ts)
                    if code:
                        ok_code = await page.evaluate("(c)=>JarvisFillCore.enterCode(c)", code)
                        out["code_entered"] = bool(ok_code)
                        if ok_code:
                            sb = page.get_by_role("button", name=re.compile(r"submit|verify|continue", re.I))
                            if await sb.count():
                                await sb.nth(await sb.count() - 1).click(timeout=15000)
                            continue
                    state, reason = "needs_you", "the site emailed a security code and Kairo could not read it from Gmail - enter it yourself"
                    break
                if s2.get("challenge"):
                    state, reason = "needs_you", "a CAPTCHA puzzle appeared after Submit - finish it yourself (Kairo Fill keeps your answers)"
                    break
                if i >= 6 and s2.get("errors"):
                    state, reason = "needs_you", "the form showed errors after Submit: " + " | ".join(s2["errors"][:3])
                    break
            return {**out, "state": state, "reason": reason, "shot": await _shot(page)}
        finally:
            await browser.close()


def _public(a: dict) -> dict:
    """What is shown on the card: never the password."""
    v = "••••••" if a.get("sensitive") else (a.get("option") or a.get("value") or (", ".join(a.get("options") or [])) or
                                          ("resume attached" if a.get("file") else ("checked" if a.get("check") else "")))
    return {"label": (a.get("label") or "")[:200], "answer": str(v)[:600], "source": a.get("source")}
