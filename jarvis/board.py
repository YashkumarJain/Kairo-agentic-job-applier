"""Job board + application tracker per account (the Jobs and Applications dashboards).

    jobs          every job the job-search agent found, newest first. `screening` places it on the Jobs board:
                    pending   - eligible by the description screen, job-analysis agent not run yet   (yellow)
                    analyzed  - job-analysis agent ran and found no blocker                         (green)
                    rejected  - the eligibility screen (search or analysis) found a blocker, with quotes (red)
                  Screening is about the job vs. the candidate, never about an employer decision.
    applications  jobs whose tailored resume was built. `status` places it on the Applications board:
                    resume_ready - resume built, nothing submitted
                    incomplete   - the user said they started but did not finish the application   (yellow)
                    applied (+ oa / interview / offer as later stages) - the user CONFIRMED submission (green)
                    rejected     - the user recorded an employer rejection                         (red)
                  Opening the apply link never changes the status; only the user's confirmation does.
    files         the tailored .docx and its score report, kept in the store so downloads survive instance restarts.

STATE_BACKEND=firestore (Cloud Run): jarvis_boards/{account}/{jobs|applications|files}/{key}; otherwise in memory.
The account always comes from the login session on the server, never from the browser."""
from __future__ import annotations

import hashlib
import os
import re
import time

STATUSES = ("resume_ready", "incomplete", "applied", "oa", "interview", "offer", "rejected", "withdrawn")
SCREENING = ("pending", "analyzed", "needs_review", "rejected")
JOB_LIST_FIELDS = ("guard", "key", "company", "title", "family", "location", "posted", "apply_url", "source", "eligibility",
                   "warnings", "findings", "top_keywords", "sponsorship_note", "salary", "found_at", "run_id", "state",
                   "analysis", "application", "screening", "screening_reason", "screening_quote", "analysis_state", "demo",
                   "saved", "rejected_at", "origin", "needs_link", "apply_method", "origin_note",
                   "posted_ts", "posted_ts_source", "posted_precision", "fresh", "fresh_until", "daily_run", "moved_at", "fresh_error")
DESC_MAX = 20000


def job_key(company: str, title: str) -> str:
    n = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()  # noqa: E731
    return hashlib.sha1(f"{n(company)}|{n(title)}".encode()).hexdigest()[:16]


def alt_key(company: str, title: str, url: str | None) -> str:
    """Key for a second, different posting with the same company + title (Meta lists 'Research Scientist Intern -
    Robotics' three times, one per site). The first one keeps the plain key, so existing records and the
    applications that point to them keep working."""
    return job_key(company, f"{title} | {(url or '').split('?')[0].rstrip('/')}")


def _url(r: dict | None) -> str:
    return ((r or {}).get("apply_url") or "").split("?")[0].rstrip("/")


def _place(recs: dict, rec: dict, stored_url) -> None:
    """Puts rec into recs under its plain key, or under alt_key when that key holds a different posting."""
    k = rec["key"]
    other = _url(recs.get(k)) if k in recs else stored_url(k)
    if other and _url(rec) and other != _url(rec):
        rec["key"] = alt_key(rec["company"], rec["title"], rec.get("apply_url"))
    recs[rec["key"]] = rec


def _guarded(desc: str | None) -> tuple[str, list]:
    """Kairo guard at the storage boundary: no agent can read a posting before instruction-like text is removed."""
    try:
        from jarvis.v3 import guard
        return guard.clean((desc or "")[:DESC_MAX])
    except Exception:  # noqa: BLE001
        return (desc or "")[:DESC_MAX], []


def clean_job(j: dict, run_id: str, now: float, screening: str = "pending") -> dict:
    desc, hits = _guarded(j.get("description"))
    return {"guard": [h["kind"] for h in hits][:10] or None,"key": job_key(j.get("company", ""), j.get("title", "")), "company": j.get("company") or "", "title": j.get("title") or "",
            "family": j.get("family"), "location": j.get("location"), "posted": j.get("posted"),
            "apply_url": j.get("apply_url") or j.get("url"), "source": j.get("source"),
            "eligibility": j.get("eligibility") or "eligible", "warnings": list(j.get("warnings") or [])[:10],
            "findings": [{"rule": f.get("rule"), "quote": (f.get("quote") or "")[:240]} for f in (j.get("findings") or [])][:8],
            "top_keywords": list(j.get("top_keywords") or [])[:12], "sponsorship_note": j.get("sponsorship_note"),
            "salary": j.get("salary"), "description": desc,
            "found_at": now, "run_id": run_id, "state": "new", "analysis": None, "application": None,
            "screening": screening, "screening_reason": _reason(j) if screening == "rejected" else None, "demo": bool(j.get("demo")),
            # v3: where the job came from (search | upload | email), when it was rejected (48 h auto-delete) and
            # whether the user saved it (never deleted)
            "origin": j.get("origin") or "search", "rejected_at": now if screening == "rejected" else None, "saved": False,
            "needs_link": bool(j.get("needs_link")), "apply_method": j.get("apply_method"), "origin_note": j.get("origin_note"),
            # Kairo 24-Hour Jobs: the verified posting time (UTC ISO), how precise it is and who said so
            "posted_ts": j.get("posted_ts"), "posted_ts_source": j.get("posted_ts_source"),
            "posted_precision": j.get("posted_precision"), "fresh": bool(j.get("fresh")), "fresh_until": j.get("fresh_until"),
            "daily_run": j.get("daily_run")}


