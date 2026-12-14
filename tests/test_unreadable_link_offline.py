"""Offline: a job link that cannot be read is reported as 'unreadable' with a next step, not as an agent failure (live run
2026-10-27: a non-existent Meta job id produced an error event). No network."""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import jarvis.graph as G  # noqa: E402
from jarvis.discovery import page_reader  # noqa: E402

_READ, _MCP = page_reader.read_descriptions, G.mcp_call


def tearDownModule():
    page_reader.read_descriptions, G.mcp_call = _READ, _MCP


def reader(removed):
    async def read(jobs, **kw):
        if removed:
            jobs[0]["posting_removed"] = True
        return {"read": 0, "failed": 1, "skipped": 0, "note": None}
    return read


async def no_extract(server, tool, args, agent, trace, timeout=None):
    raise RuntimeError("extract failed")


class UnreadableLink(unittest.TestCase):
    def run_one(self, removed):
        page_reader.read_descriptions, G.mcp_call = reader(removed), no_extract
        state = {"query": "Analyze this job: https://www.metacareers.com/jobs/99999999999999999",
                 "inputs": {"job_url": "https://www.metacareers.com/jobs/99999999999999999"}, "history": []}
        return asyncio.run(G.job_analysis(state, {}))

    def test_dead_link_is_not_an_error(self):
        out = self.run_one(False)
        self.assertFalse(out.get("errors"))
        r = out["results"]["job_analysis"]
        self.assertEqual(r["status"], "unreadable")
        self.assertIn("paste", r["next_step"])

    def test_removed_posting_reason(self):
        r = self.run_one(True)["results"]["job_analysis"]
        self.assertEqual(r["status"], "unreadable")
        self.assertIn("removed", r["reason"])


if __name__ == "__main__":
    unittest.main()
