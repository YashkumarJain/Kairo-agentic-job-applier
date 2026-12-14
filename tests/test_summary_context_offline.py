"""Offline: a demo resume summary names where each achievement happened (a project is never presented as paid work),
and generic job words ('Integrations', 'Automation') are not listed as tools (demo resume review, 2026-10-28)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.resume.compose import compose  # noqa: E402

PROFILE = json.loads((Path(__file__).resolve().parents[1] / "corpus" / "demo_profile.json").read_text(encoding="utf-8"))
JD = ("Forward Deployed Engineer Intern. Work with customers to build integrations, APIs and automation using Python, "
      "LangChain, large language models and REST APIs. Requirements gathering with stakeholders. Docker, PostgreSQL. ") * 3


class SummaryContext(unittest.TestCase):
    def test_each_clause_says_where(self):
        s = compose(JD, "Forward Deployed Engineer Intern", PROFILE)["summary"]
        self.assertIn("At Acme Analytics,", s)
        self.assertRegex(s, r"in the [A-Z][\w&' -]+ project,")

    def test_generic_words_not_tools(self):
        s = compose(JD, "Forward Deployed Engineer Intern", PROFILE)["summary"]
        tools = s.split("Hands-on with", 1)[1] if "Hands-on with" in s else ""
        for w in ("Integrations", "Automation"):
            self.assertNotIn(w, tools)

    def test_master_data_consistency(self):
        mentor = next(r for r in PROFILE["leadership"] if r["title"] == "Peer Mentor")
        self.assertEqual(mentor["organization"], "Example Institute of Technology")   # the bachelor's school, 2020-2022


if __name__ == "__main__":
    unittest.main()
