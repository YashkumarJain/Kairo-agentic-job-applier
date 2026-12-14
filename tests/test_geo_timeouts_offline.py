"""Offline regression tests for the second external review (2026-10-27): whole-entity US state matching, New Mexico vs
Mexico, and board fetching that reports every source exactly once under timeouts. No network."""
import sys
import threading
import time
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.discovery import search as S  # noqa: E402
from jarvis.discovery.connectors import SourceError  # noqa: E402
from jarvis.discovery.models import JobPosting  # noqa: E402


def J(loc, posted=None):
    return JobPosting(source="web", company="X", title="Software Engineer Intern", source_url="https://x",
                      apply_url="https://x", location=loc, locations=[loc], posted_at=posted)


def st(loc, wanted):
    return S.location_status(J(loc), [wanted])


class OverlappingStates(unittest.TestCase):
    def test_west_virginia(self):
        self.assertEqual(st("Charleston, West Virginia", "West Virginia"), "matched")
        self.assertEqual(st("Charleston, West Virginia", "Virginia"), "not_matched")
        self.assertEqual(st("Richmond, Virginia", "Virginia"), "matched")
        self.assertEqual(st("Richmond, Virginia", "West Virginia"), "not_matched")

    def test_carolinas_and_dakotas(self):
        self.assertEqual(st("Charlotte, North Carolina", "North Carolina"), "matched")
        self.assertEqual(st("Charlotte, North Carolina", "South Carolina"), "not_matched")
        self.assertEqual(st("Columbia, South Carolina", "North Carolina"), "not_matched")
        self.assertEqual(st("Fargo, North Dakota", "South Dakota"), "not_matched")
        self.assertEqual(st("Sioux Falls, South Dakota", "South Dakota"), "matched")

    def test_washington_state_vs_dc(self):
        self.assertEqual(st("Seattle, Washington", "Washington"), "matched")
        self.assertEqual(st("Washington, DC", "Washington"), "not_matched")
        self.assertEqual(st("Washington, D.C.", "Washington DC"), "matched")
        self.assertEqual(st("Seattle, Washington", "Washington DC"), "not_matched")
        self.assertEqual(st("Washington, DC", "United States"), "matched")


class SeveralPlacesInOneString(unittest.TestCase):
    def test_each_place_is_read(self):
        many = "Palo Alto, CA; Washington, DC; Seattle, WA"
        self.assertEqual(st(many, "Washington"), "matched")
        self.assertEqual(st(many, "Washington DC"), "matched")
        self.assertEqual(st("Austin, TX; Santa Clara, CA", "California"), "matched")
        self.assertEqual(st("London, UK; Dublin, Ireland", "United States"), "not_matched")


class NewMexico(unittest.TestCase):
    def test_new_mexico_is_us(self):
        for loc in ("New Mexico", "Albuquerque, NM", "Albuquerque, New Mexico", "New Mexico, USA", "Santa Fe, New Mexico"):
            self.assertEqual(st(loc, "United States"), "matched", loc)
        self.assertEqual(st("Albuquerque, New Mexico", "New Mexico"), "matched")

    def test_mexico_is_not_us(self):
        self.assertEqual(st("Mexico City, Mexico", "United States"), "not_matched")
        self.assertEqual(st("Mexico City, Mexico", "Mexico"), "matched")
        self.assertEqual(st("Guadalajara, Mexico", "New Mexico"), "not_matched")

    def test_conflicting_place_is_unknown(self):
        self.assertEqual(st("Albuquerque, New Mexico, Mexico", "United States"), "unknown")


class EarlierFiltersStillHold(unittest.TestCase):          # finding 5: re-run after the location / fetch changes
    def test_cases(self):
        self.assertEqual(st("Cambridge, UK", "Massachusetts"), "not_matched")
        self.assertEqual(st("Paris, Texas", "United States"), "matched")
        self.assertEqual(st("Toronto, ON", "United States"), "not_matched")
        self.assertEqual(S.role_match_kind("Quantitative Research Intern", ["quant"]), "exact")
        self.assertEqual(S.role_match_kind("Data Analyst Intern", ["data scientist"]), "related")
        self.assertEqual(S.role_match_kind("Solutions Engineer Intern", ["fde"]), "related")
        future = (date.today() + timedelta(days=30)).isoformat()
        self.assertEqual(S.recency_status(J("Austin, TX", future), 30), "invalid_date")


