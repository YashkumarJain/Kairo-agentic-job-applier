# Jarvis v2 — architecture

Jarvis v2 is a multi-agent job-search assistant for a graduate student looking for internships. A LangGraph **supervisor** plans each request and sends it to the specialist agents it needs:

- **job search** over live employer job boards
- **knowledge** (RAG) over 857 real postings plus the Jarvis playbook
- **job analysis** (ATS keywords and work-authorization screening)
- **resume** scoring and fix plans

A streaming **writer** composes the answer with citations.

LLM calls are routed across **four providers**: OpenAI, Groq, NVIDIA NIM and Google Gemini, by task (cost-based routing, section 3). Tools are exposed through **MCP** and shared by several agents: the Tavily Remote MCP and Jarvis' own career-tools MCP server. The app runs on **Cloud Run**, with conversation state in **Firestore**.

## 1. Orchestration graph (Supervisor pattern)

```mermaid
flowchart TD
    U([User message]) --> API[FastAPI POST /api/chat<br/>SSE stream]
    API --> S{{supervisor<br/>plan = ordered agent list<br/>next_agent}}
    S -- next_agent=job_search --> JS[job_search agent]
    S -- next_agent=knowledge --> KN[knowledge agent RAG]
    S -- next_agent=job_analysis --> JA[job_analysis agent]
    S -- next_agent=resume --> RS[resume agent]
    JS --> S
    KN --> S
    JA --> S
    RS --> S
    S -- plan empty --> W[writer<br/>streams tokens + citations]
    W --> E([END])

    subgraph MCP["MCP servers (shared tools)"]
      CT[(jarvis-career-tools<br/>Streamable HTTP /tools/mcp<br/>search_jobs · knowledge_search<br/>analyze_job · score_resume)]
      TV[(Tavily Remote MCP<br/>tavily_search · tavily_extract)]
    end
    JS -.-> CT & TV
    KN -.-> CT & TV
    JA -.-> CT & TV
    RS -.-> CT
    CT -.-> CH[(Chroma index<br/>7,765 chunks)]
    CT -.-> ATS[(Greenhouse · Lever · Ashby ·<br/>SmartRecruiters · Workday APIs)]
    API <-.-> FS[(Firestore<br/>threads/turns ·<br/>jarvis_boards: jobs, applications, files)]
```

**How routing works:**

- The supervisor's first visit asks OpenAI (`gpt-6-luna`, router task `supervise`) for a JSON plan (`jarvis/planner.py`):
  `{"in_scope", "agents": [...], "reason", "needs_live", "search": {roles, companies, employment_type, location,
  posted_within_days, limit, batch, ...}}`. The prompt has worked examples: no role named means `roles: []`, counts
  ("the 4 latest") become `limit`, recency phrases become `posted_within_days`, company typos are fixed.
  - `normalize_search` removes words that are not roles ("internship", "latest", "summer 2027") and clamps the numbers.
  - Out-of-scope requests (weather, poems, trivia) get a fixed polite reply from the writer: no agents and no answer-model call.
  - A daily run is only started when the model sets `batch` or the message says "daily run" / "build resumes for";
    a count such as "find 10 internships" is a normal search.
  - If the plan is unparseable, or the provider fails, a deterministic **rule planner** takes over. The trace records `planner: "rules"`.
- **The job-search agent checks its own result** (`search_with_refine`, up to 3 searches). After each search, if the
  result looks wrong (nothing found, fewer than asked while a wider window is possible, or other companies), the model
  sees the result and returns one change: widen the date window, a broader role word, a respelled company. Code
  enforces what the user said explicitly: an explicit date range, internship/full-time, a named place and the named
  companies never change, and "any role" is only allowed when a company was named. Each search is a `search_attempt`
  trace event, and the answer says what was changed and why.
- Eval: `scripts/eval_commands.py` runs 58 real phrasings (typos, counts, recency, knowledge questions, pasted postings,
  off-topic), 16 of them held out from the prompt's examples, against the real planner, and optionally the live search
  loop (`--live`). Results are written to `data/eval_commands.json` and `data/eval_live.jsonl`.
- Every later visit pops the next agent from `plan`. The conditional edge `route_next(state) -> state["next_agent"]` decides the transition from the state fields alone; no transition is hard-coded.
- Each worker returns to the supervisor. When `plan` is empty, the supervisor routes to `writer`.

