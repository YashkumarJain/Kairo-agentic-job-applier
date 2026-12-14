"""Reads the job description from the employer's own posting page for ANY company whose posting arrived without
one (the public internship lists only give title + link; Meta, Google, Microsoft, Apple, Amazon and most large
employers run their own careers sites that render in a browser). The eligibility screen can then see requirements
such as "in the process of obtaining a Bachelors or Masters degree" or "is in the process of obtaining a PhD".

Postings already read through the Greenhouse / Lever / Ashby / SmartRecruiters / Workday APIs have descriptions and
are skipped. Uses headless Chromium (Playwright) when installed; otherwise nothing is read and the jobs stay flagged
"requirements not read".

Speed (Cloud Run has 1 vCPU): one browser is launched once per instance and reused; images, fonts, media and
stylesheets are not downloaded; every call has a hard deadline, and pages not read by then are reported as
'skipped' (they stay flagged "requirements not read" instead of slowing the answer down). Pages are cached 1 hour."""
from __future__ import annotations

import asyncio
import html
import json
import re
import time
from urllib.parse import urlparse

SKIP_HOSTS = ("linkedin.com", "indeed.com", "glassdoor.com")         # need a login or block automated reading
_CACHE: dict[str, tuple[float, str]] = {}
TTL = 3600          # 1 h (was 6 h): an employer can edit a posting; a stale copy must not decide eligibility
_START = re.compile(r"(Minimum Qualifications|Responsibilities|About the (role|team)|What you.ll do|Qualifications)", re.I)
_END = re.compile(r"\n(About (?:Meta|Us|the company|Google|Microsoft|Apple|Amazon|NVIDIA)\b|Equal (?:Employment )?Opportunity|"
                  r"[A-Z][\w&. ]{1,40} is (?:proud to be )?an equal opportunity)", re.I)
_GONE = re.compile(r"(job|position|posting|role|requisition)( you were looking for)? (is|has been|was) (no longer available|removed|"
                   r"filled|closed)|no longer accepting applications|job (description )?you were looking for has been removed|"
                   r"this job (has )?expired|page (you requested )?(was )?not found", re.I)
_HEAVY = ("image", "media", "font", "stylesheet")
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"

_PW = None              # (playwright, browser, context), shared by all requests on this instance
_LOCK = asyncio.Lock()


def needs_browser(url: str | None) -> bool:
    """Any employer posting page (careers sites and ATS pages alike) except sites that block automated reading.
    Only postings that still have no description are read, so ATS jobs already read through their APIs are skipped."""
    u = urlparse(url or "")
    host = u.netloc.lower()
    return u.scheme in ("http", "https") and bool(host) and not any(host.endswith(h) for h in SKIP_HOSTS)


def cached(url: str | None) -> str | None:
    hit = _CACHE.get(url or "")
    return hit[1] if hit and time.time() - hit[0] < TTL else None


def remember(url: str | None, text: str | None) -> None:
    """Descriptions read earlier (e.g. stored on the Jobs board) seed the cache so the same page is not read twice."""
    if url and text and len(text) > 300 and url not in _CACHE:
        _CACHE[url] = (time.time(), text)


_LD = re.compile(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)
_LD_FIELDS = ("description", "responsibilities", "qualifications", "educationRequirements", "experienceRequirements",
              "skills", "incentiveCompensation")


