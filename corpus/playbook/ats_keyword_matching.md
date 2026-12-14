# How ATS keyword matching works (Jarvis playbook)
Source: Jarvis calibration against 10 real Jobscan scans (October 2026) and the per-ATS tips Jobscan shows.

## Literal dictionary keywords
Jobscan-style match rates come from a dictionary of skills. A skill counts only when the exact phrase (or a listed variant) appears as a whole word. "Java" is not found inside "JavaScript". Longer phrases win: "data analytics" is one skill, not also "analytics".

## Abbreviations are not linked
Greenhouse, Workday and SmartRecruiters match literally. Lever accepts some plural and tense variants. None of them connect an abbreviation with its spelled-out form, so "NLP" and "natural language processing" are different keywords. Use the same form the posting uses, or both forms once.

## Repetition never helps
Repeating a skill does not raise the match rate after the first mention in the right place. Keyword blocks and hidden text are detected by recruiters and are never used by Jarvis.

## What else moves the score
- The exact job title from the posting in the resume headline or summary.
- The degree written in full, for example "Master of Science in Computer Science".
- Standard section headings such as "PROFESSIONAL EXPERIENCE" and "EDUCATION".
- Dates written as "Mon YYYY - Mon YYYY".
- A one- or two-line summary.
- At least five measurable results (numbers) across the resume.

## Weights fitted by Jarvis
Hard skills 35%, soft skills 17.5%, searchability checks 30%, recruiter tips 17.5%. Leave-one-out error was 4.6 points on the 10 scans; rank correlation 0.93.
