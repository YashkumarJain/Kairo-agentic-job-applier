# Jarvis v2 — evaluation

Section 0 is the **current, deployed system**, measured on 2026-10-27. **Time zone:** dates are US Pacific (PDT,
UTC-7); the test machine's clock and the `at_utc` fields in the logs are UTC (run 1: 19:25-19:30 UTC = 12:25-12:30 PDT).
An earlier draft of this file labelled these runs "2026-10-28" by mistake; the raw records show 2026-10-27 throughout.
(The static-asset cache tag `v=20261028b` in `index.html` is only a version string, not a date.)
**Revision identity:** see 0.9 (Cloud Run revision, deployed-source checksum and the final re-run).
Sections 1-5 are **historical** measurements from 2026-10-20/21 (earlier routing: Groq / NVIDIA writers); they are
kept because the routing decisions were made from them. Raw data is in `docs/eval/`:

- `rag_testset.json`: the 16 questions and references
- `rag_runs*.json`: answers, contexts, routes and latency for each run (`v8_final` = current)
- `ragas_scores*.json`: per-question scores (`v8_final` = current)
- `ui_live/`: screenshots from the deployed-browser run; `demo_resumes/`: demo resumes built on the deployed app

Labels used below: **measured** (a timed run, stated where), **historical** (an earlier revision), **estimate**
(computed, not measured), **not re-run** (stated why).

## 0. Current system (2026-10-27)

Routing (cost-based, by task - `docs/architecture.md` section 3): OpenAI `gpt-6-luna` plans (supervisor) and writes every
answer; Groq `gpt-oss-120b` rewrites retrieval queries and self-checks thin searches; Gemini co-writes resumes; NVIDIA
and Groq Qwen score resumes independently.

### 0.1 RAG quality - RAGAS (measured, v8, local server running the deployed code)

Same 16 questions, judge (NVIDIA Nemotron 3 Nano Omni, not used on the answer path) and embeddings as every earlier run.

| Run | Supervisor / rewrite / writer | Faithfulness | Answer relevancy | Context precision | Context recall |
|---|---|---|---|---|---|
| v5 (historical, 2026-10-21) | Groq 20b / Groq 20b / Groq 120b | 0.906 | 0.818 | 0.896 | 0.969 |
| v7 (historical, 2026-10-27) | Groq 120b / Groq 120b / OpenAI | 1.000 | 0.869 | 0.851 | 1.000 |
| **v8 (current, 2026-10-27)** | **OpenAI / Groq 120b / OpenAI** | **0.983** | **0.828** | **0.881** | **1.000** |

Per question (v8): every question scores faithfulness 1.00 except **k6 (0.73)**, where the writer added an interpretation
("these figures describe a small calibration set, not a broad accuracy guarantee") that no chunk states. Answer
relevancy is 0.65-0.97 except **k8 (0.00)**: the answer is correct and on topic, but it ends with "The sources don't
provide more detail about ...", which RAGAS' non-committal check scores as 0 (the same artifact as three v6 answers).
Context precision is lowest on k3 (0.50), p2 (0.61) and k2 (0.66), where a less relevant chunk ranks above the answer.

Latency of the same 16 questions (measured, local server, warm, 1 process): median time to first token **2.72 s**,
total 3.65 s, retrieval 0.17 s, LLM time 3.35 s. Mean cost **$0.00048** per question (measured token counts x list price).

### 0.2 Planner quality (measured, 2026-10-27)

| Set | OpenAI `gpt-6-luna` | Groq `gpt-oss-120b` |
|---|---|---|
| 58-phrasing command eval (`scripts/eval_commands.py`) | 58/58 | 54/58 |
| 14 hard multi-intent / follow-up / KB-vs-search cases | 12/14, **14/14 with the follow-up rule** | 10/14 |

This gap is why the supervisor plan moved to OpenAI; Groq kept the short steps where it was as accurate and faster.

### 0.3 Latency on the deployed Cloud Run service (measured 2026-10-27, 1 vCPU, 2 GiB, warm instance)

Each search turn records its phases in the trace (`timing` and `read_job_pages` records):

