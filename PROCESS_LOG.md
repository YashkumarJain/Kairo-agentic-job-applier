# Process log: Kairo, CSCI 599 Assignment 4 (Yashkumar Jain)

## AI tools used
I used Claude (Anthropic, desktop app) to write most of the code, tests and documentation drafts, and to run live tests in a browser. ChatGPT reviewed my test results as a second opinion. Inside Kairo, the agents call OpenAI gpt-6-luna, Groq gpt-oss-120b, Gemini Flash and NVIDIA Nemotron.

## Development narrative
I started from my own Assignment 1-2 job-search chat, not the Assignment 3 assistant. For the capstone I added a supervising agent that decides apply, skip or hold for each posting; a Playwright bot and the Kairo Fill Chrome extension that fill Greenhouse, Lever and Ashby forms; a Gmail agent that moves application cards; long-term memory in Firestore; guardrails; and a demo deployment with a fictional candidate. The design changed when reCAPTCHA blocked the cloud browser at submission, so final submission moved to my own Chrome.

## AI-generated code attribution
Claude drafted most functions. I set the requirements, eligibility rules, thresholds and the five-part resume check, reviewed and tested every change, and deployed each build myself. No code was copied from tutorials or repositories.

## Verification narrative
I ran 334 offline tests and three rounds of harder live tests on the deployed app; round 3 passed 34 of 35 checks. I also ran 14 prompt-injection attacks against my own system. Live testing found bugs the tests missed: a stored claim ("5 years of Kubernetes") reused as evidence, a RAG answer that contradicted itself, a California search that listed 1 of 11 matches, and tailoring that dropped a resume's problem statement. I fixed and re-tested each one.

## What I learned
Passing tests did not mean the agent was correct. Prompt instructions did not stop injections; code checks at every boundary did. Fixing one path often broke another, so each fix needed its own adversarial test.