**Failure handling:**

- Every worker is wrapped by `worker()` in `jarvis/graph.py`. An exception becomes an entry in `state.errors`, plus a trace event and a `results[agent].status = "failed"`.
- The graph continues, and the writer tells the user in one sentence what failed.
- This was observed live: a broken MCP call and a missing posting both produced an answer, not a crash.
- LLM provider failures are handled one level lower, by the router's fallback chain.
- If every provider fails, the writer returns the structured agent results instead of an empty answer.

### State schema (`JarvisState`, `jarvis/graph.py`)

| Field | Type | Written by | Purpose |
|---|---|---|---|
| `query` | str | API | current user message |
| `history` | list[{role, content}] | API (from Firestore) | last 6 turns, for follow-ups such as "the second company" |
| `inputs` | dict | supervisor | parsed job URL / job text / resume text |
| `plan` | list[str] | supervisor | remaining agents, in order |
| `plan_reason`, `planner` | str | supervisor | why this plan, and whether the LLM or the rules made it |
| `search`, `needs_live` | dict, bool | supervisor | job-search filters; whether live web is needed |
| `next_agent` | str | supervisor | **routing field** read by the conditional edge |
| `visited` | list (append reducer) | workers | agents that ran |
| `results` | dict (merge reducer) | workers, writer | structured result per agent |
| `citations` | list (append reducer) | workers | `[S#]` sources: chunk id, company, title, URL, text |
| `errors` | list (append reducer) | workers | isolated failures |
| `trace` | list (append reducer) | all nodes | agent_route, llm_route, mcp_tool_call, rag_retrieval, agent_start/done, error |
| `usage` | list (append reducer) | all LLM steps | provider, model, tokens, time to first token, cost |

**Live streaming:** the caller passes an event sink in `config["configurable"]["sink"]`. Nodes push token and trace events into it as they happen, and `run_stream()` turns them into the SSE stream. We used this instead of LangGraph's `get_stream_writer` because it also works on Python 3.10, where contextvars do not reach async nodes.

## 2. Agents and tool access

