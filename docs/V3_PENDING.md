# Kairo update (2026-11-04) - see docs/KAIRO.md
- DONE: P1.1 skill-questions "[object Object]" (models moved to module level; test added)
- DONE: P1.2 form answers saved (gender, Hispanic/Latino, race, address, phone type/code, how-heard, previously-worked)
- DONE: P4 Outlook/Azure - dropped; email agent reads owner@example.com directly
- DONE: Build all crash (durable queue), approval before submit, 24-Hour Jobs, daily 6 AM run, voice, uploads, link checks
- STILL PENDING: P2 Kairo Fill improvements, P3 Greenhouse email security code, P5 resume follow-ups

# Jarvis v3 – status and pending list (updated Fri 2026-10-30, resume Monday)

Code lives in `jarvis-v3` on the laptop. Live site: https://jarvis-v3-mgwuu54bnq-uw.a.run.app
Redirect URI for Azure: https://jarvis-v3-mgwuu54bnq-uw.a.run.app/api/mail/callback

---

## ✅ DONE (built, tested; deployed unless noted)

1. v3 app: voice input, screenshot/PDF upload, Analyze all, 48 h rejected cleanup + Save, blue theme, Email screen
2. Owner-only sign-in gate (500-error fix)
3. Renames: Applications → **Resume**, Email updates → **Application Dashboard**
4. Cloud auto-apply (Greenhouse / Lever / Ashby), 30/day, 1 per company per week, Test fill, "What the agent saw"
5. Option A: answer a new form question once → remembered
6. Option C: Jarvis Fill bookmark + Chrome extension + setup page; Apply kit on Needs-you cards
7. Fit gate + **Low fit** column; non-US and longer-than-one-summer postings rejected at analysis
8. Off-target jobs no longer copy the posting title into the resume header
9. **Undo Build all**, **Remove resume**, **Rebuild resume**; Build all builds one at a time
10. Resume builder agent: whole-library retrieval, requirement→evidence map, self-check, report, gap questions
11. Agent upgrades (Oct 30): evidence the map cites wins space; long job capped on technical postings; near-duplicates
    and bootcamp filler dropped; tech-stack line per project; 4 deep projects; concrete-tools-only skills, grouped;
    title-only header; summary = evidence (none for SWE/AI); past tense, no "Assignment"/"reported"; current job always
    shown; numbers preferred; awards/publications compete for space; **critic loop** (recruiter-style review, keeps a
    revision only if it scores higher). Google FDE test: quality 92.8, NVIDIA 88, Groq 92.
    → **Deploy status: user chose option B (deploy now) — confirm the deploy ran; then Undo Build all + Build all.**

## ⏳ PENDING (in priority order)

### P1 – quick bugs
1. **Skill questions dialog "[object Object]"** — never saves. Cause: `GapAnswer`/`GapsIn` models defined inside
   `install()` in `jarvis/v3/apply/routes.py` (with `from __future__ import annotations`) → FastAPI 422.
   Fix: move models to module level, add a test that POSTs `/api/resume/{key}/gaps`, make `api()` in board.js/v3.js
   show readable errors. (Answers given so far were not saved.)
2. **Save form answers** to `private/apply_answers.json`: Gender Male, Hispanic/Latino No, Race Asian; address
   123 Example St, Los Angeles, California 90007, USA; phone type Home Cellular, code +1, number(555) 010-0000
   (no +1 when a code box exists); "How did you hear" → company's own website option; "Previously worked for
   <company>" → No (Yes only EY/USC).

### P2 – Jarvis Fill (phone + laptop)
3. Short (~500-char) loader bookmark — current one gets truncated on the tablet → silent failure; show "starting…" and
   clear errors. Optional "Always allow this site".
4. Draft **every** written question (not only required) — Meta prescreen skipped 3 AI questions.
5. Resume attach: ask which job when several cards match (Meta); Workday dropzone (hidden file input under
   "Resume/CV"); warn in the panel when not attached.
