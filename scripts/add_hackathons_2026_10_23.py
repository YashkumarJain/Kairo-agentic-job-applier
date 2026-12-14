"""One-off, idempotent: add the hackathons from the user's Devpost profile (devpost.com/ysjain/challenges, read 2026-10-23)
to private/profile.json. Only what the user stated or Devpost shows; unconfirmed submissions stay internal_only."""
import json
import sys
from pathlib import Path

p = Path(sys.argv[1] if len(sys.argv) > 1 else "private/profile.json")
d = json.loads(p.read_text(encoding="utf-8"))
rec = d.setdefault("recognition", [])
have = {r.get("id") for r in rec}
new = [
    {"id": "hack.nvidia", "type": "hackathon", "status": "in_progress", "visibility": "resume_ok", "verification": "user_chat",
     "name": "Nebius x NVIDIA Global AI Hackathon", "text": "Nebius x NVIDIA Global AI Hackathon (2026, in progress)",
     "date": "2026-10", "note": "user: submitting by 2026-10-28 (Devpost deadline Oct 30). Change text to the result once submitted."},
    {"id": "hack.amazon", "type": "hackathon", "status": "unconfirmed", "visibility": "internal_only", "verification": "devpost",
     "name": "Build, Ship, Shape: Amazon Developer Hackathon", "text": "Build, Ship, Shape: Amazon Developer Hackathon (2026)",
     "note": "listed on Devpost (winners TBD); confirm with the user what was submitted before showing on resumes"},
    {"id": "hack.meta_vr", "type": "hackathon", "status": "in_progress", "visibility": "internal_only", "verification": "devpost",
     "name": "Meta VR Start Developer Competition 2026", "text": "Meta VR Start Developer Competition 2026", "note": "draft, deadline Nov 18 2026"},
    {"id": "hack.specs_ar", "type": "hackathon", "status": "registered", "visibility": "internal_only", "verification": "devpost",
     "name": "Learn AR with SPECS", "text": "Learn AR with SPECS (2026)", "note": "joined on Devpost, deadline Nov 9 2026"},
]
for r in new:
    if r["id"] not in have:
        rec.append(r)
for r in rec:   # the two hackathons with submitted projects become resume-visible hackathon lines
    if r.get("id") == "award.shipaton":
        r.update({"type": "hackathon", "visibility": "resume_ok", "text": "RevenueCat Shipaton 2026 (WealthPilot)"})
    if r.get("id") == "award.origin":
        r.setdefault("event", "Origin Weekend Fall 2026 (x Replit), Los Angeles, Sep 2026")
p.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
print("hackathons:", [r["id"] for r in rec if r.get("type") in ("hackathon", "award")])
