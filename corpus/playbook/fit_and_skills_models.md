# The models behind Jarvis' job analysis
## Skill extraction (Agent 2)
A hand-built dictionary calibrated on Jobscan (178 skills) plus about 1,870 skills mined from 112,816 public job postings (NextGig, CC BY 4.0). A mined skill is kept only if its exact wording appears in at least 3 of 7,516 original postings from 9 ATSs, and single words must be "skill-like": when postings mention the word they also list it as a skill at least 10% of the time (Terraform yes; "hybrid", "quality", "software" no).
On the SkillSpan human-annotated benchmark (TechWolf tech + house test split) span F1 rose from 0.37 to 0.54 at 0.85 precision.

## Fit model (Agent 4, advisory)
Trained on public resume-job pairs labelled No / Potential / Good Fit, tested on job descriptions never seen in training. The fit score is advisory and never a gate, because its labels come from public data, not from the user.