6. Press **Add / Add Another / Add link** buttons, then fill (Workday work experience, education, websites; Meta links).
7. Repeated blocks: map Work Experience 1/2/… and Education 1/2 to profile records; Location from each record
   (EY = Mumbai, India); "I currently work here" only for the current job.
8. Workday dates MM/YYYY: fill month AND year (only year was filled → error); education YYYY.
9. Workday button dropdowns (Degree, State) and type-and-pick fields (Field of Study, Skills, How did you hear).
10. Role Description boxes: fill from that job's top 2–3 verified bullets.
11. Workday flow memory: Apply Manually → sign in / create account → page by page.
12. **"Learn from this form"** on Mark applied: show what you typed, save the general answers.

### P3 – auto-apply
13. Greenhouse **email security code** (Scale): C) detect it → Needs you card; then B) live take-over; then A) read
    code from Outlook (needs Azure). Until then: don't Auto apply Greenhouse jobs.

### P4 – Outlook / Azure (Email agent) — REPLACED by Gmail forwarding bridge (built Oct 30, see below)
14a. BUILT: jarvis/v3/gmail_bridge.py – Outlook auto-forward -> Gmail; IMAP read-only with app password (only mail addressed
     to applications@example.com); Google Calendar events via the Cloud Run service account. .env: GMAIL_ADDRESS,
     GMAIL_APP_PASSWORD (GCAL_ID optional). Share Google Calendar with the service account printed by deploy_v3.ps1.
     Pending: user setup + live test with a real forwarded email.
14. Azure app registration still failing. History: Outlook account sent to the "Microsoft Services" directory
    (F8CDEF31-…) → "no access"; Azure for Students check refused; code loop on the free-trial signup (likely a
    Microsoft security hold after many attempts). User says it is "not working properly" — get the exact screen /
    error on Monday. Options: (a) retry portal.azure.com once and check for "Default Directory"; (b) create the Azure
    account with Gmail and register the app with "Personal Microsoft accounts only" (Jarvis still reads only
    applications@example.com); (c) Microsoft support with session id 888aa68e-9c74-42e4-8587-327772d3d9c6.
    Then: MS_CLIENT_ID / MS_CLIENT_SECRET in jarvis-v3/.env → redeploy → Connect Outlook.

### P5 – resume system follow-ups
15. Optional master-data questions (engineering numbers, tools) — option B from the Oct 30 analysis.
16. Separate "Software Engineer" emphasis profile (option C) — later.
17. Watch build time (~2.5–3 min) vs the 5-minute request limit.

## Personal follow-ups (not code)
- Meta Data Scientist Intern (Product Analytics): prescreen due **Nov 5**; re-upload the resume via "Update".
- Scale (Greenhouse): finish manually, enter the new email code, Mark applied.
- Google FDE Intern resume ready in `private/applications/owner/google-fde-intern/`.

## P0 – Outlook account locked (decision Oct 30: option C)
- Microsoft sign-in for applications@example.com loops on a security code that never arrives; no other
  verification option. User is filing the recovery form at account.live.com/acsr (contact: Gmail).
- **Monday:** if access is NOT restored -> switch to Gmail (option B):
  1. private/profile.json contact.resume_email / application_email + email_policy -> Gmail address (ask user);
     update jarvis/resume/contact.py tests; rebuild owner bundle on deploy.
  2. gmail_bridge: also accept mail addressed to GMAIL_ADDRESS (direct mode), MAILBOX -> configurable.
  3. Old applications stay on Outlook until recovery.
- If access IS restored: set Outlook -> Gmail forwarding, add GMAIL_ADDRESS / GMAIL_APP_PASSWORD to .env, deploy,
  share Google Calendar with the service account, test "Check email now".
- Meta prescreen due Nov 5 – reset Meta careers password via Meta if its login uses the Outlook address.