| Turn | First token | Total | Where the time goes (measured phases) |
|---|---|---|---|
| Knowledge (RAG) question | 4.2-4.7 s | 4.8-5.3 s | retrieval 0.8-0.9 s (MCP), LLM 3.7-4.1 s (OpenAI plan + Groq rewrite + OpenAI writer) |
| Company search, cached boards ("latest internships at NVIDIA") | 9.9 s | 12.3 s | search 0.04 s (cache), page reading + screening 1.3-1.6 s, LLM 5.4 s |
| Company search, first time | 20.5 s | 23.2 s | board read 2.1 s, page reading 4.2 s (13 pages), Groq self-check + retry, LLM 7.3 s |
| Broad search, uncached ("data engineering internships in the United States") | 39.1 s | 41.8 s | 39 known boards 15.0 s (budget cap) + 15 boards found via the lists 3.8 s + filtering 6,237 postings 0.8 s; page reading 13.9 s (10 read, 8 left for the background); LLM 6.0 s |
| Background check after a broad answer | - | +29 s (Meta, 47 pages); up to the 120 s budget (113 pages) | reads and screens the postings not read in time; the answer is already shown |
| Job link analysis (Meta URL) | 5.6-17 s | 6.8-18 s | page read 2.7-7 s, then analysis + OpenAI brief |
| Analyze on the Jobs board | - | 1.9-8.6 s | 2-5 s with a saved description; 7-9 s when the page is read first |
| Build Resume (2 writers, crossed fact-checks, 2 scorers) | - | 57-81 s | up to 4 build-and-check rounds; the slowest step in the app |

**Before vs after the 2026-10-27 speed work** (measured on the same 1-CPU local setup, historical baseline):
broad uncached search first token 78.6 s -> 39.0 s; broad cached 33.2 s -> 21-28 s; Meta uncached ~31 s -> 19.5 s;
dead job link 27-29 s -> 17.5 s (and a removed posting is now detected in ~7 s instead of timing out at 12 s).
Main causes: board reads bounded by a 15 s budget, proportional page reading (stop once enough postings are verified),
cached place / role matching, and the background check after the answer.

**Cold start (measured 2026-10-27, ~25 min idle, min-instances 0):** first request 31.2 s (container start + 9.0 s RAG
warm-up before traffic); the first RAG question on the new instance then had an 8.2 s first token (warm: 4.2-4.7 s).
Details in 3.3. `--min-instances 1` would remove the 31 s at a standing cost; it is left at 0 to stay within the credit.

### 0.4 Tests (measured)

| Kind | What | Result |
|---|---|---|
| Offline unit + component | `python -m unittest discover -s tests` in the pinned environment (Python 3.13, all 19 pins in `requirements.txt` at their exact versions) | **187 discovered, 187 passed, 0 failed, 0 skipped, 0 blocked** with the author's private profile present; from the submission zip (no `private/`): **184 passed, 3 skipped** (the 3 tests that need the private profile), 0 failed (2026-10-27) |
| Offline integration (real FastAPI app, in-memory board, simulated analyzer) | Analyze outcomes, persistence after refresh, repeated and concurrent clicks, separate demo visitors, per-visitor description reuse, RAG failure on `/ready` | included above |
| Deployed, HTTP/SSE (`docs/live_checks/2026-10-27_deployed_run1.jsonl` and `_run2.jsonl`, owner and demo; scripts in `scripts/live_deployed/`) | RAG + citations, follow-up, live web, out-of-scope, Meta search, search + skills, Meta link analysis + follow-up, broken link, resume scoring with 2 scorers; board flow (search, Analyze, Build Resume, downloads, apply link, status rules); SSE token stream, trace types, citations, external MCP client, thread survives redeploy, no secrets in static files | **run 1: 42 of 42 passed; run 2 (final revision, 0.9): 42 of 42 passed** (2026-10-27 PDT) |
| Deployed, real browser (Playwright, demo) | search in the UI, 4 columns and counts, Analyze to Analyzed and to Rejected (with the quoted PhD sentence), unreadable page stays Pending with a message, View Analysis, highlight while another analysis runs, refresh persistence, Build Resume and the "advisory, not applied" reviews section | passed; screenshots in `docs/eval/ui_live/` |
| Not observed live | a **Needs Review** outcome: none of ~40 real postings analyzed produced one | covered only by the integration tests |

### 0.5 Resume builder on the demo (measured on the deployed app, 2026-10-27)

Search -> Analyze -> Build Resume -> download for four roles (nothing submitted). Files: `docs/eval/demo_resumes/`.

| Role (posting) | ATS match | Quality | Build time | Checks |
|---|---|---|---|---|
| Software Engineer (Jane Street) | 86.7 | 92.8 | 44-59 s | one page |
| Data Scientist Intern (Duolingo) | 64.6 | 92.6 | 80 s | one page; no unsupported number, employer, title or award |
| ML Research Intern (Scale AI) | 71.9 | 92.6 | 64 s | same |
| Forward Deployed Engineer Intern (Coinbase) | 82.9 | 91.2 | 63 s | same |