def _text(v) -> str:
    """schema.org values may be HTML, lists or {"@type": ..., "description": ...} objects."""
    if isinstance(v, list):
        return "\n".join(_text(x) for x in v)
    if isinstance(v, dict):
        return _text(v.get("description") or v.get("name") or v.get("credentialCategory") or "")
    t = str(v or "").replace("&nbsp;", "\n").replace("\xa0", "\n")       # Meta separates list items with &nbsp;
    t = re.sub(r"<\s*(br|/p|/li|/div|/h\d)\s*/?>", "\n", t, flags=re.I)
    t = re.sub(r"<li[^>]*>", "\n- ", t, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()


_MIN_END = re.compile(r"((?:Intent to return to|Must obtain work authorization)[^\n]{0,160}?"
                      r"(?:internship(?:/co-op)?|program|employment|degree))[ ]+(?=[A-Z])")


def split_marker(text: str) -> bool:
    return bool(_MIN_END.search(text))


def _split_preferred(t: str) -> str:
    """Meta's JSON-LD puts the minimum and preferred lists in one field, joined by a plain space after the minimum
    list's last item ('...after completion of the internship Experience with ...'). The preferred list gets its own
    heading so a preferred 'PhD' line is not read as a requirement."""
    return _MIN_END.sub(lambda m: m.group(1) + "\n\nPreferred Qualifications\n", t, count=1)


def jobposting_text(scripts: list[str]) -> str | None:
    """Description from the posting's schema.org JobPosting (JSON-LD) - present in the server HTML of most large
    employers' careers sites (Meta, Google, Microsoft, Apple, Amazon), so no page rendering is needed."""
    for raw in scripts:
        try:
            d = json.loads(raw.strip())
        except Exception:  # noqa: BLE001
            continue
        for x in (d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []):
            if isinstance(x, dict) and x.get("@type") == "JobPosting":
                parts = []
                for f in _LD_FIELDS:
                    t = _text(x.get(f))
                    if f == "qualifications" and t:
                        t = _split_preferred(t)
                    if t:
                        label = {"responsibilities": "Responsibilities", "qualifications": "Minimum Qualifications",
                                 "educationRequirements": "Education", "experienceRequirements": "Experience"}.get(f)
                        parts.append(f"{label}\n{t}" if label and label.lower() not in t[:40].lower() else t)
                text = "\n\n".join(parts).strip()
                if len(text) > 300:
                    return text[:12000]
    return None


# fetch every posting URL from inside one already-open page of the same site: the site's own cookies and browser
# headers are used (plain HTTP clients get 400 from e.g. Meta), and only the HTML is downloaded - nothing renders
_FETCH_JS = """async ([urls, conc]) => {
  const out = new Array(urls.length); let i = 0;
  const rx = /<script[^>]*application\\/ld\\+json[^>]*>([\\s\\S]*?)<\\/script>/gi;
  async function w() { while (i < urls.length) { const k = i++;
    try { const r = await fetch(urls[k], {credentials: 'include'}); const s = await r.text();
          out[k] = [r.status, [...s.matchAll(rx)].map((m) => m[1])]; } catch (e) { out[k] = [0, []]; } } }
  await Promise.all(Array.from({length: conc}, w)); return out; }"""


def _clean(text: str) -> str:
    m = _START.search(text)
    t = text[max(0, m.start() - 1500):] if m else text
    e = _END.search(t)
    return re.sub(r"\n{3,}", "\n\n", t[: e.start()] if e else t).strip()[:6000]


async def _context():
    global _PW
    async with _LOCK:
        if _PW is not None and _PW[1].is_connected():
            return _PW[2]
        from playwright.async_api import async_playwright
        p = await async_playwright().start()
        browser = await p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"])
        ctx = await browser.new_context(user_agent=_UA)

        async def route(r):
            if r.request.resource_type in _HEAVY:
                await r.abort()
            else:
                await r.continue_()
        await ctx.route("**/*", route)
        _PW = (p, browser, ctx)
        return ctx


async def read_descriptions(jobs: list[dict], max_pages: int = 10, concurrency: int = 4, timeout_s: float = 12.0,
                            deadline_s: float = 20.0, render: bool = False) -> dict:
    """Fills job['description'] in place for postings without one. Returns {'read', 'failed', 'skipped', 'note'}.
    Never takes much longer than `deadline_s`: pages still loading then are cancelled and counted as skipped."""
    todo, read, failed = [], 0, 0
    for j in jobs:
        url = j.get("apply_url")
        if (j.get("description") or "").strip() or not needs_browser(url):
            continue
        hit = None if render else cached(url)
        if hit:
            j["description"], j["description_source"] = hit, "employer page (browser)"
            read += 1
        elif len(todo) < max_pages:
            todo.append(j)
    if not todo:
        return {"read": read, "failed": 0, "skipped": 0, "note": None}
    try:
        import playwright  # noqa: F401
    except ImportError:
        return {"read": read, "failed": 0, "skipped": len(todo), "note": "browser reader not installed"}
    t_launch = time.monotonic()
    try:
        ctx = await _context()
    except Exception as e:  # noqa: BLE001 - e.g. Chromium missing on this machine
        return {"read": read, "failed": 0, "skipped": len(todo), "note": f"browser unavailable ({type(e).__name__})"}
    launch_s = round(time.monotonic() - t_launch, 2)        # > 0 only when Chromium starts on this instance
    sem = asyncio.Semaphore(concurrency)
    t_end = time.monotonic() + deadline_s

    def take(j, text, how):
        nonlocal read
        j["description"], j["description_source"] = text, how
        _CACHE[j["apply_url"]] = (time.time(), text)
        read += 1

    async def fast(host_jobs):
        """One page of the site is opened (no waiting for rendering); every posting is then fetched from inside it and
        its JobPosting JSON-LD read. Returns the jobs that had none (they fall back to rendering). At most
        `concurrency` sites are open at once (a broad search touches 50+ sites; opening them all at the same time
        took ~5 GB of browser memory locally, more than a 2 GiB Cloud Run instance has)."""
        async with sem:
            return await _fast(host_jobs)

    async def _fast(host_jobs):
        page = await ctx.new_page()
        rest = list(host_jobs)
        try:
            await page.goto(host_jobs[0]["apply_url"], timeout=timeout_s * 1000, wait_until="domcontentloaded")
            own = jobposting_text(_LD.findall(await page.content()))
            if own:
                take(host_jobs[0], own, "employer page (JobPosting data)")
            urls = [j["apply_url"] for j in host_jobs[1:]]
            res = await page.evaluate(_FETCH_JS, [urls, 8]) if urls else []
            for j, (status, scripts) in zip(host_jobs[1:], res):
                text = jobposting_text(scripts) if status == 200 else None
                if text:
                    take(j, text, "employer page (JobPosting data)")
            rest = [j for j in host_jobs if not (j.get("description") or "").strip()]
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - everything left falls back to rendering
            pass
        finally:
            try:
                await page.close()
            except Exception:  # noqa: BLE001
                pass
        return rest

    async def one(j):
        nonlocal failed
        async with sem:
            page = await ctx.new_page()
            try:
                await page.goto(j["apply_url"], timeout=timeout_s * 1000, wait_until="domcontentloaded")
                try:
                    # a removed posting's message ends the wait too, so a dead link is reported in seconds
                    await page.wait_for_selector("text=/Qualifications|Responsibilities|no longer (available|accepting)|"
                                                 "has been removed|job (has )?expired|page not found/i", timeout=timeout_s * 1000)
                except Exception:  # noqa: BLE001 - take whatever rendered
                    pass
                body = await page.inner_text("body")
                if _GONE.search(body[:3000]):
                    j["posting_removed"] = True              # the employer took the posting down
                    failed += 1
                    return
                text = _clean(body)
                if len(text) > 300:
                    take(j, text, "employer page (browser)")
                else:
                    failed += 1
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                failed += 1
            finally:
                try:
                    await page.close()
                except Exception:  # noqa: BLE001
                    pass

    async def run_all():
        by_host: dict[str, list] = {}
        for j in todo:
            by_host.setdefault(urlparse(j["apply_url"]).netloc.lower(), []).append(j)
        left = list(todo) if render else []
        if not render:
            for part in await asyncio.gather(*[fast(v) for v in by_host.values()]):
                left += part
        await asyncio.gather(*[one(j) for j in left])

    task = asyncio.ensure_future(run_all())
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=max(0.1, t_end - time.monotonic()))
    except asyncio.TimeoutError:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    skipped = sum(1 for j in todo if not (j.get("description") or "").strip()) - failed
    return {"read": read, "failed": failed, "skipped": max(0, skipped), "note": None, "browser_start_s": launch_s}
