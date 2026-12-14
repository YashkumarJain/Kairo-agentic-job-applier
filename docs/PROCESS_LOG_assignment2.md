# Process log: Jarvis v2

## AI tools used
Claude (Anthropic, claude-opus-5-5) in the Claude desktop app for code, tests, evaluation scripts and doc drafts; ChatGPT for an independent review of my test results; ChatGPT for testing and evaluation. In the product: OpenAI gpt-6-luna, Groq gpt-oss-120b, Gemini Flash and NVIDIA Nemotron (docs/architecture.md).

## Development narrative
I extended my Assignment 1 agent (a supervisor with Job Search and Job Analyzer) into a LangGraph supervisor with a Chroma RAG agent over 857 postings, cost-based routing and a shared MCP server, and added two agents: Resume Builder and Resume Checker. The builder uses the job analysis and my JSON profile to write a one-page resume around the JD's keywords, rewording my points rather than copying them. The checker scores it and suggests fixes, and they loop until it reaches 93 on my quality score and 85 on the Jobscan-style score, or stops improving. Ready jobs move to Applications. What worked: eligibility rules trained on 1,594 hand-labelled postings. Where I got stuck: Groq rate limits, unread Meta PhD postings marked eligible, and 80 s broad searches.

## Verification narrative
Beyond 187 offline tests, I tested the deployed app as a user, signed in and as a demo visitor: every agent path, follow-ups, broken links, and the Jobs and Applications boards in a real browser. An independent review found bugs I had missed (West Virginia matching Virginia, duplicated search results after a timeout), and live tests found a memory spike that cut broad searches. RAGAS on 16 fixed questions: faithfulness 0.98, context recall 1.00.

## What I learned
Offline tests always passed, but the deployed app showed UI bugs and slow responses under real traffic. I retested everything after each change, as the AI often broke something while fixing another: cutting latency lowered faithfulness, and switching models changed latency in chat, resume building and job analysis. Weighing those trade-offs was up to me.
