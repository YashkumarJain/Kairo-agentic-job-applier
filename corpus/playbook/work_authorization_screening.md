# Screening postings for work-authorization requirements
Jarvis reads every posting for hard requirements that a keyword scanner ignores. This is a screening aid, not legal advice; the employer has the final word and the user can override a block per job.

## Rules and example wording (taken from real postings)
- citizenship_required: "applicant must be a U.S. citizen, lawful permanent resident...", "ITAR", "export-controlled information; applicants must be U.S. persons", "ability to obtain a security clearance", "requires permanent work authorization".
- no_sponsorship_incl_cpt_opt: "Sponsorship ... not available ..., including ... F-1, J-1, OPT, or CPT."
- no_sponsorship_now_or_future: "cannot require sponsorship now or in the future", "without the need for current or future employer sponsorship".
- no_sponsorship_any_employer: "unable to sponsor work visas", "not eligible for new visa sponsorship", "authorized to work for any employer without sponsorship".
- sponsorship_offered (good news): "We are open to sponsoring international candidates (e.g. STEM OPT, OPT, H1B)".
- graduation_year / graduation_window: "Must be planning on graduating in 2028", "graduation date between Dec 2026 and Jun 2027".
- degree_level_undergraduate / degree_level_phd: "rising juniors and seniors", "currently pursuing a PhD". Mentions such as "mentor junior engineers" are not degree requirements.

## Measured on real data
On 4,507 US postings from 9 ATSs (September 2026), about 11% contained at least one blocker for an F-1 CPT student who will need sponsorship later. The most common were citizenship / clearance (235 postings) and "unable to sponsor" (184). On a 57-sentence hand-labelled set the rules reach precision 1.0 and recall 0.97.

## Terms
CPT (Curricular Practical Training) is work authorization tied to the student's degree program and granted by the school. OPT and STEM OPT follow graduation. H-1B and similar visas require employer sponsorship. A posting that refuses sponsorship "now or in the future" usually excludes students who will need H-1B later.
