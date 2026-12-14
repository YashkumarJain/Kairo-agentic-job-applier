# Kairo: an agent that finds internships, decides which to apply to, and applies (CSCI 599 Assignment 4 capstone)

Kairo is a single-owner job-application agent. Every morning it finds internships posted in the last 24 hours, screens
them for eligibility (location, dates, work authorization), builds a tailored one-page resume for each one that fits,
lets a supervising agent decide which to apply to, and applies: the cloud agent fills Greenhouse / Lever / Ashby
forms, and the Kairo Fill Chrome extension submits from the owner's own browser, handing any CAPTCHA or unanswerable
question back to the owner in a labelled tab. A chat assistant (LangGraph supervisor with job-search, knowledge-RAG,
job-analysis and resume agents) answers questions over 7,765 indexed posting / playbook chunks with citations.

- Demo video (13:50, one continuous recording, no pauses or edits): https://youtu.be/2KzC2mnMhDs
- Evaluation report (metrics, attacks, failure modes, cost): [`docs/EVALUATION_REPORT.md`](docs/EVALUATION_REPORT.md)
- Architecture: [`docs/architecture.md`](docs/architecture.md) · Kairo features: [`docs/KAIRO.md`](docs/KAIRO.md)
- Process log: [`PROCESS_LOG.md`](PROCESS_LOG.md) · Earlier Assignment 2 README: [`docs/README_jarvis_v2_assignment2.md`](docs/README_jarvis_v2_assignment2.md)

## What is new in this capstone (and what is not)
Kairo is not an extension of Assignment 3 (the "Hey YJ" OpenClaw personal assistant); no Assignment 3 code is used.
It does reuse my own Assignment 1-2 job-search chat (LangGraph supervisor, job search, posting analysis, RAG index, resume
builder) as its starting point. Everything below was designed and built for the capstone:

| New in Assignment 4 | Where |
|---|---|
| Autonomous pipeline: daily 24-hour search -> screening -> tailored resume -> supervising agent decides apply / skip / hold -> apply | `jarvis/v3/fresh.py`, `jarvis/v3/apply/supervisor.py`, `jarvis/v3/apply/runner.py` |
| Browser automation: Playwright bot + Kairo Fill Chrome extension sharing one fill engine | `jarvis/v3/apply/bot.py`, `static/fillcore.js`, `static/ext/` |
| Email agent: Gmail (read-only) moves each application card (OA, interview, rejection, offer) and creates calendar events | `jarvis/v3/mail.py`, `jarvis/v3/gmail_bridge.py` |
| Long-term memory in chat (remember / forget, used by every new conversation and the job search) | `jarvis/v3/memory.py` |
| Durable work queue with leases (work resumes on a new Cloud Run instance) | `jarvis/v3/jobqueue.py` |
| Layered guardrails (injection removal at every boundary, forbidden fields, site allowlist, memory-poisoning guard, approval gate, rate limits) | `jarvis/v3/guard.py`, `jarvis/v3/memory.py`, `jarvis/v3/apply/*` |
| Agentic RAG loop (judge, re-fetch, all-conditions filter) on top of the Assignment 2 index | `jarvis/graph.py` (`knowledge`), `jarvis/rag/store.py` (`retrieve_all_terms`) |
| Resume five-part story check that gates auto-apply | `jarvis/resume/bullet_parts.py`, `jarvis/v3/resume_agent.py` |
| Demo deployment with a fictional candidate and a fictional practice employer site (including an adversarial employer) | `deploy_demo.ps1`, `jarvis/v3/practice.py`, `corpus/demo_bundle/` |