def _reason(j: dict) -> str:
    f = next((f for f in (j.get("findings") or []) if f.get("severity", "block") == "block" or f.get("rule")), None)
    return (f.get("rule") or "eligibility blocker").replace("_", " ") if f else "eligibility blocker"


_KEEP = ("state", "found_at", "analysis", "application", "screening", "screening_reason", "screening_quote", "analysis_state",
         "saved", "rejected_at", "origin", "needs_link", "apply_method", "origin_note",
         "posted_ts", "posted_ts_source", "posted_precision", "fresh", "fresh_until", "daily_run", "moved_at")      # the user's progress survives a re-run of the search


def _merge(rec: dict, old: dict, screening: str) -> None:
    """Keeps the user's progress from the stored record. A rejection from a new screen replaces the old screening, and a
    description read earlier is kept when this search could not read the page again."""
    keep_screen = bool(old.get("saved"))          # a saved job keeps its column even if a new screen rejects it
    rec.update({k: old.get(k) for k in _KEEP if old.get(k) is not None
                and not (k.startswith("screening") and screening == "rejected" and not keep_screen)})
    if not rec.get("description") and old.get("description"):
        rec["description"] = old["description"]
        rec["warnings"] = [w for w in rec.get("warnings") or [] if w != "requirements_not_read"]


class MemoryBoard:
    backend = "memory"

    def __init__(self):
        self.d: dict[tuple, dict] = {}

    def has_account(self, account: str) -> bool:
        return any(k[0] == account for k in self.d)

    def drop_account(self, account: str) -> None:
        for k in [k for k in self.d if k[0] == account]:
            del self.d[k]

    def _col(self, account: str, col: str) -> dict:
        return self.d.setdefault((account, col), {})

    def save_jobs(self, account: str, jobs: list[dict], run_id: str, screening: str = "pending") -> int:
        now, col, new = time.time(), self._col(account, "jobs"), 0
        gone = self._col(account, "deleted")              # auto-deleted rejected jobs never come back
        jobs = [j for j in jobs if job_key(j.get("company", ""), j.get("title", "")) not in gone]
        recs: dict = {}
        for j in jobs:
            _place(recs, clean_job(j, run_id, now, screening), lambda k: _url(col.get(k)))
        for rec in recs.values():
            old = col.get(rec["key"])
            if old:
                _merge(rec, old, screening)
            else:
                new += 1
            col[rec["key"]] = rec
        return new

    def clear_account(self, account: str) -> dict:
        n = {c: len(self._col(account, c)) for c in ("jobs", "applications", "files")}
        self.drop_account(account)
        return n

    def demo_accounts(self) -> list[str]:
        return sorted({k[0] for k in self.d})

    def descriptions(self, account: str, jobs: list[dict]) -> dict:
        """{apply_url: description} for jobs already on this board with a description (pages read on earlier searches)."""
        col, out = self._col(account, "jobs"), {}
        for j in jobs:
            url = j.get("apply_url") or j.get("url")
            for k in (job_key(j.get("company", ""), j.get("title", "")), alt_key(j.get("company", ""), j.get("title", ""), url)):
                r = col.get(k)
                if url and r and r.get("description") and _url(r) == _url({"apply_url": url}):
                    out[url] = r["description"]
                    break
        return out

    def list_jobs(self, account: str, limit: int = 500) -> list[dict]:
        rows = [{k: v.get(k) for k in JOB_LIST_FIELDS} for v in self._col(account, "jobs").values()]
        return sorted(rows, key=lambda r: -(r.get("found_at") or 0))[:limit]

    def get_job(self, account: str, key: str) -> dict | None:
        return self._col(account, "jobs").get(key)

    def update_job(self, account: str, key: str, fields: dict) -> None:
        if fields.get("description"):
            fields = {**fields}
            fields["description"], hits = _guarded(fields["description"])
            if hits:
                fields["guard"] = [h["kind"] for h in hits][:10]
        j = self._col(account, "jobs").get(key)
        if j:
            j.update(fields)

    def save_application(self, account: str, app: dict) -> None:
        self._col(account, "applications")[app["key"]] = app

    def list_applications(self, account: str) -> list[dict]:
        return sorted(self._col(account, "applications").values(), key=lambda a: -(a.get("updated") or 0))

    def get_application(self, account: str, key: str) -> dict | None:
        return self._col(account, "applications").get(key)

    def update_application(self, account: str, key: str, fields: dict) -> dict | None:
        a = self._col(account, "applications").get(key)
        if a:
            a.update(fields)
        return a

    # generic small collections (v3: deleted job keys, mail state, email events)
    def doc_get(self, account: str, col: str, key: str) -> dict | None:
        return self._col(account, col).get(key)

    def doc_set(self, account: str, col: str, key: str, data: dict) -> None:
        self._col(account, col)[key] = dict(data)

    def doc_list(self, account: str, col: str) -> list[dict]:
        return list(self._col(account, col).values())

    def delete_jobs(self, account: str, keys: list[str]) -> int:
        col = self._col(account, "jobs")
        return sum(1 for k in keys if col.pop(k, None) is not None)

    def delete_applications(self, account: str, keys: list[str]) -> int:
        """v3 'Undo Build all': removes the application cards and their resume / report files."""
        apps, files = self._col(account, "applications"), self._col(account, "files")
        n = 0
        for k in keys:
            n += apps.pop(k, None) is not None
            for kind in ("resume", "report"):
                files.pop(f"{k}_{kind}", None)
        return n

    def save_file(self, account: str, key: str, kind: str, name: str, data: bytes) -> None:
        self._col(account, "files")[f"{key}_{kind}"] = {"name": name, "data": data}

    def get_file(self, account: str, key: str, kind: str) -> dict | None:
        return self._col(account, "files").get(f"{key}_{kind}")