| Agent | Distinct tools (all via MCP) | Own system prompt / LLM step | Output |
|---|---|---|---|
| **supervisor** | none | `PLANNER_PROMPT`: chooses the fewest agents, handles multi-intent and follow-up requests (task `supervise` on OpenAI; if a fallback planner says "out of scope", OpenAI re-checks it, task `plan_check`) | plan, filters |
| **job_search** | `career-tools.search_jobs` (live ATS APIs + SimplifyJobs lists), `tavily.tavily_search` (company news when a company is named and live data is needed) | filters come from the supervisor plan | verified jobs (company, title, location, posted date, apply URL) |
| **knowledge** (RAG) | `career-tools.knowledge_search` (Chroma), `tavily.tavily_search` (live web for "latest / this week" questions) | `REWRITE_PROMPT`: turns the question plus conversation into 1–2 retrieval queries and a `kind` filter (task `plan`) | ranked chunks with `[S#]` citations |
| **job_analysis** | `career-tools.analyze_job` (Jobscan-calibrated keyword engine + eligibility rules), `tavily.tavily_extract` (read a posting URL; when it returns no requirements, as on Meta's JavaScript careers site, the headless-browser reader reads the page), the job_search results; a follow-up reuses the posting from an earlier turn | `ANALYSIS_PROMPT`: short requirements and blocker brief (task `live`) | keywords, eligibility status with quotes |
| **resume** | `career-tools.score_resume` (ATS score, quality score, fit model), `career-tools.knowledge_search` (playbook rules), `career-tools.analyze_job` (keyword targets, through job_analysis) | `RESUME_PROMPT`: prioritized fix plan, never invents facts (task `reason`); `LLM_RUBRIC_PROMPT`: independent reviewer (task `review`), run concurrently | scores, gates, LLM review, fix plan |
| **writer** | none (reads state) | `WRITER_PROMPT`: answer only from the sources, inline `[S#]` (task `grounded` when only the knowledge agent ran, otherwise `reason`) | streamed answer |

## 3. LLM routing table (`jarvis/llm/router.py`)

Routing is **cost-based, by task** (the assignment's first routing dimension: "cheaper model for classification and
short lookups; more capable model for multi-step synthesis"). Each step of a turn is a task, and the task decides the
provider:

- **Cheap and fast (Groq `gpt-oss-120b`, ~0.3 s first token, $0.075–0.15/M input):** short structured steps - the RAG
  query rewrite on every knowledge turn and the job-search self-check when a search comes back thin.
- **Capable (OpenAI `gpt-6-luna`):** the supervisor plan (which agents run; multi-intent and follow-up requests) and every
  answer the user reads or acts on (grounded RAG answers, multi-agent synthesis, the job-analysis brief, the resume fix
  plan). The planner moved from Groq to OpenAI on 2026-10-27 after a measured gap: 58/58 vs 54/58 on the command set and
  14/14 vs 10/14 on the hard multi-intent / follow-up set.
- **Independence (Gemini, NVIDIA, Groq Qwen):** a second resume writer and two advisory resume scorers from model families
  that did not write the resume.

Every decision is a trace record (agent, task, provider, model, reason, fallbacks) that the UI shows in the Routing tab
and as badges on each answer. A turn that needs no short step (e.g. a company search with enough results, or an
out-of-scope refusal) uses only OpenAI; that is the routing rule working, not a fixed model - knowledge turns use Groq +
OpenAI, resume turns OpenAI + NVIDIA + Groq, Build Resume OpenAI + Gemini + NVIDIA + Groq.

| Task | Used by | Primary | Fallbacks (in order, shown as FALLBACK) | Dimension / reason |
|---|---|---|---|---|
| `supervise` | supervisor plan | OpenAI `gpt-6-luna` | Groq `openai/gpt-oss-120b`, NVIDIA `nemotron-3.5-lightning-30b-a3b` | **capability**: the plan decides which agents run; 58/58 vs Groq 54/58 on the command set, 14/14 (with the follow-up rule) vs 10/14 on the hard multi-intent / follow-up set |
| `plan` | job-search self-check, knowledge query rewrite | Groq `openai/gpt-oss-120b` | OpenAI `gpt-6-luna`, NVIDIA `nemotron-3.5-lightning-30b-a3b` | **cost + latency**: short structured JSON, sub-second, $0.15/M input |
| `plan_check` | supervisor, only when a fallback planner said "out of scope" | OpenAI `gpt-6-luna` | Groq `gpt-oss-120b` | **capability escalation**: a refusal is the costliest planning error, so the stronger model re-checks it before Jarvis refuses |
| `grounded` | writer (RAG answers), JD analyzer summary on the boards | OpenAI `gpt-6-luna` | Groq `gpt-oss-120b`, NVIDIA `nemotron-3-ultra-550b-a55b`, Gemini | **capability**: the answer the user reads must stay faithful to the cited chunks (RAGAS faithfulness 1.00 on this route). Prompts over 200k characters put Gemini (1M context) first among the fallbacks |
| `reason` | writer on multi-agent turns, resume fix plan | OpenAI `gpt-6-luna` | Groq / NVIDIA Ultra / Gemini (short single-agent prompts list Groq first) | **capability**: synthesis across agents |
| `live` | job-analysis brief in chat | OpenAI `gpt-6-luna` | NVIDIA Lightning, Groq `gpt-oss-20b` | **capability**: a brief the user acts on |
| `review` | independent resume rubric | Gemini `gemini-3.6-flash` | Groq `qwen/qwen3.8-27b`, NVIDIA `deepseek-v4.1-flash` | **independence**: a different model family from the writer |
| resume writers | Build Resume (`jarvis/resume/tailor.py`) | OpenAI and Gemini each draft every bullet (Gemini: 3.6 Flash → 3.5 Flash-Lite → 3.8 Flash) | each draft is fact-checked by the other family | **independence**: crossed fact-checks, per-bullet winner by job-keyword count |
| resume scorers | Build Resume and resume chat turns (`jarvis/resume/reviewers.py`) | NVIDIA `nemotron-3-ultra-550b-a55b` and Groq `qwen/qwen3.8-27b`, side by side | none: "unavailable" if down | **independence**: advisory, never averaged, flagged at 20+ points apart; each appears as its own routing record. Their suggestions are shown as "not applied": they are not fed back into the resume, so the scorers stay independent judges |

**Fallback policy (`LLM_FALLBACK`):** `explicit` (default) runs the next provider and marks the route `is_fallback`
with the failed provider's error; `off` returns the error instead. A provider is skipped, and the skip recorded as
`fallback_from`, when its key is missing, it errors (429/503), or it gives no first token within the task budget
(`FIRST_TOKEN_TIMEOUT`). The graph never crashes on a provider error.

How the routing decisions were made, from measurements (details in `docs/evaluation.md`):

- **Rate-limit fallback.** Groq's free tier rate-limits bursts. Before SDK retries were removed, the writer's first token took up to 17 s.
- **Grounded fallback.** The RAGAS run showed that the 30B Lightning model was less faithful (0.73) than Groq 120B (1.0) when it covered for Groq. The grounded fallback is now Ultra.
- **Gemini version.** On 2026-10-21, Gemini 3.8 Flash took 12–49 s to its first token or returned 503 "high demand". The review task therefore uses Gemini 3.6 Flash (about 4–7 s).

Every turn's trace shows the agent, provider, model, task and the reason. The UI "Routing" tab renders these.

## 4. RAG pipeline (`jarvis/rag/store.py`)

**Corpus (874 documents → 7,765 chunks):**

- 857 real U.S. tech job postings from 187 employers on 9 ATSs (makenomistakes/tech-job-postings-9-ats, CC BY 4.0, 2026-09-22 snapshot). Postings are filtered to software, ML, data, infrastructure, intern and FDE titles, and deduplicated.
- 17 sections of the Jarvis playbook (`corpus/playbook/*.md`), written from the project's own calibration results: ATS matching, quality gates, work-authorization screening, job sources, models.

**Pipeline stages:**

| Stage | Choice |
|---|---|
| Ingestion | Postings are split on paragraph boundaries into chunks of about 900 characters with 150 characters of overlap. Each chunk is prefixed with `Company \| Title \| Location`, so it describes itself. The playbook is split on `##` headings. |
| Embedding | `BAAI/bge-small-en-v1.5` (384-d), run locally with fastembed/ONNX. There is no embedding API cost, and the model is baked into the image. Queries use the bge retrieval instruction prefix. |
| Storage | Chroma `PersistentClient`, collection `career_kb`, cosine HNSW. The index is built offline (`scripts/build_index_resumable.py`) and baked read-only into the container. Metadata: `source` (citation id), `kind`, `company`, `title`, `location`, `ats`, `url`, `posted`, `license`, `chunk`. |
| Retrieval | The knowledge agent rewrites the question into 1–2 queries. Then: <br/>• top-5 unfiltered for each query <br/>• plus top-3 with the rewriter's `kind` filter <br/>• plus top-4 restricted to any **employer named in the question** (a metadata filter; named-employer hits get a +0.05 score boost) <br/>Results are deduplicated and the top 8 are kept. |
| Augmentation | Whole chunks (up to 2,600 characters; the longest in the index is 2,533) become `[S1] (job_posting) Company Title\n<text>` blocks in the writer prompt, plus up to 4 live-web results when the question asks for current information. The writer prompt (`WRITER_PROMPT`) allows only sourced facts and sourced advice, each with an inline `[S#]`. Until 2026-10-27 chunks were cut at 900 characters, which hid the end of long chunks from the writer (RAGAS question k5). |
| Generation | The `grounded` route (OpenAI `gpt-6-luna`). The UI turns `[S#]` (and the `【S#】` form some models use) into links to the Sources panel, which shows chunk id, company, title and the apply URL. |

**Augmentation prompt template** (writer, `jarvis/graph.py`): system = `WRITER_PROMPT` (starts "You are Jarvis, a
job-search assistant for a student. Answer the user's request using ONLY the agent results and sources below. Cite
sources inline as [S1], [S2] matching the source list; never invent a citation. ... Every factual sentence must be
supported by a cited source"), user message:

```text
Conversation so far:
<last 6 turns, 500 chars each, or (none)>

User request:
<the question>

Agent results:
<JSON of each agent's structured result>

Sources:
[S1] (job_posting) <Company> <Title>
<whole chunk text, up to 2,600 chars>

[S2] (playbook) ...
[S9] (live_web) <title>
<web result text>          (up to 14 sources)

Errors: <JSON list of failed agents, or []>
```

## 5. MCP tool sharing (rubric: MCP path)

Two MCP servers are used over **Streamable HTTP**:

1. **Tavily Remote MCP**: `https://mcp.tavily.com/mcp/?tavilyApiKey=…`, with the key as a query parameter (same pattern as Assignment 1).
2. **jarvis-career-tools**: our own MCP server (`jarvis/mcp/career_server.py`, MCP Python SDK 2.3 `MCPServer`), mounted inside the FastAPI app at `/tools/mcp`.
   - Agents reach it over HTTP at `http://127.0.0.1:$PORT/tools/mcp`, which is real MCP traffic on the same path an external MCP client would use.
   - Tests use the in-memory transport.

| Tool | Agents that call it | Context |
|---|---|---|
| `knowledge_search` | knowledge | answer questions from postings and the playbook |
| | resume | pull playbook rules to justify fixes |
| `analyze_job` | job_analysis | keywords and blockers of one posting |
| | resume | (through job_analysis results) keyword targets |
| `search_jobs` | job_search | find openings |
| | job_analysis | uses the top result when no posting was given |
| `score_resume` | resume | ATS, quality and fit for a pasted resume |
| `tavily_search` | job_search | company hiring news |
| | knowledge | live web for current-events questions |
| `tavily_extract` | job_analysis | read a posting from a URL |

**Why MCP instead of in-process functions:**

- The same tool definitions, schemas and limits serve every agent and any external MCP client, such as Claude Desktop pointed at `/tools/mcp`.
- Tool calls cross a real protocol boundary, so each one is traced with its server, tool, argument names, status and latency (`mcp_tool_call` events).
- Keys stay server-side and are never put in prompts or traces.

## 6. Durable state (Firestore)

- `STATE_BACKEND=firestore` on Cloud Run, implemented in `jarvis/store.py`. Each conversation is a document `jarvis_threads/{thread_id}` with a `turns` subcollection. Each turn stores the query, answer, plan, visited agents, errors, trace (up to 200 events), citations (without text) and timing.
- On every request the API loads the last 6 turns as `history`. A follow-up therefore works even if Cloud Run serves it from a different or new instance.
- The browser keeps only the `thread_id`, in localStorage. The "New chat" button starts a new thread.
- Locally `STATE_BACKEND=memory` is used. That backend is in-process only and is not claimed as durable.
- **Jobs and Applications boards** are in Firestore too: `jarvis_boards/{account}/{jobs|applications|files}`. The owner's account is `owner`; each demo visitor gets `demo-<visitor id>` (an HttpOnly cookie), so a visitor's board survives Cloud Run sending consecutive clicks to different instances (an in-memory demo board lost jobs that way, 2026-10-27).
- The Chroma index is not per-user state. It is read-only and baked into the image.

## 7. Request flow (one turn)

1. The browser sends `POST /api/chat {message, thread_id}`, then reads the SSE stream with `fetch()` and a `ReadableStream`.
2. The API loads history from Firestore and calls `run_stream(state)`.
3. SSE events arrive in this order:
   - `thread`
   - `trace` events as nodes run: `agent_route` → `llm_route` → `mcp_tool_call` → `rag_retrieval` → …
   - `token` events while the writer streams
   - `citations`
   - `usage` (time to first token, total, LLM time, MCP time, estimated cost)
   - `done`
4. The turn is saved to Firestore.

## 7b. Dashboard pipeline (`jarvis/workflow.py`, `/api/board/*`)

The Jobs tab runs the same agents one step at a time, each through the career-tools MCP server, and shows the trace:

| Step | Endpoint | Agent and tools | Stored (Firestore `jarvis_boards/{account}`) |
|---|---|---|---|
| Find jobs | `POST /api/board/search` | job_search: `daily_jobs` (7 feeds, eligibility on every description) + `tavily_search` + `screen_urls` | `jobs/{key}` (key = hash of company + title; progress kept when a job is found again) |
| Analyze | `POST /api/board/jobs/{key}/analyze` | job_analysis: `analyze_job` (keywords, eligibility with quotes, **profile match**: which hard skills the records prove) + one LLM call (task `grounded`) for summary / good / lacking / advice | `jobs/{key}.analysis` |
| Build + score | `POST /api/board/jobs/{key}/resume` | resume: `prepare_resume_docx` (role framing, zero-fabrication gate, fill-the-page renderer), then the checker scores the rendered file and writes the score report | `applications/{key}`, `files/{key}_resume`, `files/{key}_report` |
| Track | `PATCH /api/board/applications/{key}` | - | status history, applied date, notes |

The account always comes from the login session; files are stored in Firestore so downloads survive instance restarts.

## 8. Where the trained models fit (from the training phase)

The career-tools server wraps the models trained before this assignment. Reports are in `private/calibration/`, which is kept out of the image.

| Model | What it is | How well it does |
|---|---|---|
| Keyword engine | Jobscan-calibrated dictionary plus 1,869 skills mined from 112k public postings | SkillSpan test F1 0.54 vs 0.37 |
| Eligibility rules | Checked on 7,412 real postings; hand-labelled gold set | gold set 60/60 |
| ATS score | Fitted to 10 real Jobscan scans | leave-one-out error 4.6 points |
| Jarvis quality score | Truth, stuffing, bullets, hygiene | — |
| Fit model | Public fit data | advisory only, macro-F1 0.41 |

## 9. Candidate master data and the demo

Each account's candidate data is one **master dataset in JSON format**: contact, education, experience, projects,
skills, certifications and the work-authorization answers the eligibility screen uses.

- **Demo (no sign-in):** `corpus/demo_profile.json`, a fictional candidate (Alex Rivera) that ships in the image.
- **Owner:** the author's real master JSON, mounted from Secret Manager at run time. It is never in the image or the repository.

The demo runs the **complete agent exactly like the owner account**. Job search reads live employer boards, job analysis
screens real postings, and the resume builder and scorers run the same code. Only the master dataset differs, and
nothing is ever submitted to an employer. Visitors start with an empty board; the optional fictional seed
(`JARVIS_DEMO_SEED=1`) is off.

## 10. Jobs board states, reliability and limits (2026-10-27 hardening)

**Four columns.** Analysis *completion* is tracked separately from the eligibility *outcome*:

| Column | Meaning |
|---|---|
| Pending Analysis | passed the description screen, not analyzed yet; or "requirements not read yet" (Analyze reads the page) |
| Analyzed (green) | analysis complete and no blocker found |
| Needs Review (orange) | analysis complete but the screen could not decide (wording it does not recognise, or no eligibility result) - never shown as a pass |
| Rejected by Screening (red) | a genuine blocker (e.g. PhD-only), with the quoted sentence; a removed posting also lands here |

After Analyze the UI says where the card went and why, offers **View Analysis**, and highlights the card (a new
Analyze click clears the previous highlight). Repeated clicks on one card run one analysis: the button is disabled while
it runs, and the server is single-flight per card (a second request waits and returns the saved outcome).

**Search coverage vs speed.** Company boards are read in parallel within a 15 s budget; a board still loading is
reported as "not read in time" (never silently dropped), each board is reported exactly once, a board still loading
from an earlier search is not fetched again, and boards that never started are cancelled. Postings without a
description are read from the employer's page (schema.org JobPosting data first, then the rendered page) within a 12 s
foreground budget, in rounds sized to the request, stopping once enough postings are verified eligible. The rest are
read and screened after the answer while the stream stays open ("Background check" badge). At most 4 sites are open in
the browser at once (opening 58 at once used ~5 GB locally and cut the stream on a 2 GiB instance). Pages are cached for
1 hour; each account (owner, each demo visitor) reuses only descriptions saved on its own board.

**Location matching** matches whole place names, longest first (West Virginia is not Virginia; Washington, DC is not
Washington state), treats New Mexico as a US state while "Mexico City, Mexico" stays foreign, reads multi-city strings
one place at a time, and returns "unknown" for conflicting or ambiguous places (a bare "Cambridge").

**Readiness and security.**

- `/health` and `/ready` report RAG readiness from the live index (a startup failure is recorded and shown, never
  swallowed); `/ready` is 503 when RAG or the primary provider is unavailable.
- On Cloud Run the app refuses to start without a session secret; locally, owner mode needs the explicit
  `JARVIS_DEV_NO_AUTH=1` bypass, otherwise every visitor is a demo visitor (fail closed).
- Demo limits per visitor and per IP (defaults per hour: 60 chats, 20 searches, 60 analyses, 15 resumes; configurable
  with `DEMO_LIMITS`); a limit returns 429 with Retry-After and the banner shows what is left.
- Chromium starts in the background when an instance starts, so the first search after a cold start does not wait for it.

**Resume truth check.** The checker compares numbers, skills, employers, job titles (seniority words) and award or
invention claims against the candidate's master data; an unsupported employer, title or achievement caps the quality
score at 60. Tested on fabricated synthetic resumes and on 16 real Jarvis resumes (no false flags).
