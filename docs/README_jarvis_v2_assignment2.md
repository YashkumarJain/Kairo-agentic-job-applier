# Jarvis: multi-agent job-search assistant (CSCI 599, Assignment 2)

Jarvis is a LangGraph **supervisor** that sends each request to four specialized agents:

- **job search**: live employer job boards
- **knowledge**: RAG over 857 real tech job postings plus the Jarvis playbook
- **job analysis**: ATS keywords and work-authorization screening
- **resume**: scoring and fix plans

LLM routing is **cost-based, by task** across four providers (cheap model for short structured steps, capable model for planning and multi-step synthesis). **Groq `gpt-oss-120b`** runs the quick structured steps (search self-check, retrieval query rewrite); **OpenAI `gpt-6-luna`** makes the supervisor plan, writes every answer and the job-analysis brief, and re-checks any "out of scope" decision from a fallback planner before Jarvis refuses; **Google Gemini** is the independent resume reviewer and second resume writer; **NVIDIA NIM** and Groq score resumes side by side. Fallbacks are always labelled in the UI (`LLM_FALLBACK=explicit`, or `off` to show an error instead). Answers stream over **SSE** to a vanilla HTML/CSS/JS chat page, which shows the routing decision, an inspectable trace and the citations for every turn. Tools are shared between agents through **MCP**: Tavily Remote MCP and Jarvis' own career-tools MCP server. The app is deployed on **Cloud Run**, and conversations persist in **Firestore**.

**Live deployment:** https://jarvis-v2-663769790521.us-west1.run.app (no sign-in needed: visitors get the demo, which runs the full agent with a synthetic candidate). Health: `/health`, readiness: `/ready`, shared MCP tools: `/tools/mcp`.

- Architecture, state schema, routing table, RAG design and MCP sharing: [`docs/architecture.md`](docs/architecture.md)
- RAGAS, latency, cost and provider comparison: [`docs/evaluation.md`](docs/evaluation.md)
- Development log: [`PROCESS_LOG.md`](PROCESS_LOG.md)

## Using the app (three tabs, Assistant first)

| Tab | What it shows |
|---|---|
| **Assistant** | The supervisor chat with routing, trace and citation panels. A one-line status shows the agent that is running and the elapsed time from real trace events, then the server-measured total. |
| **Jobs** | A Jira-style screening board with four columns: **Analyzed** (green), **Pending Analysis** (yellow), **Needs Review** (orange: analysis done but eligibility undecided - never shown as a pass) and **Not Applicable / Rejected by Screening** (red, with the quoted blocker). **Find new jobs** runs the job-search agent. **Analyze** runs the JD analyzer; the card moves to the column its result decides, the page says where and why, highlights the card and offers **View Analysis**. Click a card for details: eligibility quotes, the summary, skills proven (as "N of M"), keywords and the job description. |
| **Applications** | A four-column board: **Resume Ready**, **Applied** (green), **Incomplete Application** (yellow) and **Rejected** (red). **Apply Now** opens the posting and then *asks* whether you submitted. Nothing is marked Applied without your confirmation, which the server enforces too (`confirmed=true`). The details show the checker scores with what each one measures, fixes, gaps, progress history and notes. |

**Demo and owner modes.** Visitors use Jarvis without signing in, and the demo runs the **complete agent exactly like the owner account**: job search reads live employer job boards, job analysis screens real postings, and the resume builder and scorers run the same code. Only the candidate differs. Each account's candidate data is a **master dataset in JSON format** (contact, education, experience, projects, skills, certifications and the work-authorization answers the eligibility screen uses): the demo uses a fictional candidate, Alex Rivera (`corpus/demo_profile.json`), and the owner's real master JSON is mounted from Secret Manager, never in the image. Each visitor gets an isolated, rate-limited board in Firestore (`demo-<visitor id>`) that starts empty; nothing is ever submitted to an employer. The owner signs in (no registration); the owner's profile, jobs, applications, files and conversations sit behind the signed session on every API route and download.