ATS below the 85 gate means the posting asks for skills the synthetic candidate's master data does not prove; the
builder reports them instead of writing them in. Review found and fixed: the summary joined a work bullet and a project
bullet into one sentence (it now names where each happened), generic words ("Integrations") listed as tools, and two
inconsistencies in the synthetic master data. Demo resumes have no hyperlinks because the synthetic master data has none.

**Checker challenge** (synthetic resumes, measured): good 70.7; weak 23.0; unrelated 34.3; keyword-stuffed capped at 45
(stuffing flagged); fabricated (fake employer and title, invented award, revenue claims at three companies) - every
fabrication flagged and the score capped (55.1). On 16 real Jarvis-built resumes the new employer / title / award check
raised no false flags.

### 0.6 Cost (measured token counts x list price; estimate where stated)

OpenAI `gpt-6-luna` is the only paid provider ($0.10 / $0.50 per 1M input / output tokens); Groq, Gemini and NVIDIA
run on free tiers, embeddings are local, Cloud Run is covered by the course credit.

| Turn | Cost |
|---|---|
| Knowledge (RAG) turn | $0.00047-0.00048 (measured) |
| Company search turn | $0.00095-0.00104 (measured) |
| Broad search turn | $0.00070-0.00076 (measured) |
| Build Resume | $0.003-0.01 (estimate; not measured from token counts) |

### 0.7 Provider comparison (current roles)

| Provider / model | Observed (2026-10-27) | Role |
|---|---|---|
| OpenAI gpt-6-luna | best planner (58/58, 14/14); faithful writer (RAGAS 0.98-1.00); 2-4 s per call | supervisor, every user-facing answer, job-analysis brief, resume fix plan |
| Groq gpt-oss-120b | sub-second structured JSON, $0.15/M; 54/58 and 10/14 as planner | RAG query rewrite, search self-check, planner fallback |
| Gemini 3.6 Flash | second resume writer; its drafts win fewer bullets than OpenAI's (0-1 of 9-13 in these runs) | resume co-writer (crossed fact-check) |
| NVIDIA Nemotron 3 Ultra 550B | independent resume scorer, explains with concrete fixes | resume scorer (advisory) |
| Groq Qwen 3.8 27B | independent resume scorer, fast | resume scorer (advisory) |

### 0.9 Revision identity, final re-run and clean-zip verification

| Item | Value |
|---|---|
| Cloud Run revision measured | `jarvis-v2-00015-m7m` (service `jarvis-v2`, us-west1, 1 vCPU, 2 GiB, min 0 / max 3 instances) - shown by `GET /health` (`revision`) |
| Deployed source checksum | `source_sha256: 8c2e91e43248dc67` on `/health` (SHA-256 over `main.py`, `jarvis/`, `static/`); the same value is computed from the submission zip's files |
| Final re-run | 2026-10-28T00:14:52Z - 00:24:03Z UTC (2026-10-27 17:14-17:24 PDT): **42 of 42 checks passed**, every `ok` a strict Boolean (`docs/live_checks/2026-10-27_deployed_run2.jsonl`). Run 1 (19:25-19:30 UTC, revision 00014, same agent code) is kept unchanged; in that file two `ok` values were keyword lists (truthy) because of a harness bug, fixed for run 2 |
| Spot latency on revision 00015 (warm) | RAG question: first token 3.2 s, total 4.0 s (retrieval 0.5 s, LLM 3.4 s); company search (Stripe): first token 11.6 s, total 12.3 s |
| Measurement machine | Linux VM, 2 vCPU, Python 3.13.16; client calls to the public URL over the internet |

**Clean-zip verification (2026-10-27, from `jarvis-v2_source.zip` extracted into an empty folder, fresh virtualenv):**