def board(name):
    return {"company": name, "ats": "greenhouse", "token": name.lower()}


class FetchAll(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.lock = threading.Lock()

    def make(self, plan):
        """plan: company -> ('ok', delay) | ('source_error', delay) | ('boom', delay)"""
        def fetch(b, text):
            kind, delay = plan[b["company"]]
            with self.lock:
                self.calls.append(b["company"])
            time.sleep(delay)
            if kind == "source_error":
                raise SourceError("http_404", "gone")
            if kind == "boom":
                raise RuntimeError("unexpected")
            return [b["company"]]
        return fetch

    def run_fetch(self, plan, budget=0.4):
        return S._fetch_all([board(n) for n in plan], self.make(plan), "", 8, budget_s=budget)

    def test_all_succeed(self):
        got, failed = self.run_fetch({"A": ("ok", 0), "B": ("ok", 0.05), "C": ("ok", 0.1)})
        self.assertEqual(sorted(got), ["A", "B", "C"])
        self.assertEqual(failed, [])

    def test_one_times_out_no_duplicates(self):
        got, failed = self.run_fetch({"Fast": ("ok", 0), "Slow": ("ok", 1.5)})
        self.assertEqual(got, ["Fast"])
        self.assertEqual([(f["company"], f["reason"]) for f in failed], [("Slow", "not_read_in_time")])

    def test_several_time_out(self):
        got, failed = self.run_fetch({"Fast": ("ok", 0), "S1": ("ok", 1.5), "S2": ("ok", 1.5), "S3": ("ok", 1.5)})
        self.assertEqual(got, ["Fast"])
        self.assertEqual(sorted(f["company"] for f in failed), ["S1", "S2", "S3"])
        self.assertTrue(all(f["reason"] == "not_read_in_time" for f in failed))

    def test_source_error_and_unexpected(self):
        got, failed = self.run_fetch({"Ok": ("ok", 0), "Gone": ("source_error", 0), "Boom": ("boom", 0)})
        self.assertEqual(got, ["Ok"])
        self.assertEqual(sorted((f["company"], f["reason"]) for f in failed), [("Boom", "unexpected_error"), ("Gone", "http_404")])

    def test_boundary_each_board_once(self):
        for _ in range(20):                       # futures finishing right around the budget
            plan = {f"B{i}": ("ok", 0.18 + 0.01 * (i % 5)) for i in range(10)}
            got, failed = self.run_fetch(plan, budget=0.2)
            names = got + [f["company"] for f in failed]
            self.assertEqual(sorted(names), sorted(plan), "every board reported exactly once")
            self.assertEqual(len(got), len(set(got)))
        time.sleep(0.3)

    def test_background_work_is_bounded(self):
        plan = {f"Slow{i}": ("ok", 0.8) for i in range(4)}
        fetch = self.make(plan)
        for _ in range(5):                        # repeated searches while the slow boards are still loading
            S._fetch_all([board(n) for n in plan], fetch, "", 8, budget_s=0.05)
        self.assertEqual(len(self.calls), 4, "a board still loading is not fetched again")
        self.assertLessEqual(S.inflight_count(), 4)
        time.sleep(1.0)
        got, failed = S._fetch_all([board(n) for n in plan], fetch, "", 8, budget_s=1.0)
        self.assertEqual(S.inflight_count(), 0)

    def test_queued_boards_are_cancelled(self):
        plan = {f"Q{i}": ("ok", 0.5) for i in range(6)}
        got, failed = S._fetch_all([board(n) for n in plan], self.make(plan), "", 2, budget_s=0.05)
        self.assertEqual(len(failed), 6)
        time.sleep(0.7)
        self.assertLessEqual(len(self.calls), 2, "boards that never started are not read after the search")


if __name__ == "__main__":
    unittest.main()
