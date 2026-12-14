"""Regression tests for the 2026-10-27 review findings 1-4 (search matching). No network."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.discovery.models import JobPosting  # noqa: E402
from jarvis.discovery.search import (SearchCriteria, evaluate, location_status, place_parts, recency_status,  # noqa: E402
                                     role_match, role_match_kind, run_search)


def J(title="Software Engineer Intern", loc="Boston, MA", posted=None, et="internship", company="Acme"):
    import datetime as _d                                   # relative date: a fixed one expires (failed 2026-11-20)
    posted = posted or (_d.date.today() - _d.timedelta(days=5)).isoformat()
    return JobPosting(source="greenhouse", company=company, title=title, source_url="https://x/" + title + loc,
                      location=loc, locations=[loc], employment_type=et, posted_at=posted)


class Locations(unittest.TestCase):                    # finding 1
    def test_country_beats_city(self):
        self.assertEqual(location_status(J(loc="Cambridge, UK"), ["Massachusetts"]), "not_matched")
        self.assertEqual(location_status(J(loc="Cambridge, United Kingdom"), ["United States"]), "not_matched")
        self.assertEqual(location_status(J(loc="Cambridge, MA"), ["Massachusetts"]), "matched")

    def test_state_beats_foreign_city_name(self):
        self.assertEqual(location_status(J(loc="Paris, Texas"), ["United States"]), "matched")
        self.assertEqual(location_status(J(loc="Paris, TX"), ["Texas"]), "matched")
        self.assertEqual(location_status(J(loc="Paris, France"), ["United States"]), "not_matched")

    def test_same_city_names_across_countries(self):
        for us, other in (("London, Ontario", "London, KY"), ("Portland, Maine", "Portland, Oregon")):
            pass
        self.assertEqual(location_status(J(loc="London, KY"), ["United States"]), "matched")
        self.assertEqual(location_status(J(loc="London, Ontario, Canada"), ["United States"]), "not_matched")
        self.assertEqual(location_status(J(loc="Portland, OR"), ["Oregon"]), "matched")
        self.assertEqual(location_status(J(loc="Portland, ME"), ["Oregon"]), "not_matched")
        self.assertEqual(location_status(J(loc="Vancouver, WA"), ["Washington"]), "matched")
        self.assertEqual(location_status(J(loc="Vancouver, BC, Canada"), ["Washington"]), "not_matched")

    def test_bare_ambiguous_city_is_unknown_not_matched(self):
        self.assertEqual(location_status(J(loc="Cambridge"), ["Massachusetts"]), "unknown")
        self.assertTrue(place_parts("Cambridge")["ambiguous"])

    def test_plain_us_places_still_match(self):
        self.assertEqual(location_status(J(loc="New York, NY"), ["United States"]), "matched")
        self.assertEqual(location_status(J(loc="Remote - United States"), ["United States"]), "matched")
        self.assertEqual(location_status(J(loc="Menlo Park, CA"), ["California"]), "matched")
        self.assertEqual(location_status(J(loc="Toronto, ON"), ["United States"]), "not_matched")


class Roles(unittest.TestCase):                        # findings 2, 3
    def test_quant_aliases(self):
        self.assertTrue(role_match("Quantitative Research Intern", ["Quant"]))
        self.assertTrue(role_match("Quantitative Trader Intern", ["quant"]))
        self.assertTrue(role_match("Quantitative Developer Intern", ["quant"]))

    def test_quant_tracks_stay_distinct(self):
        self.assertTrue(role_match("Quantitative Research Intern", ["quant research"]))
        self.assertFalse(role_match("Quantitative Trader Intern", ["quant research"]))
        self.assertFalse(role_match("Quantitative Developer Intern", ["quantitative trader"]))
        self.assertTrue(role_match("Quantitative Developer Intern", ["quant developer"]))

    def test_related_roles_are_not_exact(self):
        self.assertEqual(role_match_kind("Data Analyst Intern", ["data scientist"]), "related")
        self.assertEqual(role_match_kind("Data Scientist Intern", ["data scientist"]), "exact")
        self.assertEqual(role_match_kind("Solutions Engineer Intern", ["forward deployed engineer"]), "related")
        self.assertEqual(role_match_kind("Forward Deployed Engineer Intern", ["forward deployed engineer"]), "exact")
        self.assertIsNone(role_match_kind("Marketing Intern", ["data scientist"]))

    def test_related_roles_are_not_counted_by_search(self):
        jobs = [J("Data Scientist Intern"), J("Data Analyst Intern"), J("Marketing Intern")]
        r = run_search(SearchCriteria(roles=["data scientist"], posted_within_days=30), boards=[], curated=jobs)
        self.assertEqual([j.title for j in r.jobs], ["Data Scientist Intern"])
        self.assertEqual([j.title for j in r.related], ["Data Analyst Intern"])


class Dates(unittest.TestCase):                        # finding 4
    def test_future_and_implausible_dates_are_flagged(self):
        today = date(2026, 10, 27)
        self.assertEqual(recency_status(J(posted="2099-01-01"), 7, today), "invalid_date")
        self.assertEqual(recency_status(J(posted="1970-01-01"), 7, today), "invalid_date")
        self.assertEqual(recency_status(J(posted="2026-10-25"), 7, today), "matched")
        self.assertEqual(recency_status(J(posted="2026-10-28"), 7, today), "matched")    # timezone slack: one day
        self.assertEqual(recency_status(J(posted="2026-09-01"), 7, today), "not_matched")

    def test_future_date_never_counted_as_recent(self):
        r = run_search(SearchCriteria(roles=[], posted_within_days=7), boards=[], curated=[J(posted="2099-01-01")])
        self.assertEqual(r.jobs, [])
        self.assertEqual(len(r.invalid_dates), 1)


if __name__ == "__main__":
    unittest.main()
