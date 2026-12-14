"""Two accounts: 'owner' (the real candidate) and 'demo' (synthetic candidate for graders / visitors).

Data per account
  demo  : corpus/demo_profile.json (synthetic, ships in the image)
  owner : private/ files on the user's computer; on Cloud Run a gzip bundle from Secret Manager mounted as a file
          (JARVIS_OWNER_BUNDLE, built by scripts/make_owner_bundle.py). Never in the image, never in git.
Login
  Passwords live only in .env locally and Secret Manager on Cloud Run (JARVIS_OWNER_PASSWORD, JARVIS_DEMO_PASSWORD);
  they are compared in constant time and never logged. Sessions are HMAC-signed cookies (JARVIS_SESSION_SECRET).
  With no JARVIS_SESSION_SECRET set (local development) login is off and the app runs as 'owner' when private/ exists.
MCP
  Tools that use account data take `account` + `account_key`; the key is an HMAC only the server knows, so a public
  MCP client can use the demo account but never the owner's data."""
from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import os
import time
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS = ("owner", "demo")
SESSION_DAYS = 7


def _secret() -> bytes:
    return (os.environ.get("JARVIS_SESSION_SECRET") or "").encode()


def auth_enabled() -> bool:
    return bool(_secret())


def on_cloud_run() -> bool:
    return bool(os.environ.get("K_SERVICE"))


def dev_bypass() -> bool:
    """Single-user local development without sign-in. Must be switched on explicitly (JARVIS_DEV_NO_AUTH=1) and is never
    available on Cloud Run (review finding 14: a missing session secret used to fail OPEN into owner mode)."""
    return os.environ.get("JARVIS_DEV_NO_AUTH") == "1" and not on_cloud_run()


def check_startup() -> None:
    """Refuse to start on Cloud Run without a session secret: auth must fail closed in production."""
    if on_cloud_run() and not auth_enabled():
        raise RuntimeError("JARVIS_SESSION_SECRET is not set: refusing to start on Cloud Run without authentication")


def default_account() -> str:
    """Account used when login is off: the owner only under the explicit local dev bypass, otherwise the demo."""
    return "owner" if dev_bypass() and (ROOT / "private/profile.json").exists() else "demo"


# ------------------------------------------------------------------ passwords and sessions
def check_password(account: str, password: str) -> bool:
    want = os.environ.get({"owner": "JARVIS_OWNER_PASSWORD", "demo": "JARVIS_DEMO_PASSWORD"}.get(account, ""), "")
    return bool(want) and hmac.compare_digest(want.encode(), (password or "").encode())


def username_to_account(username: str) -> str | None:
    u = (username or "").strip().lower()
    owner = (os.environ.get("JARVIS_OWNER_USER") or "yash").lower()
    return "owner" if u == owner else "demo" if u == (os.environ.get("JARVIS_DEMO_USER") or "demo").lower() else None


def make_session(account: str) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"a": account, "exp": int(time.time()) + SESSION_DAYS * 86400}).encode()).decode()
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def read_session(token: str | None) -> str | None:
    if not token or "." not in token or not auth_enabled():
        return None
    body, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig, hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()):
        return None
    try:
        d = json.loads(base64.urlsafe_b64decode(body.encode()))
    except ValueError:
        return None
    return d.get("a") if d.get("a") in ACCOUNTS and d.get("exp", 0) > time.time() else None


def account_key(account: str) -> str:
    """Server-side proof that a tool call comes from a logged-in session of this account."""
    if not auth_enabled():
        return "local" if dev_bypass() else ""
    return hmac.new(_secret(), f"mcp:{account}".encode(), hashlib.sha256).hexdigest()


def verify_account(account: str | None, key: str | None) -> str:
    """Account a tool call may use: 'owner' only with the right key; everything else is 'demo'."""
    if account == "owner" and auth_enabled() and key and hmac.compare_digest(key, account_key("owner")):
        return "owner"
    if account == "owner" and not auth_enabled() and dev_bypass() and key == "local":
        return "owner"
    return "demo"


# ------------------------------------------------------------------ data per account
@lru_cache(maxsize=1)
def _owner_bundle() -> dict:
    """{'profile', 'skill_evidence', 'role_variants', 'style_guide'} from private/ or the mounted Secret Manager file."""
    p = os.environ.get("JARVIS_OWNER_BUNDLE")
    if p and Path(p).exists():
        raw = Path(p).read_bytes()
        try:
            raw = gzip.decompress(raw)
        except OSError:
            pass
        return json.loads(raw.decode("utf-8"))
    out = {}
    for key, name in (("profile", "profile.json"), ("skill_evidence", "skill_evidence.json"),
                      ("role_variants", "role_variants.json"), ("style_guide", "style_guide.json"), ("apply_answers", "apply_answers.json")):
        f = ROOT / "private" / name
        if f.exists():
            out[key] = json.loads(f.read_text(encoding="utf-8"))
    return out


def data(account: str) -> dict:
    """{'profile', 'evidence', 'variants', 'style'} for an account (owner falls back to demo if its data is missing)."""
    if account == "owner":
        b = _owner_bundle()
        if b.get("profile"):
            return {"profile": b["profile"], "evidence": (b.get("skill_evidence") or {}).get("evidence"),
                    "variants": (b.get("role_variants") or {}).get("variants", {}), "style": b.get("style_guide"),
                    "apply_answers": b.get("apply_answers") or {}}
    demo = json.loads((ROOT / "corpus/demo_profile.json").read_text(encoding="utf-8"))
    return {"profile": demo, "evidence": None, "variants": {}, "style": None}


def out_dir(account: str) -> Path:
    base = Path(os.environ.get("JARVIS_OUT_DIR") or (ROOT / "private/applications" if (ROOT / "private").exists() else "/tmp/jarvis_out"))
    return base / account


def seen_path(account: str) -> Path:
    base = os.environ.get("JARVIS_SEEN_DIR") or (str(ROOT / "private") if (ROOT / "private").exists() else "/tmp")
    return Path(base) / f"seen_jobs_{account}.json"
