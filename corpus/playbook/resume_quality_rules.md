# Resume quality rules Jarvis enforces
An ATS match rate is not a quality score. Jarvis scores resumes on six parts (100 points):

| Part | Points | What is checked |
|---|---|---|
| Relevance | 30 | Coverage of job keywords the candidate can honestly support |
| Bullets | 20 | Action verb first, 12-32 words, measurable results, no "Responsible for" |
| ATS hygiene | 15 | Exact title, degree in full, standard headings, date format, summary |
| Structure | 10 | Education, experience, projects, skills sections; 450-800 words |
| Truth | 15 | Every number and tool must exist in the verified profile |
| Stuffing | 10 | No keyword blocks, no repeated skills, no unsupported skills |

Hard caps: a forbidden or unsupported claim caps the score at 60; a keyword block caps it at 45.

## Bullet shape
Verb -> what was done -> with which tool -> measurable result. Public resume data (60,694 real bullets) shows strong bullets are 9-23 words long and only about 15% contain a number, so numbers are a real differentiator.

## Gates before a resume is shown
ATS-style match >= 85 (keywords that appear only in legal/EEO text are ignored) and Jarvis quality >= 93, where quality = 0.7 x deterministic score + 0.3 x the mean of two independent LLM reviewers (Gemini and NVIDIA), each >= 90. The builder and checkers loop up to four rounds, then the user is notified.
