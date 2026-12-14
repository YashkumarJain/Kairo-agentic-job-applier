"""Email agent on Gmail (Kairo, 2026-11-04: Outlook dropped). Reads the owner's Gmail (owner@example.com) over
IMAP, read-only, with an app password, and writes interview/deadline events to Google Calendar with the Cloud Run service
account (the calendar is shared with it).

Env: GMAIL_ADDRESS, GMAIL_APP_PASSWORD (secret), GCAL_ID (the calendar id - usually the Gmail address).
Every incoming email (all folders except Sent, Drafts, Spam and Trash) is a candidate; mail the owner sent is skipped.
Copies forwarded from the old Outlook address (applications@example.com) are read too, so replies to applications
sent before the switch still move their cards. Same interface as mail.Graph: me(), messages_since(), add_event(),
delete_event()."""
from __future__ import annotations

import email
import email.utils
import imaplib
import os
import re
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header

OLD_OUTLOOK = "applications@example.com"


def mailbox() -> str:
    return (os.environ.get("GMAIL_ADDRESS") or "owner@example.com").lower()


MAILBOX = mailbox()
TZ = "America/Los_Angeles"


def configured() -> bool:
    return bool(os.environ.get("GMAIL_ADDRESS") and os.environ.get("GMAIL_APP_PASSWORD"))


def _hdr(v) -> str:
    try:
        return str(make_header(decode_header(v or "")))
    except Exception:  # noqa: BLE001
        return v or ""


def _body(msg) -> tuple[str, str]:
    """(content, 'text'|'html') - plain text preferred."""
    plain, htm = None, None
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        if part.get_content_maintype() == "multipart" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            data = part.get_payload(decode=True) or b""
            txt = data.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        if part.get_content_type() == "text/plain" and plain is None:
            plain = txt
        elif part.get_content_type() == "text/html" and htm is None:
            htm = txt
    return (plain, "text") if plain else ((htm or ""), "html")


def to_graph_shape(raw: bytes, me: str | None = None) -> dict | None:
    """RFC822 bytes -> the Graph-like dict the email agent understands; None for mail the owner sent."""
    msg = email.message_from_bytes(raw)
    me = (me or mailbox()).lower()
    subj = _hdr(msg.get("Subject", ""))
    body, kind = _body(msg)
    forwarded_inline = bool(re.match(r"^\s*(fw|fwd)\s*:", subj, re.I) and re.search(r"\bFrom:\s", body))
    frm = email.utils.parseaddr(_hdr(msg.get("From", "")))[1].lower()
    practice = os.environ.get("KAIRO_DEMO") == "1" and msg.get("X-Kairo-Practice") == "1"   # demo practice employer emails
    if frm in (me, OLD_OUTLOOK) and not forwarded_inline and not practice:
        return None                                       # your own sent mail is not an employer update
    name, addr = email.utils.parseaddr(_hdr(msg.get("From", "")))
    if forwarded_inline:                                   # manual forward: the original sender is inside the body
        mm = re.search(r"From:\s*(?:\"?([^\"<\n]*)\"?\s*)?<?([\w.+-]+@[\w.-]+)>?", body)
        if mm:
            name, addr = (mm.group(1) or "").strip(), mm.group(2)
        subj = re.sub(r"^\s*(fw|fwd)\s*:\s*", "", subj, flags=re.I)
    try:
        when = email.utils.parsedate_to_datetime(msg.get("Date")).astimezone(timezone.utc)
    except Exception:  # noqa: BLE001
        when = datetime.now(timezone.utc)
    mid = (msg.get("Message-ID") or "").strip("<> ") or f"{addr}-{when.timestamp()}"
    return {"id": re.sub(r"[^\w.@-]", "_", mid)[:200], "subject": subj, "from": {"emailAddress": {"address": addr.lower(), "name": name}},
            "receivedDateTime": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "body": {"content": body[:60000], "contentType": kind},
            "webLink": None}


