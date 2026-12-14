# Kairo - implementation document (Jarvis v3 → Kairo, 2026-11-04)

Kairo is the owner-only v3 app (Cloud Run service `jarvis-v3`). The submitted v2 app and the demo mode are unchanged.
This document covers all 24 points of the Kairo brief, with the decisions agreed with the owner, and the evidence for each.

## Decisions agreed before building

| # | Question | Decision |
|---|---|---|
| A | Colour | Keep electric blue `#00B7FF`, glass UI |
| B | Name | **Kairo**, wake phrase **"Hey Kairo"** (v2 is not renamed) |
| C | Demo mode | Untouched; Kairo stays owner-only |
| D | After 24 h | Job moves to **Resume page → Resume Ready** |
| E | Auto-apply | Kept, but **never submits without approval** - per application **and** in batches |
| F | Email | Outlook dropped; **owner@example.com** on resumes, applications and email tracking |
| - | Voice | ElevenLabs (free tier is enough) with the browser's own voice as fallback; wake word works on every screen, mic off by default (toggle) + push-to-talk |
| - | Daily cap | 40 new postings per run |
| - | Posting time | Verified from the ATS, the posting page, the job list or a web search; if nothing confirms it, the job is not shown (date-only answers are accepted - "not strict") |
| - | Build all | One resume at a time, through the same function as a single Build resume |
| - | Default theme | Dark (wave background); light theme kept as approved |
| - | Deploy | Only after the owner's go-ahead |

## The 24 points