| Step (README commands) | Result |
|---|---|
| `pip install -r requirements-train.txt`; `python scripts/check_env.py` | 22/22 pins match (Python 3.13.16) |
| `python -m unittest discover -s tests -v` | **187 discovered: 184 passed, 3 skipped, 0 failed, 0 errors** in 27.4 s (34.1 s wall). The 3 skips need the author's private profile (`private/profile.json`, intentionally not submitted): the one-page docx test with real data and two checks that the hospital client's name never appears. Resume tests that use the synthetic demo candidate run and pass |
| same, in a virtualenv **without Playwright** | 187 discovered: 184 passed, 3 skipped (the page-reader bounds test no longer depends on Playwright being installed) |
| `python scripts/build_index_resumable.py --check` | corpus SHA-256 OK; 7,765 chunks (17 playbook + 7,748 posting chunks) = the deployed index |
| `python scripts/build_index_resumable.py 140` (repeated) | embedding model downloaded on first use; ~3.3 chunks/s on 2 vCPU; 2,304 of 7,765 chunks embedded and stored before the run was stopped - a full build takes about 40 min on this machine. **Not verified from the zip:** a complete rebuild, retrieval and a cited answer over the rebuilt index (the deployed index, built by the same script, is verified live) |
| Deploy from the zip to a separate test service | **Not run** (needs the author's Google Cloud credentials); `deploy_v2.ps1 -DemoOnly` and the README bash commands are provided for it |

**Timeouts and partial coverage (by design, reported in every answer):** employer boards not read within 15 s are
listed as "not read in time" and stay unread for that search; postings whose page was not read in the 12 s foreground
budget are shown as "not checked yet" and read after the answer (background check, up to 120 s). Latency figures in
0.3 are measured response times from the client, not these budgets.

### 0.10 Rubric evidence matrix

| Rubric item (weight) | Implementation | Documentation | Executable evidence |
|---|---|---|---|
| Orchestration (25%) - supervisor, >= 3 specialized agents, state, failure recovery | `jarvis/graph.py` (LangGraph supervisor, job_search, knowledge, job_analysis, resume, writer; `worker()` isolates failures), `jarvis/planner.py` | architecture 1-2, 7 | run 2: multi-agent search + skills, follow-ups, broken link handled (no crash); `tests/test_graph_offline.py`, `test_planner_offline.py`, `test_unreadable_link_offline.py` |
| RAG (20%) - corpus, chunking, retrieval, cited generation, live retrieval | `jarvis/rag/store.py`, knowledge agent, Tavily live web | architecture 4 (template included), `data/public/jobs/README.md` | RAGAS v8 (0.1); run 2: RAG with chunk citations, live web (Tavily news); `build_index_resumable.py --check` from the zip |
| LLM routing (15%) - >= 2 providers, visible rationale | `jarvis/llm/router.py` (4 providers, task-based) | architecture 3 | every turn's `llm_route` trace (provider, model, why, fallback); run 2: OpenAI + Groq on knowledge turns, OpenAI + NVIDIA + Groq on resume turns, OpenAI + Gemini + NVIDIA + Groq in Build Resume |
| Frontend (15%) - SSE streaming, trace, citations | `static/app.js`, `static/board.js` | README "Using the app" | run 2: SSE token streaming, trace event types, citations; browser screenshots `docs/eval/ui_live/` |
| Deployment / scalability (15%) - Cloud Run, durable state | `Dockerfile`, `deploy_v2.ps1` (`-DemoOnly`), Firestore stores | README deploy, architecture 6, 10 | `/health` + `/ready` on revision 00015; run 2: thread survives redeploy; cold / warm start (3.3) |
| Shared MCP tools (10%) | `jarvis/mcp/career_server.py` at `/tools/mcp`, Tavily Remote MCP; used by job_search, knowledge, job_analysis, resume | architecture 5 | run 2: external MCP client lists and calls the tools; `mcp_tool_call` traces from different agents |

**Remaining limitations:** a full index rebuild and a test deployment were not run from the zip (above); a Needs
Review outcome was not observed on live postings (integration tests only); Build Resume takes 57-90 s; a broad
uncached search takes about 40 s to its first token; the first request after an idle period waits about 31 s.

### 0.8 Historical: v7 results (2026-10-27, Groq planner)

Routing: Groq `gpt-oss-120b` plans and rewrites retrieval queries; OpenAI `gpt-6-luna` writes the answer (a refusal from
the planner is re-checked by OpenAI). Same 16 questions, same judge and same embeddings as section 1. Raw data:
`docs/eval/rag_runs_v7_final.json`, `docs/eval/ragas_scores_v7_final.json` (v6 = the intermediate all-OpenAI run).

| Run | Writer / planner | Faithfulness | Answer relevancy | Context precision | Context recall |
|---|---|---|---|---|---|
| v5 (2026-10-21, section 1) | Groq 120b writer / Groq 20b planner | 0.906 | 0.818 | 0.896 | 0.969 |
| v6 (2026-10-27) | OpenAI for every step | 0.922 | 0.704 | 0.938 | 0.969 |
| **v7 (2026-10-27, deployed)** | **OpenAI writer / Groq 120b planner** | **1.000** | **0.869** | **0.851** | **1.000** |

What changed between v6 and v7, one cause each:
- **Whole chunks reach the writer.** Citations cut chunks at 900 characters; 3,057 of 7,748 chunks are longer (max 2,533), so
  the end of a chunk was invisible. k5 ("why not LinkedIn?") had the answer in its retrieved chunk's last line: recall 0.5 -> 1.0.
- **Sourced advice only.** The writer prompt now forbids tips no source states (k7 faithfulness 0.6 -> 1.0).
- **Planner scope.** Questions about a hiring company (founders, funding) are in scope; a refusal is escalated to OpenAI.
- **Evaluation fix.** The live-web results the writer saw are now part of the RAGAS contexts; before, a sentence sourced from
  a web result counted as unfaithful (p6).
- v6's answer-relevancy 0.70 included three 0.0 scores on correct, on-topic answers (e.g. k1 "Generally, no..."), which
  RAGAS' non-committal check scores as 0; v7 has none.

Per question (v7):

| id | Question | Faithfulness | Answer relevancy | Context precision | Context recall |
|---|---|---|---|---|---|
| p1 | How does Numeral describe the split of a Forward Deployed Engineer's t | 1.00 | 0.67 | 1.00 | 1.00 |
| p2 | How much did Exa raise in its Series C, who led it, and what is its va | 1.00 | 0.94 | 0.54 | 1.00 |
| p3 | What will a Forward Deployed Engineer at Exa do in the role? | 1.00 | 0.97 | 1.00 | 1.00 |
| p4 | How many hours a week does Eight Sleep say its team often works? | 1.00 | 0.96 | 0.60 | 1.00 |
| p5 | What did Cartesia's founding team invent at the Stanford AI Lab? | 1.00 | 0.79 | 1.00 | 1.00 |
| p6 | How many paying customers does Numeral serve and how much money has it | 1.00 | 1.00 | 1.00 | 1.00 |
| p7 | What does a Software Engineer, Product at Cartesia work on? | 1.00 | 0.62 | 0.95 | 1.00 |
| p8 | What kind of interns is Eight Sleep looking for in its AI/ML Research  | 1.00 | 0.81 | 1.00 | 1.00 |
| k1 | Do ATS systems link the abbreviation NLP to natural language processin | 1.00 | 0.96 | 1.00 | 1.00 |
| k2 | What gates must a resume pass before Jarvis shows it? | 1.00 | 0.84 | 0.66 | 1.00 |
| k3 | What hard caps does the Jarvis quality score apply? | 1.00 | 0.96 | 0.50 | 1.00 |
| k4 | How common were work-authorization blockers for an F-1 CPT student in  | 1.00 | 0.81 | 1.00 | 1.00 |
| k5 | Which job board APIs does Jarvis read, and why does it not read Linked | 1.00 | 0.90 | 0.92 | 1.00 |
| k6 | What weights does the Jarvis ATS-style score give to each part, and ho | 1.00 | 0.92 | 0.81 | 1.00 |
| k7 | Does repeating a keyword many times raise the ATS match rate? | 1.00 | 0.85 | 1.00 | 1.00 |
| k8 | What is CPT and how is it different from OPT and H-1B? | 1.00 | 0.89 | 0.64 | 1.00 |

Latency of the same run (local server, warm, 1 process): median time to first token **2.9 s**, total
3.71 s, retrieval 0.4 s, LLM time 3.26 s (v6 all-OpenAI: TTFT 3.52 s, total 5.09 s).
Cost per RAG question at list prices: **$0.000617** (v6: $0.000395); OpenAI is the only paid provider.

Planner quality on the 58-phrasing command eval (`scripts/eval_commands.py` cases, paced like real use): Groq
`gpt-oss-120b` 53/57 correct in a median 0.82 s (+1 OpenAI fallback, correct); `gpt-oss-20b` dropped roles (15/18);
OpenAI alone 58/58. The two Groq refusals in that run ("interview prep", "news this week") are what `plan_check` now
escalates.

## 1. RAG quality — RAGAS (history: 2026-10-20/21, Groq writer)

**Test set:** 16 fixed questions with reference answers written from the corpus itself.

- 8 questions about specific real job postings: Numeral, Exa, Eight Sleep, Cartesia.
- 8 questions about the Jarvis playbook: ATS matching, quality gates, work-authorization data, job sources, CPT/OPT.

**Setup:**

- **RAGAS:** version 0.4.3. Metrics: `Faithfulness`, `ResponseRelevancy` (strictness 1), `LLMContextPrecisionWithReference`, `LLMContextRecall`.
- **Judge:** `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`, with thinking off. This model is used nowhere on the answer path, to limit self-preference bias.
  - Groq Qwen 3.8 was tried first; its free-tier rate limits timed RAGAS out.
- **Embeddings for answer relevancy:** the same local bge-small model as the index.
- **Missing scores:** judge calls that failed with provider 503s were re-run per metric (`--fill`) until no value was missing.

### 1.1 Results by iteration

Each row is the whole 16-question set re-generated and re-scored after one change.

| Run | Change | Faithfulness | Answer relevancy | Context precision | Context recall |
|---|---|---|---|---|---|
| v2 | baseline after the rate-limit fix | 0.882 | 0.784 | 0.776 | 0.844 |
| v3 | retrieval: always one unfiltered search, plus the `kind` filter, plus an **employer metadata filter** when a company is named | 0.890 | 0.747 | **0.928** | **0.969** |
| v4 | writer prompt: "every factual sentence must be supported by a cited source; no outside facts" | 0.864 | **0.878** | 0.901 | 0.969 |
| **v5 (final)** | grounded fallback changed from NVIDIA Lightning 30B to **NVIDIA Ultra 550B** | **0.906** | 0.818 | 0.896 | **0.969** |

What the iterations showed:

- **v2 → v3 (retrieval).** "How many paying customers does Numeral serve?" retrieved playbook chunks: the query rewriter had chosen `kind=playbook`, and the filter was exclusive. All four metrics were 0 for that question. The employer filter fixed it, and context recall went from 0.84 to 0.97.
- **v4 → v5 (provider).** Groq's free tier rate-limits bursts, so 7–8 of the 16 writer calls fell back to the second provider. Splitting v4 by the writer that answered:
  - Groq gpt-oss-120b: faithfulness **1.000**
  - NVIDIA Lightning 30B: faithfulness **0.727**, because it added outside facts such as durations and agencies

  Changing the fallback to Ultra raised overall faithfulness to 0.906. In v5, Groq-written answers score 0.939 and Ultra-written answers 0.863.
  - Caveat: which questions hit the fallback depends on rate limits, so the per-writer split is not a controlled experiment.
- **Remaining weak spots:**
  - k5 ("which job APIs and why not LinkedIn"): context recall 0.5. The Workday part of the playbook section was not retrieved.
  - k8 (CPT vs OPT): faithfulness 0.54, and the judge scored answer relevancy 0 for an answer that reads correctly. One-sample relevancy with a 30B judge is noisy.

### 1.2 Final scores by question (v5)

| id | Question (short) | Faith. | Ans. rel. | Ctx prec. | Ctx rec. | Writer |
|---|---|---|---|---|---|---|
| p1 | Numeral FDE time split | 1.00 | 0.68 | 0.93 | 1.00 | Groq 120B |
| p2 | Exa Series C | 1.00 | 0.77 | 0.75 | 1.00 | Groq 120B |
| p3 | Exa FDE duties | 1.00 | 0.92 | 1.00 | 1.00 | Groq 120B |
| p4 | Eight Sleep hours | 0.75 | 0.91 | 1.00 | 1.00 | Groq 120B |
| p5 | Cartesia SSMs | 1.00 | 0.96 | 1.00 | 1.00 | Groq 120B |
| p6 | Numeral customers / funding | 1.00 | 0.95 | 1.00 | 1.00 | Groq 120B |
| p7 | Cartesia product engineer | 1.00 | 0.92 | 0.92 | 1.00 | NVIDIA Ultra |
| p8 | Eight Sleep interns | 1.00 | 0.90 | 1.00 | 1.00 | Groq 120B |
| k1 | NLP abbreviation | 1.00 | 0.79 | 1.00 | 1.00 | NVIDIA Ultra |
| k2 | resume gates | 1.00 | 0.92 | 0.67 | 1.00 | NVIDIA Ultra |
| k3 | quality-score caps | 0.80 | 0.86 | 0.45 | 1.00 | NVIDIA Ultra |
| k4 | blocker frequency | 1.00 | 0.83 | 1.00 | 1.00 | Groq 120B |
| k5 | job APIs / LinkedIn | 0.70 | 0.84 | 0.88 | 0.50 | NVIDIA Ultra |
| k6 | ATS weights | 0.70 | 0.89 | 0.76 | 1.00 | Groq 120B |
| k7 | keyword repetition | 1.00 | 0.95 | 1.00 | 1.00 | NVIDIA Ultra |
| k8 | CPT vs OPT vs H-1B | 0.54 | 0.00 | 1.00 | 1.00 | NVIDIA Ultra |
| **mean** | | **0.906** | **0.818** | **0.896** | **0.969** | |

## 2. Other agents (functional checks on the live server)

These checks come from `scripts/live_check.py` against `uvicorn main:app`. Results are in `docs/live_checks/`.

| Query type | Agents (planner choice) | Providers used | Result |
|---|---|---|---|
| "Find machine learning internships in the US, last 30 days" | job_search → writer | Groq 20B (plan), NVIDIA Ultra (writer) | 10 verified internships, read live from the employer boards (KLA, …). `search_jobs` took 26.9 s; time to first token 28 s |
| "SWE internships at Stripe; do they block F-1 CPT?" | job_search → job_analysis → writer | Groq, NVIDIA Lightning, NVIDIA Ultra | Found Stripe's only matching posting, a high-school program, and flagged it with the new `degree_level_high_school` rule. 14 s total |
| "Latest news this week on tech internship hiring" | knowledge (+ Tavily live web) | Groq | Web results cited as `live_web` sources. 4 s |
| Resume + job pasted | job_analysis → resume → writer | Groq, NVIDIA Lightning, NVIDIA Ultra, **Gemini 3.6 Flash (review)** | ATS 50.6 (gate 85), deterministic quality 85.3, Gemini rubric 81, fix plan grounded in playbook rules. 18.7 s |
| Follow-up: "For the second company you listed, what skills…?" | knowledge | Groq | Resolved "the second company" from history (Tennr) and answered from that posting |
| Broken tool (asyncio bug during development) | knowledge failed → writer | Groq | The graph did not crash; the answer said which agent failed |

Other checks of the deterministic parts:

- **Eligibility rules:** precision and recall 1.0 on 60 hand-labelled sentences from real postings (`training/public/eval_eligibility.py`).
- **Calibration verdicts:** the 10 calibration jobs keep their verdicts.
- **Offline tests (historical, 2026-10-21):** 36 passed then; the current count is in section 0.4.

## 3. Latency

### 3.1 Knowledge (RAG) turns, warm, local server (v5 run, 16 questions)

| Measure | Median | p90 | Max |
|---|---|---|---|
| Time to first token | **1.73 s** | 2.46 s | 5.96 s (first question: embedding model still warming) |
| Total turn | 2.43 s | — | 8.4 s |
| Retrieval (2–4 `knowledge_search` MCP calls) | 0.38 s | — | 1.56 s |
| LLM time (planner + rewriter + writer) | 1.88 s | — | 8.0 s |

**Per model, measured inside these runs:**

| Model | Median time to first token | Median call time | Avg tokens in / out |
|---|---|---|---|
| Groq gpt-oss-20b (plan, rewrite) | 0.31 s | 0.38 s | 258 / 73 |
| Groq gpt-oss-120b (writer) | 0.40 s | 0.62 s | 1,443 / 193 |
| NVIDIA Nemotron 3 Ultra (writer fallback) | 0.84 s | 3.24 s | 1,316 / 203 |

**Before vs after the rate-limit fix (v1 → v5):**

- **v1:** median time to first token 9.4 s, p90 14.4 s. The OpenAI SDK's automatic retries waited out Groq 429s.
- **v5:** median 1.7 s. SDK retries are now 0 and each task has a first-token budget, so a rate-limited provider is skipped at once, and the skip is visible in the trace.

### 3.2 Other turn types (warm)

| Turn | Time to first token | Total | Where the time goes |
|---|---|---|---|
| job search (live ATS APIs) | 28 s | 35 s | reading about 200 employer boards (`search_jobs` 26.9 s); cached for 30 min per filter set |
| search + analysis | 6.8 s | 14 s | board read 3.4 s (company filter) + 2 LLM steps |
| resume score | 11 s | 18.7 s | Ultra plan and Gemini review run in parallel (~7–10 s) |

### 3.3 Cold start vs warm

| Environment | Cold start | Warm (median time to first token, RAG) |
|---|---|---|
| Local (`uvicorn`, 2 vCPU VM) | server ready in 4.2 s; first answer's first token 6.0 s (loads bge-small, Chroma, MCP session) | 1.7 s |
| Cloud Run (min-instances 0, 1 vCPU, 2 GiB), measured 2026-10-27 after ~25 min idle | first request (`/health`) answered in **31.2 s** (container start + 9.0 s RAG warm-up before traffic); the first RAG question on that new instance: first token **8.2 s**, total 8.8 s | first token 4.2-4.7 s, total 4.8-5.3 s (section 0.3) |

The app hides part of the cold start: the FastAPI lifespan pre-loads the embedding model and opens the index before it accepts traffic.

## 4. Cost per query

**Current system (2026-10-27).** OpenAI `gpt-6-luna` is the only paid provider ($0.10 / $0.50 per 1M input / output
tokens, from OpenAI's model docs, 2026-10-26); Groq, Gemini and NVIDIA run on free tiers, embeddings are local, and Cloud
Run is covered by the course credit. Costs are computed from the token counts the router records (`usage` events):

| Turn type (2026-10-27) | Measured cost |
|---|---|
| Knowledge / RAG turn (v7 mean of 16, section 0) | **$0.0006** (OpenAI writer; the Groq planner and rewriter would add about $0.0002 at Groq's paid list price) |
| Job search turn (Meta, 71 postings screened) | about $0.0006 (planner + self-check on Groq, answer on OpenAI) |
| Resume build (two writers, crossed fact-checks, two scorers) | estimated $0.003-0.01 (not yet measured from token counts) |

At 1,000 mixed queries a month this is about $1-3 of OpenAI usage. The figures below are the 2026-10-21 list-price
estimates for the free-tier providers, kept for reference.

| Model | List price (USD per 1M tokens, input / output) |
|---|---|
| Groq openai/gpt-oss-20b | 0.075 / 0.30 |
| Groq openai/gpt-oss-120b | 0.15 / 0.60 |
| Groq qwen/qwen3.8-27b | 0.80 / 4.00 |
| Gemini 3.8 Flash | 0.75 / 3.75 (rates double on 2027-01-01) |
| NVIDIA NIM (build.nvidia.com) | free developer access |

| Turn type | Estimated cost at list price |
|---|---|
| Knowledge / RAG turn (v5 mean of 16) | **$0.00027** (≈ 1,800 input + 340 output tokens across 3 LLM calls) |
| Job search turn | $0.00005 |
| Resume turn (includes the Gemini review, ~3k tokens) | $0.0022 |

At 1,000 queries a month with a typical mix, that is under $1. The binding constraint is free-tier **rate limits**, not money, which is why the router falls back to another provider instead of waiting.

## 5. Provider comparison

| Provider / model | Strengths observed | Weaknesses observed | Role in Jarvis |
|---|---|---|---|
| **OpenAI** gpt-6-luna (2026-10-27) | most faithful writer measured (RAGAS faithfulness 1.00 in v7); 58/58 on the command eval | 3-5 s per call, so three sequential calls gave a 5 s first token on Cloud Run; paid | answer writer, job analysis, refusal re-check, planner fallback |
| **Groq** gpt-oss-120b as planner (2026-10-27) | 0.8 s median, 53/57 on the command eval, $0.15/M | free-tier token-per-minute limit sends bursts to the fallback; occasionally refuses in-scope questions (escalated) | supervisor plan, search self-check, query rewrite |
| **Groq** gpt-oss-20b | fastest first token (0.2–0.4 s), reliable JSON when reasoning effort is low | free-tier rate limits on bursts | planner, query rewriter |
| **Groq** gpt-oss-120b | most faithful RAG writer (RAGAS 0.94–1.00) at sub-second first token | same rate limits, which forced fallbacks in 7 of 16 v5 questions | grounded writer |
| **NVIDIA** Nemotron 3.5 Lightning 30B | ~0.3 s first token, free | less faithful as a RAG writer (0.73 in v4): adds outside facts | short briefs (`live`) |
| **NVIDIA** Nemotron 3 Ultra 550B | strongest free model for multi-agent synthesis; first token 0.8–5 s | slower; 40 RPM shared limit | resume plan, multi-agent writer, grounded fallback |
| **NVIDIA** DeepSeek V4.1 Flash | different family from the writer | ~19 s first token; frequent first-token timeouts | last-resort reviewer |
| **Google** Gemini 3.8 Flash | 1M context | 12–49 s to first token or 503 "high demand" on 2026-10-21 | very-long-context fallback only |
| **Google** Gemini 3.6 Flash | ~4–7 s, good structured rubric JSON | sometimes wraps JSON in fences (parsed anyway) | independent resume reviewer |

Every number in this table comes from the live probes on 2026-10-20/21 and from the eval runs above. Free-tier latency and limits change from day to day.

## 6. How to reproduce

```bash
# index (about 15 min on 2 vCPUs; resumable)
python scripts/build_index_resumable.py 160      # repeat until it prints "complete"
# generate answers through the full graph, then score with RAGAS (separate venv: ragas==0.4.3)
python scripts/rag_eval_generate.py
python scripts/rag_eval_ragas.py 5               # repeat; then `--fill` until no values are missing
# live HTTP/SSE checks
uvicorn main:app --port 8080 &
python scripts/live_check.py http://127.0.0.1:8080 0 1 2 3 4 5
# checks against the deployed service (section 0): see scripts/live_deployed/README.md
```
The generate / score scripts write `docs/eval/rag_runs.json` and `ragas_scores.final.json`; the current run is saved as
`rag_runs_v8_final.json` and `ragas_scores_v8_final.json`.

## Sources (pricing and limits, checked 2026-10-21)

- [Groq pricing (morphllm, Oct 2026)](https://www.morphllm.com/groq-pricing)
- [Gemini 3.8 Flash pricing (eesel.ai)](https://eesel.ai/blog/gemini-3-8-flash-pricing)
- [NVIDIA NIM free tier (freellm.net)](https://freellm.net/providers/nvidia-nim)
