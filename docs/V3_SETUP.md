# Jarvis v3 (owner-only) - setup

v3 is a separate Cloud Run service (`jarvis-v3`) built from this folder. The submitted `jarvis-v2` service, its demo and
its code are untouched. v3 reads and writes the same owner Jobs / Applications data in Firestore.

## 1. Deploy (PowerShell, from this folder)

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy_v3.ps1 -ProjectId jarvis-internship-yash-2026
```

It prints the v3 URL and the Outlook redirect URI. First run also enables Cloud Scheduler and creates the hourly
`jarvis-v3-tick` job (48-hour cleanup of rejected jobs; Outlook check every 12 hours).

## 2. Microsoft app for the email agent (once, about 10 minutes)

1. Open https://entra.microsoft.com (or portal.azure.com) and sign in with **applications@example.com**.
2. App registrations -> New registration.
   - Name: `Jarvis v3`
   - Supported account types: **Personal Microsoft accounts only**
   - Redirect URI: platform **Web**, value = the redirect URI printed by the deploy script
     (`https://<jarvis-v3 url>/api/mail/callback`)
3. Copy the **Application (client) ID**.
4. Certificates & secrets -> New client secret -> copy its **Value** (shown once).
5. API permissions -> Add -> Microsoft Graph -> Delegated: `Mail.Read`, `Calendars.ReadWrite`, `offline_access`, `User.Read`.
6. In this folder's `.env` add (never commit `.env`):
   ```
   MS_CLIENT_ID=<application (client) id>
   MS_CLIENT_SECRET=<client secret value>
   ```
7. Run the deploy script again, open v3 -> **Email updates** -> **Connect Outlook**, sign in with
   applications@example.com and accept. Any other mailbox is refused.

## What runs where

| Feature | Where |
|---|---|
| Voice input | browser speech recognition (Chrome / Edge) |
| Upload screenshot / PDF | `/api/board/upload` -> vision model -> official posting lookup -> Pending, or Needs Review with a link box |
| Analyze all | `/api/board/analyze-all`, 3 at a time on the server (CPU always allocated on this service) |
| Rejected cleanup | scheduler tick, 48 h after rejection, unless saved |
| Email updates + calendar | scheduler tick every 12 h, or "Check email now"; Microsoft Graph, read-only mail, calendar events |

## Auto-apply and Jarvis Fill (added 2026-10-29)

- **Resume page**: Analyzed -> Resume Ready -> Needs you. *Build all resumes* and *Auto apply all* run on the server.
- **Cloud agent**: applies on Greenhouse, Lever and Ashby only, with the answers in `private/apply_answers.json`
  (packed into the `JARVIS_V3_OWNER_BUNDLE` secret by `deploy_v3.ps1`; v2 keeps its own unchanged `JARVIS_OWNER_BUNDLE`).
  Limits: 30 submissions a day, one per company per 7 days (`APPLY_DAILY_LIMIT`, `APPLY_COMPANY_DAYS`). The hourly
  scheduler tick continues runs that stopped at the daily limit.
- **Stops instead of guessing**: new questions (answer once on the card - remembered), experience essays (approve the draft),
  CAPTCHA puzzles, anti-bot questions, sign-in walls, required transcripts/cover letters, non-US work questions,
  form errors, and any Submit that the page does not confirm ("not confirmed" - check email, never auto-retried).
- **Jarvis Fill** (`/fill/install`): bookmark for Android Chrome, extension or bookmark for laptop Chrome. The Jarvis tab
  asks you to confirm the site before answers leave Jarvis; it never presses Submit.
- **Job-site password** (optional, for sign-up/sign-in forms filled by Jarvis Fill only): add `JOB_SITE_PASSWORD=...`
  to `jarvis-v3/.env`; `deploy_v3.ps1` stores it in Secret Manager. It is never shown on cards or in logs.