class FirestoreBoard(MemoryBoard):
    backend = "firestore"

    def __init__(self, project: str | None = None):
        from google.cloud import firestore
        self.db = firestore.Client(project=project or os.environ.get("FIRESTORE_PROJECT_ID") or None)
        self.root = os.environ.get("FIRESTORE_BOARD_COLLECTION", "jarvis_boards")

    def _c(self, account: str, col: str):
        return self.db.collection(self.root).document(account).collection(col)

    def save_jobs(self, account: str, jobs: list[dict], run_id: str, screening: str = "pending") -> int:
        now, col = time.time(), self._c(account, "jobs")
        fields = list(_KEEP) + ["description", "apply_url"]
        cleaned = [clean_job(j, run_id, now, screening) for j in jobs]
        if cleaned:                                       # auto-deleted rejected jobs never come back
            dref = self._c(account, "deleted")
            gone = {d.id for d in self.db.get_all([dref.document(k) for k in {r["key"] for r in cleaned}]) if d.exists}
            cleaned = [r for r in cleaned if r["key"] not in gone]
        if not cleaned:
            return 0
        base = {d.id: d.to_dict() for d in self.db.get_all([col.document(k) for k in {r["key"] for r in cleaned}],
                                                            field_paths=fields) if d.exists}
        recs: dict = {}
        for r in cleaned:
            _place(recs, r, lambda k: _url(base.get(k)))
        extra = [k for k in recs if k not in base]
        old = dict(base)
        if extra:
            old.update({d.id: d.to_dict() for d in self.db.get_all([col.document(k) for k in extra], field_paths=fields) if d.exists})
        keys, new = list(recs), 0
        for i in range(0, len(keys), 400):           # a Firestore batch holds at most 500 writes
            b = self.db.batch()
            for k in keys[i:i + 400]:
                r = recs[k]
                if k in old:
                    _merge(r, old[k], screening)
                else:
                    new += 1
                b.set(col.document(k), r)
            b.commit()
        return new

    def clear_account(self, account: str) -> dict:
        """Deletes every job, application and file of one account (batched, 400 per commit)."""
        n = {}
        for c in ("jobs", "applications", "files"):
            refs, n[c] = [d.reference for d in self._c(account, c).select([]).stream()], 0
            for i in range(0, len(refs), 400):
                b = self.db.batch()
                for r in refs[i:i + 400]:
                    b.delete(r)
                b.commit()
            n[c] = len(refs)
        self.db.collection(self.root).document(account).delete()
        return n

    def demo_accounts(self) -> list[str]:
        """Demo visitor sandboxes ('demo-<visitor id>'). Their parent documents may not exist, so list_documents is used."""
        return [d.id for d in self.db.collection(self.root).list_documents() if d.id.startswith("demo-")]

    def descriptions(self, account: str, jobs: list[dict]) -> dict:
        col, keys = self._c(account, "jobs"), {}            # key -> {canonical url: url as given}
        for j in jobs:
            url = j.get("apply_url") or j.get("url")
            if url:
                for k in (job_key(j.get("company", ""), j.get("title", "")), alt_key(j.get("company", ""), j.get("title", ""), url)):
                    keys.setdefault(k, {})[_url({"apply_url": url})] = url
        if not keys:
            return {}
        out = {}
        for d in self.db.get_all([col.document(k) for k in keys], field_paths=["description", "apply_url"]):
            r = (d.to_dict() or {}) if d.exists else {}
            given = keys.get(d.id, {}).get(_url(r))
            if r.get("description") and given:
                out[given] = r["description"]
        return out

    def list_jobs(self, account: str, limit: int = 500) -> list[dict]:
        q = self._c(account, "jobs").select(list(JOB_LIST_FIELDS)).order_by("found_at", direction="DESCENDING").limit(limit)
        return [d.to_dict() for d in q.stream()]

    def get_job(self, account: str, key: str) -> dict | None:
        d = self._c(account, "jobs").document(key).get()
        return d.to_dict() if d.exists else None

    def update_job(self, account: str, key: str, fields: dict) -> None:
        if fields.get("description"):
            fields = {**fields}
            fields["description"], hits = _guarded(fields["description"])
            if hits:
                fields["guard"] = [h["kind"] for h in hits][:10]
        ref = self._c(account, "jobs").document(key)
        if ref.get(field_paths=["key"]).exists:
            ref.update(fields)

    def save_application(self, account: str, app: dict) -> None:
        self._c(account, "applications").document(app["key"]).set(app)

    def list_applications(self, account: str) -> list[dict]:
        q = self._c(account, "applications").order_by("updated", direction="DESCENDING").limit(500)
        return [d.to_dict() for d in q.stream()]

    def get_application(self, account: str, key: str) -> dict | None:
        d = self._c(account, "applications").document(key).get()
        return d.to_dict() if d.exists else None

    def update_application(self, account: str, key: str, fields: dict) -> dict | None:
        ref = self._c(account, "applications").document(key)
        if not ref.get(field_paths=["key"]).exists:
            return None
        ref.update(fields)
        return ref.get().to_dict()

    def doc_get(self, account: str, col: str, key: str) -> dict | None:
        d = self._c(account, col).document(key).get()
        return d.to_dict() if d.exists else None

    def doc_set(self, account: str, col: str, key: str, data: dict) -> None:
        self._c(account, col).document(key).set(data)

    def doc_list(self, account: str, col: str) -> list[dict]:
        return [d.to_dict() for d in self._c(account, col).limit(2000).stream()]

    def delete_jobs(self, account: str, keys: list[str]) -> int:
        col = self._c(account, "jobs")
        for i in range(0, len(keys), 400):
            b = self.db.batch()
            for k in keys[i:i + 400]:
                b.delete(col.document(k))
            b.commit()
        return len(keys)

    def delete_applications(self, account: str, keys: list[str]) -> int:
        apps, files = self._c(account, "applications"), self._c(account, "files")
        for i in range(0, len(keys), 100):
            b = self.db.batch()
            for k in keys[i:i + 100]:
                b.delete(apps.document(k))
                b.delete(files.document(f"{k}_resume"))
                b.delete(files.document(f"{k}_report"))
            b.commit()
        return len(keys)

    def save_file(self, account: str, key: str, kind: str, name: str, data: bytes) -> None:
        self._c(account, "files").document(f"{key}_{kind}").set({"name": name, "data": data})

    def get_file(self, account: str, key: str, kind: str) -> dict | None:
        d = self._c(account, "files").document(f"{key}_{kind}").get()
        return d.to_dict() if d.exists else None


def make_board():
    if os.environ.get("STATE_BACKEND", "memory") == "firestore":
        try:
            return FirestoreBoard()
        except Exception as e:      # a Firestore problem must not take the app down; reported in /health
            b = MemoryBoard()
            b.error = f"firestore unavailable: {type(e).__name__}"
            return b
    return MemoryBoard()
