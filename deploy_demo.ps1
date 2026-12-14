# Kairo DEMO deployment for the CSCI 599 Assignment 4 capstone (2026-11-25). Run from the jarvis-v3 folder in PowerShell:
#   ./deploy_demo.ps1
# A SECOND Cloud Run service ("kairo-demo") running the same code as your real Kairo, signed in as a fictional candidate
# (Yash Demo, corpus/demo_bundle/). Every agent is real: job search, analysis, resume builder, supervisor, auto-apply,
# 24-Hour Jobs, email tracking, guardrails, Chrome extension. Real employers are never submitted to from the demo: the
# bot and the extension fill real forms and stop before Submit; the built-in practice employer site (/practice) accepts
# real submissions, emails a confirmation to the demo Gmail, and its recruiter console sends interview/rejection emails.
#
# Kept apart from your real Kairo (jarvis-v3): its own Firestore collections (kairo_demo_*), login, session secret,
# scheduler secret, profile bundle and Gmail secret. Shared: the 5 API key secrets (same values) and the project.
#
# Needs in .env (values are never printed):
#   OPENAI_API_KEY, GOOGLE_API_KEY, NVIDIA_API_KEY, GROQ_API_KEY, TAVILY_API_KEY   (already there)
#   DEMO_PASSWORD            - the password graders sign in with (username: demo)
#   DEMO_GMAIL_ADDRESS       - a Gmail made for the demo (Yash Demo applies with it; the email agent reads it)
#   DEMO_GMAIL_APP_PASSWORD  - a Gmail app password for that test account (Google Account > Security > App passwords)
param(
  [string]$ProjectId = "jarvis-internship-yash-2026",
  [string]$Region = "us-west1",
  [string]$Service = "kairo-demo"
)
$ErrorActionPreference = "Stop"

if (-not (Test-Path "chroma_index")) { throw "chroma_index/ is missing - build it first (python -m jarvis.rag.store)" }
if (-not (Test-Path ".env")) { throw ".env is missing" }
if (-not (Test-Path "corpus/demo_bundle/profile.json")) { throw "corpus/demo_bundle/profile.json is missing" }

gcloud config set project $ProjectId | Out-Null

$envmap = @{}
Get-Content .env | ForEach-Object {
  if ($_ -match '^\s*([A-Z_]+)\s*=\s*(.+?)\s*$' -and -not $_.TrimStart().StartsWith('#')) { $envmap[$Matches[1]] = $Matches[2].Trim('"').Trim("'") }
}
foreach ($k in @("OPENAI_API_KEY", "GOOGLE_API_KEY", "NVIDIA_API_KEY", "GROQ_API_KEY", "TAVILY_API_KEY", "DEMO_PASSWORD", "DEMO_GMAIL_ADDRESS", "DEMO_GMAIL_APP_PASSWORD")) {
  if (-not $envmap.ContainsKey($k)) { throw "$k not found in .env" }
}

function Set-SecretValue([string]$name, [string]$value) {
  $exists = gcloud secrets list --filter="name~$name$" --format="value(name)"
  if (-not $exists) { gcloud secrets create $name --replication-policy=automatic | Out-Null }
  $tmp = New-TemporaryFile
  try {
    [IO.File]::WriteAllText($tmp, $value)
    gcloud secrets versions add $name --data-file=$tmp | Out-Null
  } finally { Remove-Item $tmp -Force }
}
function New-RandomSecret([string]$name, [int]$n) {
  $has = gcloud secrets list --filter="name~$name$" --format="value(name)"
  if (-not $has) {
    $b = New-Object byte[] $n
    (New-Object System.Security.Cryptography.RNGCryptoServiceProvider).GetBytes($b)
    Set-SecretValue $name ([Convert]::ToBase64String($b))
  }
}

# --- shared API keys (same secret names as your real Kairo; refreshed from .env)
$shared = @("OPENAI_API_KEY", "GOOGLE_API_KEY", "NVIDIA_API_KEY", "GROQ_API_KEY", "TAVILY_API_KEY")
foreach ($name in $shared) { Set-SecretValue $name $envmap[$name] }

# --- demo-only secrets (never shared with the real app)
Set-SecretValue "KAIRO_DEMO_PASSWORD" $envmap["DEMO_PASSWORD"]
Set-SecretValue "KAIRO_DEMO_GMAIL_APP_PASSWORD" $envmap["DEMO_GMAIL_APP_PASSWORD"]
New-RandomSecret "KAIRO_DEMO_SESSION_SECRET" 48
New-RandomSecret "KAIRO_DEMO_CRON_SECRET" 32

