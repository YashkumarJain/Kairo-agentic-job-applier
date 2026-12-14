# Kairo (Jarvis v3, owner-only) -> its own Cloud Run service. Run from the jarvis-v3 folder in PowerShell:
#   ./deploy_v3.ps1 -ProjectId <your-project-id>
# Leaves the submitted jarvis-v2 service untouched. Adds: CRON_SECRET (scheduler), optional MS_CLIENT_ID / MS_CLIENT_SECRET
# (Outlook email agent), CPU always allocated (background Analyze all), and an hourly Cloud Scheduler job.
# What it does (idempotent; safe to re-run):
#   1. enables Cloud Run, Cloud Build, Artifact Registry, Secret Manager, Firestore APIs
#   2. creates the Firestore (Native) database if missing
#   3. copies the API keys and the two login passwords from .env into Secret Manager (values piped, never printed)
#   4. creates a random session-signing secret once (kept across deploys so logins survive redeploys)
#   5. packs your private profile into one gzip bundle and stores it as a secret (it is NOT in the image);
#      Cloud Run mounts it as a file that only the 'owner' login can use
#   6. grants the Cloud Run runtime service account access to those secrets and to Firestore
#   7. builds the image with Cloud Build from this folder (.gcloudignore keeps .env, private/, data/, _sync_* out)
#   8. deploys the service with min-instances 0, max 3, 1 vCPU, 2 GiB, 300 s timeout
# Needs in .env: OPENAI_API_KEY, GOOGLE_API_KEY, NVIDIA_API_KEY, GROQ_API_KEY, TAVILY_API_KEY, JARVIS_OWNER_PASSWORD
# -DemoOnly: deploys the public demo only (synthetic candidate, corpus/demo_profile.json). Needs only the 5 API keys:
#            no private/profile.json, no owner password, no owner bundle; owner sign-in is then disabled.
# Optional in .env: OPENAI_MODEL (default gpt-6-luna), LLM_FALLBACK (explicit | off; default explicit),
#                   JARVIS_OWNER_USER (default yash). The public demo needs no password; only the owner signs in.
param(
  [Parameter(Mandatory = $true)][string]$ProjectId,
  [string]$Region = "us-west1",
  [string]$Service = "jarvis-v3",
  [switch]$DemoOnly
)
$ErrorActionPreference = "Stop"

if (-not (Test-Path "chroma_index")) { throw "chroma_index/ is missing - build it first (python -m jarvis.rag.store)" }
if (-not (Test-Path ".env")) { throw ".env is missing" }
if (-not $DemoOnly -and -not (Test-Path "private/profile.json")) { throw "private/profile.json is missing (needed for the owner login; use -DemoOnly to deploy the demo without it)" }