## Capability-to-Code Map

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Long-term memory with cross-session persistence | `jarvis/v3/memory.py` (L48-L64, L101-L141, L161-L178, L193-L216, L227-L251); `main.py` (L381-L407); `jarvis/graph.py` (L105-L110, L309-L314, L1010-L1015); `jarvis/board.py` (L226-L375); `jarvis/store.py` (L38-L63); `jarvis/v3/jobqueue.py` (L76-L99, L180-L236) | `extract()`, `classify()`, `add()`, `apply_message()`, `search_rules()`, `FirestoreBoard`, `FirestoreStore`, `enqueue()` / `_work()` | "Remember ..." / "forget ..." in chat is stored in Firestore (`<account>/memory/items`), shown and deletable in the Memory tab, read by every new conversation and applied by the job-search agent as a deterministic filter. Jobs, applications, decisions, learned answers, threads and the work queue (with leases, so a new instance resumes work) are in Firestore too. Verified after redeploys (evaluation report, Section 2). |
| Advanced Feature 2 | Multi-step planning with self-correction | `jarvis/planner.py` (L185-L243, L290-L308, L311-L328, L331-L415); `jarvis/graph.py` (L97-L133); `jarvis/v3/resume_agent.py` (`build`, self-check and critic loop) | `make_plan()`, `off_target()`, `needs_check()`, `search_with_refine()`, `supervisor()` | The supervisor plans the agent sequence; the job-search agent checks its own results (wrong city / season / year removed in code, list refilled from matching jobs), changes one thing and searches again (max 3); the resume agent self-checks requirement coverage, ATS score and the five-part story score, and re-renders. |
| Advanced Feature 3 | Human-in-the-loop approval | `jarvis/v3/apply/supervisor.py` (L104-L130, L144-L165); `jarvis/v3/apply/runner.py` (L94-L168); `jarvis/v3/apply/routes.py` (L346-L361 approve, L391-L405 run); `static/ext/background.js` (L110-L145) | `decide()`, `gate()`, `apply_one()`, `apply_approve()`, `apply_run()`, `handOff()`, `watchWaiting()` | Supervisor returns apply / skip / hold with a reason on each card; held jobs wait for Apply anyway; with auto-submit off every job needs Approve; a resume below 5/5 on the story check is held for the owner's answers; unapproved submit -> HTTP 409; the extension hands CAPTCHA / unanswerable forms to the owner with a banner and a "Waiting for you" list. |
| Advanced Feature 4 | Browser automation | `jarvis/v3/apply/bot.py` (L81-L248); `static/fillcore.js`; `static/ext/background.js` (L159-L248, L251-L281); `jarvis/v3/apply/answers.py` (L489-L573); `jarvis/v3/gmail_bridge.py` (L173-L208) | `run()` (Playwright), `JarvisFillCore.scan/fill`, `applyOne()`, `runAll()`, `resolve()`, `latest_code()` | Cloud: headless Chromium fills Greenhouse / Lever / Ashby (and submits on the demo's practice employer site). Owner's Chrome (MV3 extension): 3 jobs in parallel, follows ATS iframes, types emailed security codes read from Gmail, screenshots + timing per job. |
| Advanced Feature 5 | Agentic RAG with iterative retrieval | `jarvis/graph.py` (L511-L535 judge, L538-L644 `knowledge`, L658-L688 candidate records, L194-L202 citations); `jarvis/rag/store.py` (L158-L190); `jarvis/mcp/career_server.py` (L47-L64) | `_judge_retrieval()`, `knowledge()`, `candidate_records()`, `retrieve_all_terms()`, `knowledge_search()`, `_cite()`, `match_map()`, `rank()` | Query rewrite -> multi-query retrieval -> a judge model decides whether the passages answer the question, what is missing, and which words every match must contain -> up to 2 re-fetch rounds (new queries or an all-conditions filter over whole postings; evidence is only added) -> live web if needed; retrieved text is cleaned by the guard; every claim cites `[S#]`. The resume agent applies the same retrieve -> check -> fetch-again pattern to the candidate's own verified records (`jarvis/v3/resume_agent.py` L142-L206 retrieval and requirement map, L389-L563 `build()`: direct-evidence requirements missing from the page are boosted and recomposed; the critic pulls in off-page records and keeps a revision only if it scores higher); posting and playbook text never becomes resume content. |
| Guardrail 1 | Prompt-injection removal at the storage / retrieval / analysis / chat boundary | `jarvis/v3/guard.py` (L20-L47 patterns, L60-L70, L92-L116, L147-L156); `jarvis/board.py` (L60-L66); `jarvis/graph.py` (`knowledge`, `job_analysis`); `main.py` (L381-L407, L459-L466) | `scan()`, `clean()`, `log()`, `_guarded()` | Every saved posting, retrieved chunk, pasted posting and email is cleaned before any agent reads it; injections typed into the chat are logged; every decision goes to the guard log (`GET /api/guard/events`). |
| Guardrail 2 | Forbidden fields + injected form questions | `jarvis/v3/guard.py` (L49-L50, L119-L120); `jarvis/v3/apply/answers.py` (L489-L573) | `FORBIDDEN_FIELD`, `forbidden_field()`, `resolve()` | SSN, bank / card, passport, licence, tax id, mother's maiden name are never filled; questions with instruction-like text go to the owner, never to a rule or model; experience claims are sent only at high confidence. |
| Guardrail 3 | Browser site allowlist | `jarvis/v3/guard.py` (L123-L138); `jarvis/v3/apply/routes.py` (`fill_queue`); `static/ext/background.js` (L175-L178) | `site_allowed()`, `allowed_hosts()`, `siteOk` | The bot and the extension act only on applicant-tracking systems, the employer's own domain, or the demo's practice site; this is checked on the server and again in the browser before filling and before Submit. |
| Guardrail 4 | Email cannot change application status when injected | `jarvis/v3/mail.py` (L199-L218, L229-L276) | `classify()`, `sync()` | Instruction-like email -> status change held, event logged. Gmail is opened read-only. |
| Guardrail 5 | Rate limits, approval gate, owner-only access, fit-rule floor, zero-fabrication | `jarvis/v3/apply/runner.py` (L33-L44); `jarvis/v3/apply/routes.py` (L391-L405); `main.py` (L198-L209); `jarvis/v3/fit.py` (L39-L64); `jarvis/resume/verify.py` (L433-L468) | `limits_ok()`, `apply_run()`, `limit()`, `assess()`, `verify_document()` | 30 submissions/day, 1 per company per 7 days; unapproved submit -> 409; every owner route needs the owner session (401 otherwise); the supervisor can only be stricter than the fit rules; every resume claim must trace to the owner's records. |
| Guardrail 6 | Memory-poisoning guard | `jarvis/v3/memory.py` (L80-L119, L122-L141) | `classify()`, `usable()`, `add()` | Memory stores preferences only: claims about qualifications, rules that tell Kairo to misreport or skip a check, and instruction-like text are refused and logged; old items are filtered again before any agent reads them. Memory routes are owner-only. |
| Adversarial Evals | 14 real prompt-injection attacks (before / after) | `evals/adversarial_logs.json`; `evals/adversarial_logs_round3_2026-11-27.json`; `docs/eval/capstone_live_round1_2026-11-20.md`; `jarvis/v3/practice.py` (adversarial employer "Ironclad Robotics"); `GET /api/guard/events` | - | Surfaces: user input, pasted posting, employer posting, employer form, retrieved document (real employer injection), email, long-term memory; traces (with thread ids), results and mitigations in the evaluation report, Section 5. |
| Evaluation Harness | Custom task-success harness + live runs | `evals/harness.py` (L86-L93, L176-L197); `evals/live_runs_2026-11-20.json`; `tests/` (334 offline tests); `jarvis/llm/router.py` (L197-L204) | `main()`, `suite_guard()`, `meter()` | Metrics: live task success (round 2: 12/14; round 3: 34/35), latency p50 / p95, tokens and USD per chat session, guard detection / false-positive rates. |
| Deployment / Persistence | Cloud Run + Firestore + Secret Manager | `Dockerfile`; `deploy_v3.ps1`; `deploy_demo.ps1`; `jarvis/board.py` (L226-L375); `jarvis/store.py` (L38-L63); `jarvis/v3/memory.py` (L67-L77) | `FirestoreBoard`, `FirestoreStore`, `load()` / `_save()` | 4 GiB / 2 vCPU, min 0 instances; state survives restarts and redeploys; keys only in Secret Manager; the owner profile mounted from Secret Manager, never in the image; the demo service has its own collections, secrets and login. |

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONUTF8 = "1"
$env:JARVIS_V3 = "1"; $env:JARVIS_BOARD_BACKEND = "memory"; $env:JARVIS_DEV_NO_AUTH = "1"
.\.venv\Scripts\python.exe -m uvicorn main:app --port 8080
```
Tests: `python -m unittest tests.test_kairo_capstone5_offline tests.test_kairo_guard_offline tests.test_kairo_rag_loop_offline tests.test_kairo_autoapply_offline tests.test_v3_apply_offline tests.test_kairo_offline`
Evaluation harness: `python -m evals.harness`

## Deploy

```powershell
gcloud config set account <project owner account>
./deploy_v3.ps1 -ProjectId <gcp-project-id>
```
`deploy_v3.ps1` creates the secrets from `.env` (never committed), grants the runtime service account Secret Manager and
Firestore access, and deploys to Cloud Run (us-west1). Chrome extension: open `/fill/install` on the deployed app ->
download Kairo Fill -> `chrome://extensions` -> Developer mode -> Load unpacked `kairo-fill`.

### Demo deployment (used for the video)
The demo video (https://youtu.be/2KzC2mnMhDs) runs on this deployment, so the candidate data shown in it is fictional.
`./deploy_demo.ps1` deploys a second Cloud Run service, `kairo-demo`, with every real agent but a fictional candidate
("Yash Demo", `corpus/demo_bundle/`), its own Firestore collections, its own password and its own Gmail inbox
(`DEMO_PASSWORD`, `DEMO_GMAIL_ADDRESS`, `DEMO_GMAIL_APP_PASSWORD` in `.env`). With `KAIRO_DEMO=1`:
- `/practice` is a fictional employer job board (Northwind Labs, Bluefin Analytics, Harborlight Health, and the adversarial
  Ironclad Robotics, whose posting, form and recruiter email carry prompt injections). Kairo submits only there.
- On real employer forms the bot and the extension fill every field and stop before Submit; only the owner can press
  Submit.
- `/practice/recruiter` sends the employer emails (assessment, interview, rejection, offer, injection test) that the email
  agent then reads to move the application cards.

## Why this topology
The agent's slow, durable work (daily search, analysis, resume builds, decisions, queues) runs on Cloud Run with
Firestore so it survives restarts and the owner's laptop being off. Submission runs in the owner's own Chrome because
employer forms carry reCAPTCHA Enterprise, which rejects data-center traffic: a cloud browser filled forms correctly but
could not submit them (Evaluation report, Section 6). This is a justified alternative topology (Section 4).

## Frameworks and attribution
LangGraph (supervisor graph), MCP (Tavily remote MCP + Kairo's career-tools MCP server), Playwright, Chrome MV3,
FastAPI, Chroma, Google Cloud Run / Firestore / Secret Manager. LLMs: OpenAI gpt-6-luna, Groq gpt-oss-120b,
Gemini Flash, NVIDIA Nemotron. Code was written with AI assistance (Claude); see `PROCESS_LOG.md`.