**Free-form requests.** The supervisor model reads the request (typos included) into a structured search; it was evaluated on 58 real phrasings (58/58 correct) and 14 hard multi-intent / follow-up cases (14/14), not on every possible wording: "Find the4 latest Internship at meta" becomes Meta, any role, internships, the 4 newest. The job-search agent then checks its own result and, when it is empty or short, changes one thing and searches again (up to 3 times, shown in the Trace tab). Requests that are not about jobs get a short polite reply. `python scripts/eval_commands.py` re-runs the 58-phrasing command eval.

**Which model does what.** OpenAI plans (supervisor) and writes the answer and the job analysis; Groq rewrites retrieval queries and self-checks thin searches. Resume wording is drafted by OpenAI *and* Gemini; each draft is fact-checked by the other model, and the better passing draft per bullet is kept (the score report says who wrote each one). NVIDIA and Groq then score the finished resume side by side as advisory opinions, never averaged; their suggestions are shown as "not applied" so they stay independent judges. Once a resume is built, the job moves from the Jobs board to Applications → Resume Ready, and **Apply Now** opens the employer's own application page in a new tab.

Resumes are one page, filled to the bottom, and tailored per role family. For software, AI and data roles, projects come first. For forward deployed roles, experience comes first. Roles at the same employer share one heading, and every resume comes with a score report.

## Repository layout

| Path | What it holds |
|---|---|
| `main.py` | FastAPI app: `POST /api/chat` (SSE), `/tools/mcp` (MCP server), `/health`, `/api/threads/{id}`, static UI |
| `jarvis/graph.py` | LangGraph supervisor, the 4 agents and the streaming writer |
| `jarvis/llm/router.py` | 4-provider, task-based (cost-based) router with labelled fallbacks, timing and cost |
| `jarvis/mcp/career_server.py` | Jarvis career-tools MCP server |
| `jarvis/mcp/clients.py` | MCP clients (Tavily Remote MCP and career-tools), with traces |
| `jarvis/rag/store.py` | Ingestion, chunking, local embeddings, Chroma storage and retrieval |
| `jarvis/store.py` | Firestore (Cloud Run) or in-memory (local) conversation store |
| `jarvis/board.py`, `jarvis/workflow.py` | Jobs / Applications dashboards: per-account job board and tracker (Firestore), and the find → analyze → build + score pipeline |
| `jarvis/analysis/`, `jarvis/resume/`, `jarvis/discovery/` | Trained keyword/eligibility engine, ATS and quality scoring, ATS board connectors |
| `static/` | UI: `index.html`, `app.js` (chat), `board.js` (Jobs / Applications), `style.css` (no framework, no build step) |
| `corpus/playbook/` | Playbook documents in the RAG corpus |
| `corpus/demo_profile.json` | **Synthetic** demo candidate used by the deployed resume scorer |
| `scripts/` | Index build, RAG evaluation, live checks |
| `tests/` | 187 offline tests (no network, no keys); `scripts/live_deployed/` checks the deployed service |
| `data/public/jobs/` | Public RAG corpus (`tech9.parquet`, CC BY 4.0) with source, license and checksum |
| `chroma_index/` | Generated RAG index (not in the zip): built by `scripts/build_index_resumable.py`, baked into the image |

## Providers and access (what you need)

| Service | Env var | Cost / access (checked 2026-10-21) |
|---|---|---|
| OpenAI (default) | `OPENAI_API_KEY`, `OPENAI_MODEL` | paid; `gpt-6-luna` verified 2026-10-26 in OpenAI's model docs and in this key's `/v1/models` list; $0.10 / $0.50 per 1M tokens (docs) |
| Groq | `GROQ_API_KEY` | free plan (rate-limited); paid list prices: gpt-oss-20b $0.075 / $0.30 per 1M tokens, gpt-oss-120b $0.15 / $0.60 |
| NVIDIA NIM (build.nvidia.com) | `NVIDIA_API_KEY` | free developer access, about 40 requests/min shared across models |
| Google Gemini API | `GOOGLE_API_KEY` | free tier; paid Gemini 3.8 Flash $0.75 / $3.75 per 1M tokens |
| Tavily (Remote MCP) | `TAVILY_API_KEY` | student/free plan |
| Embeddings | none | local `BAAI/bge-small-en-v1.5` (fastembed/ONNX), so no key and no cost |
| Google Cloud | — | Cloud Run + Cloud Build + Firestore + Secret Manager on the course credit |

