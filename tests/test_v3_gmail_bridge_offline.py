"""Gmail email agent (Kairo: owner@example.com, read directly; old Outlook copies still parsed)."""
import asyncio, os, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jarvis.v3 import gmail_bridge as G, mail  # noqa: E402
from jarvis.board import MemoryBoard  # noqa: E402

AUTO = (b"From: Stripe Recruiting <no-reply@greenhouse.io>\r\nTo: applications@example.com\r\nSubject: Your Stripe interview\r\n"
        b"Date: Thu, 29 Oct 2026 10:00:00 -0700\r\nMessage-ID: <abc@greenhouse.io>\r\nContent-Type: text/plain\r\n\r\nInterview on Nov 4 at 10am.")
MANUAL = (b"From: Yash <yash@gmail.com>\r\nTo: yash@gmail.com\r\nSubject: FW: Online assessment\r\nDate: Thu, 29 Oct 2026 11:00:00 -0700\r\n"
          b"Content-Type: text/plain\r\n\r\nFrom: HackerRank <support@hackerrank.com>\r\nTo: applications@example.com\r\nComplete by Friday.")
PERSONAL = b"From: Mom <m@x.com>\r\nTo: yash@gmail.com\r\nSubject: dinner\r\nContent-Type: text/plain\r\n\r\nhi"
SENT = b"From: Yash <owner@example.com>\r\nTo: hr@acme.com\r\nSubject: Thank you\r\nContent-Type: text/plain\r\n\r\nthanks"


class Bridge(unittest.TestCase):
    def test_parse(self):
        a = G.to_graph_shape(AUTO)
        self.assertEqual((a["from"]["emailAddress"]["address"], a["subject"]), ("no-reply@greenhouse.io", "Your Stripe interview"))
        b = G.to_graph_shape(MANUAL)
        self.assertEqual((b["from"]["emailAddress"]["address"], b["subject"]), ("support@hackerrank.com", "Online assessment"))
        # every incoming Gmail message is a candidate now (the agent then only classifies job-related ones) ...
        self.assertEqual(G.to_graph_shape(PERSONAL, "owner@example.com")["subject"], "dinner")
        # ... but mail you sent yourself is never an employer update
        self.assertIsNone(G.to_graph_shape(SENT, "owner@example.com"))

    def test_mailbox_is_gmail(self):
        os.environ.pop("GMAIL_ADDRESS", None)
        self.assertEqual(G.mailbox(), "owner@example.com")

    def test_mode_and_sync_with_bridge(self):
        os.environ.update({"GMAIL_ADDRESS": "x@gmail.com", "GMAIL_APP_PASSWORD": "abcd efgh"})
        try:
            self.assertTrue(mail.gmail_mode() and mail.configured() and mail.connected(MemoryBoard()))
            self.assertIsInstance(mail.client(MemoryBoard(), "owner"), G.GmailBridge)

            class Fake(G.GmailBridge):
                def messages_since(self, since_iso, limit=300):
                    return [G.to_graph_shape(AUTO)]

            async def cls(m):
                return {"kind": "other"}
            r = asyncio.run(mail.sync(MemoryBoard(), "owner", force=True, graph=Fake(), classify_fn=cls, alerts_fn=None))
            self.assertEqual(r.get("read"), 1)
        finally:
            for k in ("GMAIL_ADDRESS", "GMAIL_APP_PASSWORD"):
                os.environ.pop(k, None)


if __name__ == "__main__":
    unittest.main()
