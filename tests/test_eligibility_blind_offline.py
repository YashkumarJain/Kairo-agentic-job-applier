"""Regression tests for the rules added during the blind rounds R31-R39 (2026-10-22). Every sentence below is a real
line from a public job posting that the engine got wrong on its first, sealed look. Profile is synthetic (F-1 master's
student, graduating Dec 2027, summer-only)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.analysis.eligibility import check  # noqa: E402

ME = {"citizen_or_pr": False, "visa": "F-1", "authorized_via": "CPT", "sponsorship_now": False, "sponsorship_future": True,
      "graduation": (2027, 12), "degree_level": "masters", "bachelor_year": 2022, "school": "USC", "fulltime_years": 3.1,
      "gpa": 3.66, "available_terms": ["summer 2027"], "stem_degree": True}


def rules(text, title="Software Engineer Intern"):
    r = check(title + "\n" + text, ME, title=title)
    return r["status"], {f["rule"] for f in r["findings"]}, r.get("needs_review")


class BlindRoundRules(unittest.TestCase):
    def assertBlocked(self, text, rule, title="Software Engineer Intern"):
        s, r, _ = rules(text, title)
        self.assertEqual(s, "blocked", text)
        self.assertIn(rule, r, text)

    def assertEligible(self, text, title="Software Engineer Intern"):
        s, r, _ = rules(text, title)
        self.assertEqual(s, "eligible", (text, r))

    def test_undergrad_phrasings(self):
        for t in ["Undergraduate working towards a degree in Business, Analytics or Marketing",
                  "Required Skills/Knowledge: Sophomore student in an Electrical or Electronic discipline.",
                  "Seeking a Bachelor's degree in Computer Science, Software Engineering, or a related quantitative field.",
                  "Working on a Bachelor's degree towards Electrical Engineering.\nCompletion of junior year coursework.",
                  "Sophomore or Junior pursuing a degree in Marketing or Business from an accredited university",
                  "Pursuing a bachelor's degree in business, management, or engineering with a GPA of 3.0 or higher.",
                  "Currently pursuing an accredited Bachelor's Degree in Computer Engineering; rising sophomore standing or above."]:
            self.assertBlocked(t, "degree_level_undergraduate")

    def test_graduate_students_also_considered(self):
        self.assertEligible("Candidates must currently be an undergraduate student working on their bachelor's degree in their "
                            "freshman, sophomore, or junior year.\nGraduate students working on their master's degree will also be considered.")

    def test_phd_phrasings(self):
        for t in ["Must be a recent PhD graduate within the last three years.",
                  "Pursuing PhD in Computer Science, Electrical Engineering, Robotics, or a related field.",
                  "Minimum Qualifications: PhD Level Degree with a background in Physics or Engineering"]:
            self.assertBlocked(t, "degree_level_phd")

    def test_school_and_returning_intern(self):
        self.assertBlocked("Required Qualifications: Currently enrolled Penn State student", "school_restricted")
        self.assertBlocked("Currently pursuing a degree in engineering.", "school_restricted", title="Summer Intern - Youngstown State University")
        self.assertBlocked("Must have been an SNC Summer 2026 Intern", "returning_intern_only")

    def test_citizenship(self):
        self.assertBlocked("Due to contractual requirements, only U.S. citizens will be considered for this position.", "citizenship_required")
        self.assertEligible("Security Clearance Requirement:\nNone\nCurrently pursuing a degree in Computer Science.")

    def test_sponsored_benefits_is_not_sponsorship(self):
        self.assertEligible("This temporary program does not include company-sponsored benefits.")

    def test_gpa_scale_and_graduation_typos(self):
        s, r, _ = rules("Minimum 3.0 on 4.0 GPA scale.")
        self.assertNotIn("gpa_minimum", r)
        s, r, _ = rules("Graduation date not later then Dec.2029")
        self.assertFalse({"graduation_year", "graduation_window"} & r, r)

    def test_experience_cap_in_months(self):
        self.assertBlocked("Has no more than 24 months of prior work experience professionally related to the intern requisition.",
                           "max_fulltime_experience")

    def test_term_warnings(self):
        for t, title in [("Must be enrolled in a two semester (Spring-Summer) Co-Op program.", "Mechatronics Engineering Co-op"),
                         ("Candidates must be available for the full January through June 2027 assignment.", "Electrical Engineer Co-op Intern"),
                         ("We are seeking a Data Engineer Fall Intern to join our team.", "Data Engineer Intern")]:
            s, r, _ = rules(t, title)
            self.assertIn("term_not_available", r, t)
        s, r, _ = rules("Ability to work up to 40 hours per week with a minimum of 20 hours for spring and fall interns", "Data Analytics Intern")
        self.assertNotIn("term_not_available", r)

    def test_review_net_quiet_on_non_requirements(self):
        for t in ["Visa requires at least 3 days in office.", "Must have Medical clearance and respirator approval.",
                  "Applicants who require sponsorship must receive business authorization.", "Open to Senior or Lead."]:
            self.assertFalse(rules(t)[2], t)


if __name__ == "__main__":
    unittest.main()
