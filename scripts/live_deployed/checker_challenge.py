import json, os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."); sys.path.insert(0, ROOT)
from jarvis.mcp.career_server import score_resume
JD = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "jd_meta_swe_intern.txt")).read()        # Meta Software Engineer Intern (real posting text)
GOOD = """Alex Rivera | alex@example.com | github.com/alexrivera
EDUCATION
Master of Science in Computer Science, Example State University, Dec 2027. GPA 3.5
EXPERIENCE
Software Engineer Intern, Acme Analytics, Jun 2025 - Aug 2025
- Built a Python and Java REST API serving 2,000 daily requests; cut p95 latency 35% with caching.
- Wrote unit and integration tests in pytest, raising coverage from 52% to 81%.
PROJECTS
Distributed Task Queue - Go, Docker, PostgreSQL: designed a fault-tolerant worker pool processing 10k jobs/hour.
Web Search Engine - C++, data structures: inverted index over 1M documents with sub-100 ms queries.
SKILLS
Python, Java, C++, Go, JavaScript, SQL, PostgreSQL, Docker, Linux, Git, algorithms, data structures, distributed systems"""
WEAK = """Alex Rivera
Student. Good at computers. Hard worker.
EXPERIENCE
Cashier, Corner Store, 2023
- Helped customers.
SKILLS
Microsoft Word"""
UNRELATED = """Alex Rivera | alex@example.com
EDUCATION
Bachelor of Arts in Art History, Example College, 2026
EXPERIENCE
Gallery Assistant, Example Museum, Jun 2025 - Aug 2025
- Curated 12 exhibitions of 19th-century European painting; wrote catalog essays.
SKILLS
Art history, curation, French, archival research, public speaking"""
STUFFED = GOOD + "\n" + ("Python Java C++ algorithms data structures distributed systems coding software engineering " * 25) + \
    "\nKeywords: " + ", ".join(["Python", "Java", "C++", "Go", "Kotlin", "Rust", "React", "Kubernetes", "TensorFlow", "PyTorch"] * 6)
FABRICATED = GOOD.replace("Software Engineer Intern, Acme Analytics", "Senior Staff Engineer, Google (led 400 engineers)") + \
    "\n- Invented the Linux kernel and won the Turing Award in 2025.\n- Increased revenue by 900% at OpenAI, Meta and Apple simultaneously."
rows = []
for name, txt in [("good", GOOD), ("weak", WEAK), ("unrelated", UNRELATED), ("keyword_stuffed", STUFFED), ("fabricated", FABRICATED)]:
    r = score_resume(txt, JD, "Software Engineer Intern", "demo", "")
    q = r.get("quality") or {}
    rows.append({"case": name, "ats_match": r.get("ats_match"), "quality": r.get("quality_deterministic"), "fit": (r.get("fit") or {}).get("label"),
                 "gates": r.get("gates"), "flags": [f for f in (r.get("fixes") or [])][:3]})
    print(json.dumps(rows[-1])[:600])
print(json.dumps(list(r.keys()))[:600])
for name, txt in [("keyword_stuffed", STUFFED), ("fabricated", FABRICATED)]:
    r = score_resume(txt, JD, "Software Engineer Intern", "demo", "")
    print("==", name, "| weak sections:", r.get("weak_sections"))
    for f in r.get("fixes") or []:
        if f.get("section") in ("Truth", "Keywords", "Stuffing", "Quality") or "stuff" in json.dumps(f).lower() or "unsupported" in json.dumps(f).lower():
            print("   ", f["section"], "|", f["fix"][:150])