gcloud config set project $ProjectId | Out-Null
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com `
  secretmanager.googleapis.com firestore.googleapis.com cloudscheduler.googleapis.com

$fs = gcloud firestore databases list --format="value(name)" 2>$null
if (-not ($fs -match "\(default\)")) {
  gcloud firestore databases create --location=$Region --type=firestore-native
}

# --- values from .env (never echoed)
$envmap = @{}
Get-Content .env | ForEach-Object {
  if ($_ -match '^\s*([A-Z_]+)\s*=\s*(.+?)\s*$' -and -not $_.TrimStart().StartsWith('#')) { $envmap[$Matches[1]] = $Matches[2].Trim('"').Trim("'") }
}

function Set-SecretValue([string]$name, [string]$value) {
  $exists = gcloud secrets list --filter="name~$name$" --format="value(name)"
  if (-not $exists) { gcloud secrets create $name --replication-policy=automatic | Out-Null }
  $tmp = New-TemporaryFile
  try {
    [IO.File]::WriteAllText($tmp, $value)                   # no trailing newline
    gcloud secrets versions add $name --data-file=$tmp | Out-Null
  } finally { Remove-Item $tmp -Force }
}

$secrets = @("OPENAI_API_KEY", "GOOGLE_API_KEY", "NVIDIA_API_KEY", "GROQ_API_KEY", "TAVILY_API_KEY")
if (-not $DemoOnly) { $secrets += "JARVIS_OWNER_PASSWORD" }
foreach ($name in $secrets) {
  if (-not $envmap.ContainsKey($name)) { throw "$name not found in .env" }
  Set-SecretValue $name $envmap[$name]
}

# --- session-signing secret: created once, reused on every later deploy
$hasSession = gcloud secrets list --filter="name~JARVIS_SESSION_SECRET$" --format="value(name)"
if (-not $hasSession) {
  $bytes = New-Object byte[] 48
  (New-Object System.Security.Cryptography.RNGCryptoServiceProvider).GetBytes($bytes)
  Set-SecretValue "JARVIS_SESSION_SECRET" ([Convert]::ToBase64String($bytes))
}
$secrets += "JARVIS_SESSION_SECRET"

# --- v3: scheduler secret (created once) and the optional Microsoft app for the Outlook email agent
$hasCron = gcloud secrets list --filter="name~CRON_SECRET$" --format="value(name)"
if (-not $hasCron) {
  $cb = New-Object byte[] 32
  (New-Object System.Security.Cryptography.RNGCryptoServiceProvider).GetBytes($cb)
  Set-SecretValue "CRON_SECRET" ([Convert]::ToBase64String($cb))
}
$secrets += "CRON_SECRET"
# --- v3 auto-apply: password for job-site accounts (only if you put JOB_SITE_PASSWORD in .env; never printed)
if ($envmap.ContainsKey("JOB_SITE_PASSWORD")) {
  Set-SecretValue "JOB_SITE_PASSWORD" $envmap["JOB_SITE_PASSWORD"]
  $secrets += "JOB_SITE_PASSWORD"
}
# --- v3 email agent WITHOUT Azure: Outlook forwards to Gmail; Jarvis reads Gmail (IMAP app password) + Google Calendar
$gmailOn = $envmap.ContainsKey("GMAIL_ADDRESS") -and $envmap.ContainsKey("GMAIL_APP_PASSWORD")
if ($gmailOn) {
  Set-SecretValue "GMAIL_APP_PASSWORD" $envmap["GMAIL_APP_PASSWORD"]
  $secrets += "GMAIL_APP_PASSWORD"
  gcloud services enable calendar-json.googleapis.com | Out-Null
}
# --- Kairo voice ("Hey Kairo"): ElevenLabs speech-to-text + spoken replies (optional; the browser voice is the fallback)
if ($envmap.ContainsKey("ELEVENLABS_API_KEY")) {
  Set-SecretValue "ELEVENLABS_API_KEY" $envmap["ELEVENLABS_API_KEY"]
  $secrets += "ELEVENLABS_API_KEY"
}
$mailOn = $envmap.ContainsKey("MS_CLIENT_ID") -and $envmap.ContainsKey("MS_CLIENT_SECRET")
if ($mailOn) {
  Set-SecretValue "MS_CLIENT_SECRET" $envmap["MS_CLIENT_SECRET"]
  $secrets += "MS_CLIENT_SECRET"
}

# --- owner profile bundle (private files -> one gzip secret, mounted as a file; never in the image). Skipped for -DemoOnly.
$bundle = @()
if (-not $DemoOnly) {
  python scripts/make_owner_bundle.py
  if ($LASTEXITCODE -ne 0) { throw "could not build the owner bundle" }
  $hasBundle = gcloud secrets list --filter="name~JARVIS_V3_OWNER_BUNDLE$" --format="value(name)"
  if (-not $hasBundle) { gcloud secrets create JARVIS_V3_OWNER_BUNDLE --replication-policy=automatic | Out-Null }
  gcloud secrets versions add JARVIS_V3_OWNER_BUNDLE --data-file="private/owner_bundle.json.gz" | Out-Null
  $bundle = @("JARVIS_V3_OWNER_BUNDLE")
}

# --- runtime service account permissions
$num = gcloud projects describe $ProjectId --format="value(projectNumber)"
$sa = "$num-compute@developer.gserviceaccount.com"
foreach ($name in ($secrets + $bundle)) {
  gcloud secrets add-iam-policy-binding $name --member="serviceAccount:$sa" --role="roles/secretmanager.secretAccessor" | Out-Null
}
gcloud projects add-iam-policy-binding $ProjectId --member="serviceAccount:$sa" --role="roles/datastore.user" --condition=None | Out-Null

# --- build + deploy
$ownerUser = if ($envmap.ContainsKey("JARVIS_OWNER_USER")) { $envmap["JARVIS_OWNER_USER"] } else { "yash" }
$openaiModel = if ($envmap.ContainsKey("OPENAI_MODEL")) { $envmap["OPENAI_MODEL"] } else { "gpt-6-luna" }
$fallback = if ($envmap.ContainsKey("LLM_FALLBACK")) { $envmap["LLM_FALLBACK"] } else { "explicit" }
$envvars = "STATE_BACKEND=firestore,FIRESTORE_PROJECT_ID=$ProjectId,GEMINI_MODEL=gemini-3.8-flash," +
           "NVIDIA_MODEL=nvidia/nemotron-3-ultra-550b-a55b,NVIDIA_FAST_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b," +
           "NVIDIA_REVIEW_MODEL=deepseek-ai/deepseek-v4.1-flash,GROQ_PLAN_MODEL=openai/gpt-oss-120b,GROQ_FAST_MODEL=openai/gpt-oss-20b,GROQ_MODEL=openai/gpt-oss-120b," +
           "OPENAI_MODEL=$openaiModel,LLM_FALLBACK=$fallback," +
           $(if ($DemoOnly) { "" } else { "JARVIS_OWNER_USER=$ownerUser,JARVIS_OWNER_BUNDLE=/secrets/owner/bundle.json.gz," }) +
           "JARVIS_OUT_DIR=/tmp/jarvis_out,JARVIS_SEEN_DIR=/tmp,JARVIS_V3=1,JARVIS_OWNER_ONLY=1,MAIL_SYNC_HOURS=3,DAILY_CAP=40,DAILY_RUN_HOUR=6" +
           $(if ($mailOn) { ",MS_CLIENT_ID=" + $envmap["MS_CLIENT_ID"] + ",MS_TENANT=consumers" } else { "" }) +
           $(if ($gmailOn) { ",GMAIL_ADDRESS=" + $envmap["GMAIL_ADDRESS"] + ",GCAL_ID=" + $(if ($envmap.ContainsKey("GCAL_ID")) { $envmap["GCAL_ID"] } else { $envmap["GMAIL_ADDRESS"] }) } else { "" })
$mounts = $secrets | ForEach-Object { "$_=${_}:latest" }
if (-not $DemoOnly) { $mounts += "/secrets/owner/bundle.json.gz=JARVIS_V3_OWNER_BUNDLE:latest" }
$secretvars = $mounts -join ","
gcloud run deploy $Service --source . --region $Region --allow-unauthenticated `
  --memory 4Gi --cpu 2 --concurrency 8 --timeout 300 --min-instances 0 --max-instances 2 --session-affinity --no-cpu-throttling `
  --set-env-vars $envvars --set-secrets $secretvars

Remove-Item "private/owner_bundle.json.gz" -Force -ErrorAction SilentlyContinue
$url = gcloud run services describe $Service --region $Region --format="value(status.url)"
gcloud run services update $Service --region $Region --update-env-vars "PUBLIC_URL=$url" | Out-Null

# --- hourly scheduler tick: 48-hour cleanup of rejected jobs + Outlook check (every 12 h) - runs while you are logged out
$cron = gcloud secrets versions access latest --secret=CRON_SECRET
$job = gcloud scheduler jobs list --location $Region --filter="name~jarvis-v3-tick" --format="value(name)"
if ($job) {
  gcloud scheduler jobs update http jarvis-v3-tick --location $Region --schedule "17 * * * *" --uri "$url/api/cron/tick" `
    --http-method POST --update-headers "X-Cron-Secret=$cron" --attempt-deadline 300s | Out-Null
} else {
  gcloud scheduler jobs create http jarvis-v3-tick --location $Region --schedule "17 * * * *" --uri "$url/api/cron/tick" `
    --http-method POST --headers "X-Cron-Secret=$cron" --attempt-deadline 300s | Out-Null
}
# --- Kairo daily run: every 5 minutes from 6:00 to 8:55 AM Pacific (DST handled by Cloud Scheduler's time zone). The first
#     tick at 6:00 starts the run; the rest keep the server awake and pick the queue up again if a server copy restarts.
$djob = gcloud scheduler jobs list --location $Region --filter="name~kairo-daily-window" --format="value(name)"
if ($djob) {
  gcloud scheduler jobs update http kairo-daily-window --location $Region --schedule "*/5 6-8 * * *" --time-zone "America/Los_Angeles" `
    --uri "$url/api/cron/tick" --http-method POST --update-headers "X-Cron-Secret=$cron" --attempt-deadline 300s | Out-Null
} else {
  gcloud scheduler jobs create http kairo-daily-window --location $Region --schedule "*/5 6-8 * * *" --time-zone "America/Los_Angeles" `
    --uri "$url/api/cron/tick" --http-method POST --headers "X-Cron-Secret=$cron" --attempt-deadline 300s | Out-Null
}
Write-Host "Kairo: $url"
Write-Host "Google Calendar: share your calendar with $sa (Make changes to events)"