The model IDs used are pinned in `.env.example`, `jarvis/llm/router.py` and `deploy_v2.ps1`. Every one of them was verified against each provider's model list on 2026-10-20/21.

Measured cost (2026-10-27, `docs/evaluation.md` section 0.6): about $0.0005 per RAG question and $0.0007-0.001 per job search, mostly the paid OpenAI answer; Groq, NVIDIA and Gemini run on free tiers; Cloud Run is covered by the course credit.

## Run locally

Requires Python 3.13. Dependencies are pinned exactly in `requirements.txt` (app) and `requirements-train.txt`
(app + pandas/pyarrow, needed to rebuild the RAG index and for the evaluation scripts).

```bash
python -m venv .venv && source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-train.txt                       # app pins + pandas/pyarrow for the index build
python scripts/check_env.py                                 # every pinned package installed at its pinned version?
cp .env.example .env                                        # then paste your 5 provider API keys (never commit it)
python -m playwright install chromium                       # browser reader for careers sites such as Meta
# RAG index: the generated index is not in the zip; the public corpus is (data/public/jobs/, CC BY 4.0)
python scripts/build_index_resumable.py --check             # corpus checksum + chunk count (7,765), no embedding
python scripts/build_index_resumable.py 600                 # embeds into chroma_index/; repeat until it prints "complete"
uvicorn main:app --port 8080                                # demo mode (synthetic candidate); no sign-in needed
# open http://127.0.0.1:8080
```

The embedding model (`BAAI/bge-small-en-v1.5`, ~130 MB) downloads into `models/` on first use. Local owner mode
(`JARVIS_DEV_NO_AUTH=1`) also needs the author's private `private/profile.json`, which is not part of the submission.

- Run the offline tests with `python -m unittest discover -s tests` (no keys needed; 3 tests that need the private
  profile are skipped).
- Check a running server end to end with `python scripts/live_check.py http://127.0.0.1:8080 0 1 2`.

**Try these queries** (also available as buttons in the UI):

- *Which companies in the knowledge base hire Forward Deployed Engineers, and what skills do they ask for?* (RAG with citations)
- *What is the latest news this week about tech internship hiring?* (Tavily live web)
- *Find machine learning internships in the United States posted in the last 30 days.* (live ATS boards)
- Paste `Resume: … Job: …` and ask for a score. `corpus/demo_resume_query.txt` is a ready example.

## Deploy to Cloud Run

**What you need**

| Kind | Values | Where they go |
|---|---|---|
| Provider API keys (required) | `OPENAI_API_KEY`, `GROQ_API_KEY`, `NVIDIA_API_KEY`, `GOOGLE_API_KEY`, `TAVILY_API_KEY` | `.env` locally; Secret Manager on Cloud Run |
| Session-signing secret (required on Cloud Run) | `JARVIS_SESSION_SECRET` - random, generated once, never typed by hand | Secret Manager (the app refuses to start on Cloud Run without it) |
| Owner sign-in (optional) | `JARVIS_OWNER_PASSWORD`, private `private/profile.json` (packed into the `JARVIS_OWNER_BUNDLE` secret) | Secret Manager; not needed for the demo |
| RAG index (required) | `chroma_index/` built locally (see "Run locally"); it is uploaded with the source and baked into the image | local folder |

Also: `gcloud` installed and logged in (`gcloud auth login`), and a project with billing or the course credit.

**Option A - script (PowerShell), from this folder:**

```powershell
./deploy_v2.ps1 -ProjectId <your-project-id> -DemoOnly    # public demo only: the 5 API keys, no owner files
./deploy_v2.ps1 -ProjectId <your-project-id>              # demo + owner sign-in (needs private/profile.json and JARVIS_OWNER_PASSWORD)
# optional: -Region us-west1 -Service jarvis-v2
```

The script is idempotent. It enables Cloud Run, Cloud Build, Artifact Registry, Secret Manager and Firestore; creates
the Firestore (Native) database if missing; copies the keys from `.env` into Secret Manager through a temp file that is
deleted (values are never printed); creates `JARVIS_SESSION_SECRET` once (48 random bytes) and reuses it so sessions
survive redeploys; packs the owner bundle unless `-DemoOnly`; grants the runtime service account secret access and
`roles/datastore.user`; builds with Cloud Build (`.gcloudignore` keeps `.env`, `private/`, `data/`, `tests/` and
`training/` out of the upload); and deploys with min instances 0, max 3, 1 vCPU, 2 GiB, a 300 s timeout and
concurrency 10, then prints the URL.

