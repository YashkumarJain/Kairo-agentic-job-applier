# Where Jarvis finds jobs
Jarvis reads employer job boards directly through their public APIs instead of scraping search engines.

| ATS | Public API | Notes |
|---|---|---|
| Greenhouse | boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true | Full descriptions; office lists can mislead location, so the posting's own location is used |
| Lever | api.lever.co/v0/postings/{company}?mode=json | Descriptions in lists + text |
| Ashby | api.ashbyhq.com/posting-api/job-board/{org} | Includes compensation when published |
| SmartRecruiters | api.smartrecruiters.com/v1/companies/{id}/postings | Detail call needed for description |
| Workday | {tenant}.wd{n}.myworkdayjobs.com/wday/cxs/... | Undocumented; may break per tenant |

Curated lists (SimplifyJobs Summer 2027 internships and new-grad positions) seed new employer boards: each list entry that points at a known ATS adds that employer's board to the search ("board learning"). One live search in October 2026 read 20,403 postings from 190 boards in 32 seconds and kept 368 verified matches.

Duplicates are merged with an ATS identity key (system + board + job id), and URLs keep identifying query parameters such as gh_jid.
LinkedIn, Glassdoor and Handshake are not read: they have no public API and their terms forbid scraping.