1. **Implementation document** - this file.
2. **Rename** - title, brand mark ("K"), assistant intro, Kairo Fill, every UI string, owner-only error message (`static/index.html`, `static/*.js`, `jarvis/v3/routes.py`). Internal module names stay (`jarvis/…`) so nothing else breaks.
3. **Glass UI from the references** - `static/kairo.css`: background scene (dark: navy night, horizon glow, five slow wave layers, darker toward the bottom; light: sky image `static/kairo-light.jpg`), glass panels (translucent fill + `backdrop-filter: blur(22px) saturate(160%)` + 1px light edge + top highlight + soft shadow), pill navigation, and **per-column tinted glass cards** (each column keeps its own colour; cards are tinted in it).
4. **Dark / light toggle** - ☀/☾ button in the top bar; dark by default; remembered per device (applied before first paint, no flash).
5. **Reduced motion + fallbacks** - `prefers-reduced-motion` stops the waves, glows, pulses, shimmer and hover lifts; browsers without `backdrop-filter` get solid panels so text stays readable.
6. **24-Hour Jobs screen** (the only new screen) - `view-fresh` in `index.html`, `static/kairo.js`, `GET /api/fresh`. KPIs (fresh postings, resumes ready, next run, last run cost), Run now / Pause / Retry failed, live activity line, four-column pipeline (Analyzing · Building resume · Resume ready · Needs attention), run history with cost.
7. **Card details** - company, role, location, verified posting age and its source ("employer's greenhouse job board (API time)", "the posting page (schema.org datePosted)", "web search (linkedin.com)"), "date only" when that is all that is known, countdown to the 24-hour move, ATS/quality on ready cards, the real reason on attention cards; View / Download / Details / Posting ↗ / Retry.
8. **Accurate statuses** - stages come only from stored results (`fresh.stage_of`): screening result, fit gate, an existing resume, or a recorded failure; the item being worked on comes from the durable queue.
9. **Build All fixed** - root cause: the queue and its progress lived in one server process's memory, while Cloud Run runs up to two copies and restarts them - the page's polls could land on the copy that knew nothing, and a restart lost the queue. New `jarvis/v3/jobqueue.py`: one document per queue in Firestore, a renewable lease so exactly one worker runs it, items **one at a time** through `main._build_and_save` (the same function as the Build resume button), take-over by any copy when a lease expires, and readable errors (an `ExceptionGroup` is unwrapped to its real cause).
10. **Retries + Retry failed** - transient errors (timeouts, 429/5xx, provider outages, a restart mid-item) are retried once automatically; anything else is marked failed with its reason; **Retry failed** re-queues them (Build all, Analyze all, daily run).
11. **Activity / timing line** - the existing live agent bar plus the queue line ("Build all resumes: 3 of 12 · now: Databricks - Data Science Intern (72s)"), and on 24-Hour Jobs "Daily run · job 4 of 6 · … · 1m 12s".
12. **Master data update** - `private/profile.json`, `style_guide.json`, `email_tracking.json` → Gmail address; `private/apply_answers.json` → gender Male, Hispanic/Latino No, race Asian, address 123 Example St, Los Angeles, CA 90007, phone type Home Cellular, country code +1, "How did you hear" → the company's website option, "Previously worked for <company>" → Yes only for EY / USC. Rules in `jarvis/v3/apply/answers.py`.
13. **Gmail** - `jarvis/v3/gmail_bridge.py` reads owner@example.com directly (IMAP, app password, read-only, own sent mail ignored; old Outlook forwards still parsed); `mail.mailbox()`; Application Dashboard text; checked every 3 h and on every daily-run tick.
14. **OpenAI model ID verified** (2026-11-04, with the project's key): `gpt-6-luna` is listed by `/v1/models` (96 models visible; `gpt-6-astra`, `gpt-6-luna`, `gpt-6-sol`, `gpt-6.1-sol`, `gpt-6.1-terra`), `retrieve` works, and a chat call returned `model: gpt-6-luna`.
15. **VoiceStudio evaluation** - AGPL-3.0 (hosting it on the site would require publishing Kairo's source) and a heavy desktop/GPU app: not used. AQUA (akash-ravi/AQUA) has no licence (all rights reserved): its code is not copied; only the idea (wake word → speech-to-text → answer → speech) is reused.
16. **"Hey Kairo"** - `jarvis/v3/voice.py` + voice panel in `static/kairo.js`. Wake phrase spotted in the browser (Chrome/Edge) **only while you switch listening on** (off by default), on every screen; push-to-talk works everywhere. Commands are transcribed by ElevenLabs Scribe v2 (key stays on the server; "Cairo"/"Kyro" etc. count as "Kairo") and answers are spoken by ElevenLabs Flash v2.5; browser speech is the fallback. Voice can navigate, run the daily search, find jobs, switch theme, read a status and ask the assistant - it **cannot approve or submit** (refused in the client; the submit endpoints need a click).
17. **Several images at once** - the upload button takes up to 10 files; `POST /api/board/upload` accepts `files: [...]`; jobs found in several files are de-duplicated.
18. **Every PDF page** - all pages (up to 40) are read; text pages in ~14k-character chunks; scanned pages (no text layer) are rendered with pypdfium2 and read by the vision model.
19. **Automatic official-link validation** - `intake.check_link`: ATS links are checked through the employer's board API, other links are opened and must name the company and most of the title and must not say the posting is closed; social/aggregator links never count. Used for uploads and for links you paste in Needs Review; failures go to Needs Review with the reason.
20. **Daily run at 6 AM PT** - `fresh.due()`/`next_run_at()` use `America/Los_Angeles` (DST-safe). Cloud Scheduler: the hourly tick plus a new `kairo-daily-window` job every 5 minutes 6:00-8:55 AM PT (Cloud Scheduler time zone), so the run starts at 6:00 and the server stays awake and resumes the queue until it is done. Run now, Pause/Resume, last and next run on the screen.
21. **24-hour move, server-side** - `fresh_until = verified posting time + 24 h`; `fresh.expire()` runs on every scheduler tick and before `/api/board` and `/api/fresh` answer, so it does not depend on the page; the Resume page hides jobs still on 24-Hour Jobs and shows them in Resume Ready once they move.
22. **Freshness, dedupe, isolation** - only postings from the last 24 h; jobs already analyzed / with a resume / rejected / already fresh are skipped; newest first, capped at 40; the daily search does not mark feed jobs as "seen" (Find jobs still sees them); everything is owner-only (demo untouched; tests check 401 for every new route with auth on).
23. **Tests** - `tests/test_kairo_offline.py` (28 tests: queue order, one-at-a-time, transient retry, retry failed, lease take-over, stop; DST schedule; posting-time sources; 24 h window, cap, dedupe; expire; daily run; cost record; PDF pages incl. scanned; link check; upload dedupe; wake phrase; voice cannot submit; stated form answers; cost meter; connector timestamps; gaps models) and `tests/test_kairo_http_prod.py` (new routes, gaps no longer 422, unapproved submit → 409, owner-only gate). Existing suites updated for approval-before-submit and Gmail.
24. **Evidence** - see "Evidence" below.

## Auto-apply with approval (decision E)

`Prepare` (one card or **Prepare applications** for all good-fit Resume Ready cards) fills the form and stops before Submit; the
card then shows **Filled - waiting for your approval** with the screenshot and every answer used. **Approve & submit** (one card)
or **Approve all prepared (N)** (batch, after a confirmation listing every job) sets `apply.approved` and queues the submit.
`runner.apply_one` refuses a real submit without `approved` (the bot is not even opened), `POST /api/apply/{key}/run` with
`dry_run=false` answers 409 unless approved, the scheduler only resumes approved submissions, and voice cannot approve.

## Evidence (2026-11-04)

- Live end-to-end daily run (live feeds + live LLMs, memory board, cap 3 for the test): 30 postings found, 13 older than 24 h,
  0 unverified, 3 kept (one by the Lever API time, two by the posting page's schema.org date); analyzed and built **one at a time**:
  2 resumes built (76 s and 102 s), 1 not built because the screen marked it Needs review. Measured LLM cost (list prices):
  **$0.0148 and $0.0089 per built resume, $0.024 for the run** → about **$0.40-0.60 for a full 40-job day** at list prices
  (OpenAI is the only paid provider in use; Groq/NVIDIA/Gemini calls are free-tier). Tavily web checks use search credits.
- ElevenLabs: speech-to-text and text-to-speech both pass with the restricted key (TTS → STT round trip returned
  "Hey, Cairo, show me the 24-hour jobs" → wake=true, command "show me the 24-hour jobs").
- Gmail: IMAP sign-in to owner@example.com succeeds with the app password.
- Undergrad import verified: the 11 VESIT course projects and the B.E. record are in the resume agent's library (28 records).
- Screenshots of every screen in both themes (desktop and phone): `docs/kairo_screens/`.

## Not done / known limits

- Wake word needs Chrome or Edge (browser speech recognition); other browsers get push-to-talk.
- Greenhouse email security codes still stop the cloud bot (goes to Needs you) - pending, see V3_PENDING.md P3.
- The daily run builds resumes ~1.5-2 min each: 40 jobs ≈ 60-80 min, so the batch is ready around 7:00-7:30 AM PT.
- Two older tests fail in the cloud sandbox for reasons unrelated to Kairo (`test_planner_offline` waits on network retries,
  `test_live_fixes_offline` reads a cached page); they were failing before these changes.