**Option B - manual commands (bash), demo only:**

```bash
PROJECT=<your-project-id>; REGION=us-west1
gcloud config set project $PROJECT
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com firestore.googleapis.com
gcloud firestore databases create --location=$REGION --type=firestore-native        # skip if it already exists

# provider keys: read from your shell environment (never paste a key into a file you commit)
for k in OPENAI_API_KEY GROQ_API_KEY NVIDIA_API_KEY GOOGLE_API_KEY TAVILY_API_KEY; do
  printf %s "${!k}" | gcloud secrets create $k --data-file=-                         # 'versions add' if it exists
done
# session-signing secret: random, generated here, never shown
openssl rand -base64 48 | tr -d '\n' | gcloud secrets create JARVIS_SESSION_SECRET --data-file=-

# the Cloud Run runtime service account must read the secrets and use Firestore
SA=$(gcloud projects describe $PROJECT --format='value(projectNumber)')-compute@developer.gserviceaccount.com
for s in OPENAI_API_KEY GROQ_API_KEY NVIDIA_API_KEY GOOGLE_API_KEY TAVILY_API_KEY JARVIS_SESSION_SECRET; do
  gcloud secrets add-iam-policy-binding $s --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
done
gcloud projects add-iam-policy-binding $PROJECT --member=serviceAccount:$SA --role=roles/datastore.user --condition=None

gcloud run deploy jarvis-v2 --source . --region $REGION --allow-unauthenticated \
  --memory 2Gi --cpu 1 --concurrency 10 --timeout 300 --min-instances 0 --max-instances 3 --session-affinity \
  --set-env-vars STATE_BACKEND=firestore,FIRESTORE_PROJECT_ID=$PROJECT,OPENAI_MODEL=gpt-6-luna,LLM_FALLBACK=explicit,JARVIS_OUT_DIR=/tmp/jarvis_out,JARVIS_SEEN_DIR=/tmp \
  --set-secrets OPENAI_API_KEY=OPENAI_API_KEY:latest,GROQ_API_KEY=GROQ_API_KEY:latest,NVIDIA_API_KEY=NVIDIA_API_KEY:latest,GOOGLE_API_KEY=GOOGLE_API_KEY:latest,TAVILY_API_KEY=TAVILY_API_KEY:latest,JARVIS_SESSION_SECRET=JARVIS_SESSION_SECRET:latest
```

The other model IDs default to the values in `.env.example` (`jarvis/llm/router.py`); add them to `--set-env-vars`
to override. For owner sign-in, also create `JARVIS_OWNER_PASSWORD` and the `JARVIS_OWNER_BUNDLE` file secret as
`deploy_v2.ps1` does.

**Verify the deployment:**

- `GET /health` lists the providers whose keys are configured (a configured key is not proof the provider answers),
  `rag_chunks: 7765`, `state_backend: firestore`, the Cloud Run `revision` and the `source_sha256` of the deployed code;
  `GET /ready` is 200 only when RAG and the primary provider are available.
- Ask one RAG question and one live-web question in the UI, and check the Routing and Trace tabs (they show which
  providers actually answered).
- Send a follow-up in the same chat after a redeploy. It still sees the earlier turn, because state lives in Firestore.

## Security and data notes

- Keys live only in `.env` (gitignored) locally and in Secret Manager on Cloud Run. Traces record tool names and argument *names*, never values that contain keys.
- The public deployment uses a **synthetic** candidate profile. The author's real profile and training data stay in `private/`, which is excluded from git, the upload and the image.
- The corpus postings are CC BY 4.0 (makenomistakes/tech-job-postings-9-ats). Live job data comes only from public ATS APIs, never from LinkedIn or other sites whose terms forbid scraping.

## Framework choice

The frontend is plain HTML/CSS/JavaScript with no HTMX and no build step. It reads the SSE stream with `fetch()` and a `ReadableStream`, because the chat endpoint is a POST.
