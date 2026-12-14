# Process log: Kairo (CSCI 599 Assignment 4 capstone) - Yashkumar Jain

## AI tools used
Claude (Anthropic, Claude desktop app) wrote most of the code, tests and doc drafts under my direction and ran live tests in a browser. ChatGPT reviewed my test results independently. Inside Kairo: OpenAI gpt-6-luna, Groq gpt-oss-120b, Gemini Flash and NVIDIA Nemotron.

## Development narrative
I started from my own Assignment 1-2 job-search chat (not the Assignment 3 assistant) and built a new application on it: a supervising agent that decides apply / skip / hold for each posting, a Playwright bot and a Chrome extension that fill Greenhouse, Lever and Ashby forms, Gmail tracking that moves each application card, Firestore memory, guardrails and a fictional practice employer site for the demo. I chose the topology after the cloud browser was blocked by reCAPTCHA, so final submission moved to my own Chrome.

## AI-generated code attribution
Most functions were drafted by Claude. I set the requirements, rules and thresholds, and reviewed and tested every change before deploying it myself. No code was copied from tutorials or repositories.

## Verification narrative
334 offline tests, then rounds of harder live tests on the deployed demo. Live testing found bugs the tests missed: a stored claim ("5 years of Kubernetes") reused as evidence, a RAG answer that contradicted itself, a California search that listed 1 of 11 matches, and tailoring that dropped a resume's problem statement. Each was fixed and re-tested.

## What I learned
Passing tests did not mean a correct agent. Guardrails had to be code at each boundary, not prompt wording, and every fix needed a new adversarial test because fixing one path often broke another.