# --- Yash Demo bundle (fictional; the demo Gmail is filled in here, not stored in the repo)
python scripts/make_owner_bundle.py --src corpus/demo_bundle --out private/demo_bundle.json.gz --email $envmap["DEMO_GMAIL_ADDRESS"]
if ($LASTEXITCODE -ne 0) { throw "could not build the demo bundle" }
$hasBundle = gcloud secrets list --filter="name~KAIRO_DEMO_BUNDLE$" --format="value(name)"
if (-not $hasBundle) { gcloud secrets create KAIRO_DEMO_BUNDLE --replication-policy=automatic | Out-Null }
gcloud secrets versions add KAIRO_DEMO_BUNDLE --data-file="private/demo_bundle.json.gz" | Out-Null
Remove-Item "private/demo_bundle.json.gz" -Force -ErrorAction SilentlyContinue

# --- runtime service account access
$num = gcloud projects describe $ProjectId --format="value(projectNumber)"
$sa = "$num-compute@developer.gserviceaccount.com"
foreach ($name in ($shared + @("KAIRO_DEMO_PASSWORD", "KAIRO_DEMO_GMAIL_APP_PASSWORD", "KAIRO_DEMO_SESSION_SECRET", "KAIRO_DEMO_CRON_SECRET", "KAIRO_DEMO_BUNDLE"))) {
  gcloud secrets add-iam-policy-binding $name --member="serviceAccount:$sa" --role="roles/secretmanager.secretAccessor" | Out-Null
}

# --- build + deploy
$openaiModel = if ($envmap.ContainsKey("OPENAI_MODEL")) { $envmap["OPENAI_MODEL"] } else { "gpt-6-luna" }
$gmail = $envmap["DEMO_GMAIL_ADDRESS"]
$envvars = "STATE_BACKEND=firestore,FIRESTORE_PROJECT_ID=$ProjectId,FIRESTORE_BOARD_COLLECTION=kairo_demo_boards,FIRESTORE_COLLECTION=kairo_demo_threads," +
           "GEMINI_MODEL=gemini-3.8-flash,NVIDIA_MODEL=nvidia/nemotron-3-ultra-550b-a55b,NVIDIA_FAST_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b," +
           "NVIDIA_REVIEW_MODEL=deepseek-ai/deepseek-v4.1-flash,GROQ_PLAN_MODEL=openai/gpt-oss-120b,GROQ_FAST_MODEL=openai/gpt-oss-20b,GROQ_MODEL=openai/gpt-oss-120b," +
           "OPENAI_MODEL=$openaiModel,LLM_FALLBACK=explicit,JARVIS_OWNER_USER=demo,JARVIS_OWNER_BUNDLE=/secrets/owner/bundle.json.gz," +
           "JARVIS_OUT_DIR=/tmp/jarvis_out,JARVIS_SEEN_DIR=/tmp,JARVIS_V3=1,JARVIS_OWNER_ONLY=1,KAIRO_DEMO=1,MAIL_SYNC_HOURS=12,DAILY_CAP=5,DAILY_RUN_HOUR=6," +
           "GMAIL_ADDRESS=$gmail,GCAL_ID=$gmail"
$mounts = @($shared | ForEach-Object { "$_=${_}:latest" })
$mounts += @("JARVIS_OWNER_PASSWORD=KAIRO_DEMO_PASSWORD:latest", "GMAIL_APP_PASSWORD=KAIRO_DEMO_GMAIL_APP_PASSWORD:latest",
             "JARVIS_SESSION_SECRET=KAIRO_DEMO_SESSION_SECRET:latest", "CRON_SECRET=KAIRO_DEMO_CRON_SECRET:latest",
             "/secrets/owner/bundle.json.gz=KAIRO_DEMO_BUNDLE:latest")
gcloud run deploy $Service --source . --region $Region --allow-unauthenticated `
  --memory 4Gi --cpu 2 --concurrency 8 --timeout 300 --min-instances 0 --max-instances 1 --session-affinity --no-cpu-throttling `
  --set-env-vars $envvars --set-secrets ($mounts -join ",")

$url = gcloud run services describe $Service --region $Region --format="value(status.url)"
gcloud run services update $Service --region $Region --update-env-vars "PUBLIC_URL=$url" | Out-Null

# --- one light scheduler tick every 12 hours (email check + cleanup). No automatic 6 AM daily run in the demo, to save
#     credits: graders press "Run now" on 24-Hour Jobs.
$cron = gcloud secrets versions access latest --secret=KAIRO_DEMO_CRON_SECRET
$job = gcloud scheduler jobs list --location $Region --filter="name~kairo-demo-tick" --format="value(name)"
if ($job) {
  gcloud scheduler jobs update http kairo-demo-tick --location $Region --schedule "23 */12 * * *" --uri "$url/api/cron/tick" `
    --http-method POST --update-headers "X-Cron-Secret=$cron" --attempt-deadline 300s | Out-Null
} else {
  gcloud scheduler jobs create http kairo-demo-tick --location $Region --schedule "23 */12 * * *" --uri "$url/api/cron/tick" `
    --http-method POST --headers "X-Cron-Secret=$cron" --attempt-deadline 300s | Out-Null
}
Write-Host ""
Write-Host "Kairo demo: $url   (sign in: demo / the DEMO_PASSWORD from .env)"
Write-Host "Practice employer site: $url/practice"
