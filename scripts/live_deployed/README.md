# Live checks against the deployed service

Run from this folder with the pinned environment (`pip install -r ../../requirements.txt`; Playwright Chromium for the
`s*.py` browser scripts). `U` (environment) overrides the service URL. Owner checks read `JARVIS_OWNER_PASSWORD`
from the local `.env` (never printed).

| Script | What it checks |
|---|---|
| `rub.py <owner\|demo> <chat1\|chat2\|chat3\|resume>` | rubric chat checks: RAG + citations, follow-up, live web, out of scope, Meta search, search + skills, link analysis, broken link, resume scoring |
| `rboard.py <owner\|demo>` | Jobs board: search, Analyze, Build Resume, downloads, apply link, status rules |
| `rplat.py` | SSE streaming, trace types, citations, external MCP client, thread after redeploy, no secrets in static files |
| `stream.py "<question>" <cookie file> <seconds>` | one turn with per-phase timings (latency tables in `docs/evaluation.md` 0.3) |
| `rrole.py <tag> "<search>" [title words]` | demo resume workflow for one role; saves files to `docs/eval/demo_resumes/` |
| `s1_search.py`, `s2_analyze.py`, `s3_race.py`, `s4_final.py`, `s5_resume.py` | real-browser (Playwright) checks with screenshots in `docs/eval/ui_live/` |
| `checker_challenge.py` | resume checker on good / weak / unrelated / stuffed / fabricated synthetic resumes |

Results are appended to `results*.jsonl` here; the 2026-10-27 run is in `docs/live_checks/2026-10-27_deployed_run1.jsonl`.
