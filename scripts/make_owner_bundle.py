"""Pack the owner's files into one gzip bundle for Secret Manager (used by deploy_v3.ps1 and deploy_demo.ps1).
Output: private/owner_bundle.json.gz by default (private/ is never uploaded). Prints sizes only, never content.

  python scripts/make_owner_bundle.py                                   # your real profile (private/)
  python scripts/make_owner_bundle.py --src corpus/demo_bundle --out private/demo_bundle.json.gz --email you+demo@gmail.com
      # the Kairo demo deployment: fictional Yash Demo; --email sets the address the demo applies with (the demo Gmail)"""
import argparse
import gzip
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser()
ap.add_argument("--src", default="private")
ap.add_argument("--out", default="private/owner_bundle.json.gz")
ap.add_argument("--email", default=None, help="demo only: the email address applications and resumes use")
args = ap.parse_args()

P = ROOT / args.src
bundle = {}
for key, name in (("profile", "profile.json"), ("skill_evidence", "skill_evidence.json"),
                  ("role_variants", "role_variants.json"), ("style_guide", "style_guide.json"), ("apply_answers", "apply_answers.json")):
    f = P / name
    if f.exists():
        bundle[key] = json.loads(f.read_text(encoding="utf-8"))
if "profile" not in bundle or "eligibility_profile" not in bundle["profile"]:
    raise SystemExit(f"{args.src}/profile.json (with eligibility_profile) is required")
if args.email:
    c = bundle["profile"].setdefault("contact", {})
    c["email"] = c["resume_email"] = args.email
    if "application_email" in c:
        c["application_email"] = args.email
    if "apply_answers" in bundle:
        bundle["apply_answers"]["application_email"] = args.email
    if "style_guide" in bundle:
        bundle["style_guide"] = json.loads(json.dumps(bundle["style_guide"]).replace("yash.demo@example.com", args.email))
raw = gzip.compress(json.dumps(bundle, separators=(",", ":")).encode("utf-8"), 9)
if len(raw) > 60_000:
    raise SystemExit(f"bundle is {len(raw)} bytes; Secret Manager allows 64 KiB")
out = ROOT / args.out
out.parent.mkdir(parents=True, exist_ok=True)
out.write_bytes(raw)
print(f"{args.out} written: {len(raw)} bytes, parts: {sorted(bundle)}")