class GmailBridge:
    def __init__(self, board=None, account: str = "owner"):
        self.user = os.environ.get("GMAIL_ADDRESS", "")
        self.pw = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
        self.cal = os.environ.get("GCAL_ID") or self.user

    def me(self) -> str:
        return mailbox()

    def messages_since(self, since_iso: str, limit: int = 300) -> list[dict]:
        since = datetime.fromisoformat(since_iso.replace("Z", "+00:00")) - timedelta(days=1)
        im = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30)
        try:
            im.login(self.user, self.pw)
            # All Mail minus Sent/Drafts (Gmail labels); Spam and Trash are separate folders and never read
            im.select('"[Gmail]/All Mail"' if self._has_all_mail(im) else "INBOX", readonly=True)
            typ, data = im.search(None, f'(SINCE {since.strftime("%d-%b-%Y")})')
            ids = (data[0] or b"").split()[-limit:]
            out = []
            for i in reversed(ids):                        # newest first, like Graph
                typ, got = im.fetch(i, "(BODY.PEEK[])")
                if typ != "OK" or not got or not isinstance(got[0], tuple):
                    continue
                m = to_graph_shape(got[0][1], self.user)
                if m and m["receivedDateTime"] >= since_iso[:19]:
                    out.append(m)
            return out
        finally:
            try:
                im.logout()
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _has_all_mail(im) -> bool:
        try:
            typ, boxes = im.list()
            return any(b'"[Gmail]/All Mail"' in b or b"\\All" in b for b in boxes or [])
        except Exception:  # noqa: BLE001
            return False

    # ---- Google Calendar (service account; the user shares the calendar with it: "Make changes to events")
    def _session(self):
        import google.auth
        from google.auth.transport.requests import AuthorizedSession
        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/calendar.events"])
        return AuthorizedSession(creds)

    def add_event(self, subject: str, start: datetime, minutes: int, reminder_min: int, body: str, link: str | None) -> str:
        from urllib.parse import quote
        ev = {"summary": subject[:250], "description": (body + (f"\n\nLink: {link}" if link else ""))[:3000],
              "start": {"dateTime": start.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": TZ},
              "end": {"dateTime": (start + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": TZ},
              "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": int(reminder_min)},
                                                                {"method": "email", "minutes": int(reminder_min)}]}}
        r = self._session().post(f"https://www.googleapis.com/calendar/v3/calendars/{quote(self.cal)}/events", json=ev, timeout=30)
        if r.status_code >= 300:
            raise RuntimeError(f"Google Calendar {r.status_code}: {r.text[:200]} - is the calendar shared with the service account?")
        return r.json()["id"]

    def delete_event(self, event_id: str) -> None:
        from urllib.parse import quote
        self._session().delete(f"https://www.googleapis.com/calendar/v3/calendars/{quote(self.cal)}/events/{event_id}", timeout=30)


# ---------------------------------------------------------------- Kairo: security codes for applications (Greenhouse etc.)
_CODE_SUBJ = re.compile(r"security code|verification code|verify your|one-time|passcode|confirm your email|code for your", re.I)
_CODE_NEAR = re.compile(r"(?:code|passcode)[^A-Za-z0-9]{1,80}?\b([A-Za-z0-9]{6,10})\b", re.I)
_NOT_CODE = {"security", "application", "verification", "required", "expires", "minutes", "please", "below", "copy", "paste",
             "field", "enter", "within", "greenhouse", "account"}


def extract_code(subject: str, body: str) -> str | None:
    """The code in a 'security code for your application' email, or None: the first 6-10 character token after the word
    'code' that has a digit, or is all capitals (codes are never ordinary words)."""
    text = re.sub(r"<[^>]+>", " ", body or "")
    for m in re.finditer(r"code|passcode", text, re.I):
        for tok in re.findall(r"\b[A-Za-z0-9]{6,10}\b", text[m.end():m.end() + 240]):
            if tok.lower() in _NOT_CODE:
                continue
            # codes have a digit, are all capitals, or mix upper and lower case (Greenhouse: "nTwqKpzQ") - never a plain word
            if re.search(r"\d", tok) or (tok.isupper() and tok.isalpha()) or re.search(r"[a-z][A-Z]|[A-Z][a-z]*[A-Z]", tok[1:] if tok[:1].isupper() else tok):
                return tok
    return None


def latest_code(since_ts: float, wait_s: float = 90, poll_s: float = 8) -> str | None:
    """Poll Gmail for a security-code email that arrived after since_ts (blocking; run in a thread)."""
    import time as _t
    if not configured():
        return None
    g = GmailBridge()
    deadline = _t.time() + wait_s
    while _t.time() < deadline:
        try:
            im = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30)
            im.login(g.user, g.pw)
            im.select("INBOX", readonly=True)
            typ, data = im.search(None, f'(SINCE {datetime.fromtimestamp(since_ts - 86400, timezone.utc).strftime("%d-%b-%Y")})')
            for i in reversed((data[0] or b"").split()[-25:]):
                typ, got = im.fetch(i, "(BODY.PEEK[])")
                if typ != "OK" or not got or not isinstance(got[0], tuple):
                    continue
                msg = email.message_from_bytes(got[0][1])
                try:
                    when = email.utils.parsedate_to_datetime(msg.get("Date")).timestamp()
                except Exception:  # noqa: BLE001
                    continue
                if when < since_ts - 60:
                    break
                subj = _hdr(msg.get("Subject", ""))
                if not _CODE_SUBJ.search(subj):
                    continue
                c = extract_code(subj, _body(msg)[0])
                if c:
                    im.logout()
                    return c
            im.logout()
        except Exception:  # noqa: BLE001
            pass
        _t.sleep(poll_s)
    return None
