"""Skills dictionary for job-description keyword extraction (Agent 2) and ATS matching (Agent 4).

Format: canonical name -> list of extra surface forms (aliases). Matching is case-insensitive
and whole-word, so 'Java' never matches inside 'JavaScript'.

Two tiers:
- JOBSCAN_HARD / JOBSCAN_SOFT: every skill Jobscan showed in the 10 calibration reports.
  These drive the Jobscan-style ATS score so our number tracks Jobscan's.
- EXTENDED_HARD: important terms Jobscan's dictionary missed in those reports (Scrum, Apache Spark,
  Google Cloud Platform, reinforcement learning, ...). Recruiters search for these, so Agent 2
  reports them and the Jarvis quality score counts them, but they do not move the ATS-style score.
ABBREVIATIONS pair short and long forms (Workday/Lever do not connect them).
"""

JOBSCAN_HARD = {
    # languages
    "Python": [], "Java": [], "JavaScript": [], "TypeScript": [], "C++": [], "C#": [], "Rust": [], "Scala": [], "Go": ["Golang"],
    "SQL": [], "R": [], "MATLAB": [], "Dart": [], "Kotlin": [], "Swift": [], "Ruby": [], "PHP": [], "HTML": [], "CSS": [],
    # CS fundamentals
    "Computer Science": [], "Computer engineering": [], "Electrical engineering": [], "Mechanical engineering": [],
    "Systems Engineering": [], "Mathematics": [], "Physics": [], "Statistics": [],
    "Algorithms": ["algorithm"], "Data Structures": ["data structure"], "Operating Systems": ["operating system"],
    "Distributed Systems": ["distributed system"], "Compilers": ["compiler"], "Networking": ["network"], "Programming": [],
    "Programming skills": [], "Debugging": [], "Code review": ["code reviews"], "Production systems": ["production system"],
    "Test software": [], "Field Testing": [], "Troubleshoot": ["troubleshooting"], "User manuals": [],
    "Firmware": [], "Embedded Systems": ["embedded system"], "Control Systems": ["control system"], "PLCs": ["PLC"],
    "Industrial automation": [], "Robotics": [], "Path planning": [], "Automation": ["automate", "automates", "automating", "automated"], "Security": [], "Cybersecurity": [],
    "Workflow": ["workflows"], "API": ["APIs"], "User interfaces": ["user interface"], "Data Modeling": ["data model", "data models"],
    "Github": ["GitHub"], "Git": [], "Research": [], "Shipping solutions": [],
    # AI / data
    "AI": [], "Machine learning": [], "Deep learning": [], "LLMs": [],
    "NLP": [], "Data generation": [], "Pytorch": ["PyTorch"], "Tensorflow": ["TensorFlow"],
    "Databricks": [], "Analytics": [], "Data analytics": [], "Data visualization techniques": [], "Statistical modeling": [],
    "Cloud computing": [], "Microsoft azure": [], "Geospatial data": [], "Data-driven": [],
    # business / consulting
    "Consulting": ["consultant", "consultants", "consultancy"], "Business Systems": [], "Presentations": ["presentation"],
    "Agile": [], "Excel": ["Microsoft Excel"], "Powerpoint": ["PowerPoint"], "Microsoft office suite": ["Microsoft Office"],
    "Digital transformation": [], "Emerging technologies": [], "Internal consulting": [], "System integration": [],
    "Financial metrics": [], "Perform research": [], "Industry trends": [], "Business models": [],
}

EXTENDED_HARD = {
    # 2026-10-22: terms found missing in 15 hand-labelled live internship postings (training/gold_jd/skills_labels.json)
    "Amazon EC2": ["EC2"], "Amazon RDS": ["RDS"], "Amazon Aurora": ["Aurora"], "Supabase": [], "YOLO": [], "Roboflow": [], "ChatGPT": [], "Claude": [], "Claude Code": [], "Cursor": [], "Information retrieval": [], "Ranking": ["ranking models"], "Embeddings": ["embedding"], "Recommendation systems": ["recommender systems", "recommender system", "content recommendations", "recommendation system"], "Linear algebra": [], "Probability": ["probability theory"], "Object detection": [], "Image classification": [], "Image segmentation": [], "Continuous integration": [], "Service-oriented architecture": ["SOA"], "Object-oriented programming": [], "Real-time operating systems": ["real-time operating system"], "Information extraction": [], "Document understanding": [], "Sensor data": [], "Autonomous systems": ["autonomy"], "Web applications": ["web application"], "Scalability": [], "Monitoring": ["systems monitoring"], "Privacy": [], "Access control": [], "Authorization": [], "Software security": [], "Applied mathematics": [], "Aerospace": [], "AI coding agents": ["AI-assisted development tools", "AI-powered tools", "AI coding agent"], "Hackathons": ["hackathon"], "Enterprise systems": ["enterprise-grade systems"], "Web frameworks": ["web application frameworks"], "Linux servers": [], "3D mapping": [], "Production software": [], "Industrial software": [],
    "Software engineering": [], "Large language models": ["LLM", "LLMs", "large language model"], "Natural language processing": ["NLP"], "Artificial intelligence": ["AI"], "Azure": [], "Scrum": ["Scrum Master"], "Product Owner": [], "SDLC": ["Software Development Life Cycle"], "Stakeholder management": ["stakeholders"],
    "Requirements gathering": ["gather and document requirements", "requirements analysis", "document requirements"], "Apache Spark": ["Spark", "PySpark"],
    "Apache Arrow": [], "Apache Iceberg": [], "Apache Parquet": ["Parquet"], "Google Cloud Platform": ["GCP"], "AWS": ["Amazon Web Services"],
    "Kubernetes": [], "Docker": [], "Linux": [], "React": ["React.js"], "Node.js": [], "Flutter": [], "Django": [], "FastAPI": [],
    "PostgreSQL": ["Postgres"], "SQLite": [], "MongoDB": [], "REST APIs": ["REST API", "RESTful"], "OAuth": ["OAuth 2.0"],
    "Reinforcement learning": [], "Computer vision": [], "Multimodal models": ["multimodal"], "Agents": ["agentic", "AI agents", "multi-agent"],
    "Evaluation": ["evals", "evaluation infrastructure"], "Generative AI": ["GenAI"], "RAG": ["retrieval-augmented generation"],
    "Prompt engineering": [], "OpenCV": [], "scikit-learn": [], "Pandas": [], "NumPy": [], "Power BI": [], "Power Apps": [],
    "Power Automate": [], "SharePoint": [], "SAP": ["SAP S/4HANA"], "Concurrency": [], "Databases": ["database"],
    "Unit testing": ["automated tests", "test automation"], "CI/CD": [], "Integrations": ["integration"],
    "Customer-facing": ["customer facing", "client-facing", "client stakeholder"], "Prototyping": ["prototype", "prototypes"],
    "Sensors": [], "Actuators": [], "DAQ": [], "C": [],
}

JOBSCAN_SOFT = {
    "Communication": ["communication skills"], "Verbal and written communication skills": ["written and verbal communication"],
    "Leadership": [], "Mentorship": ["mentoring", "mentor"], "Committed": ["commitment"], "Motivated": ["self-motivated"],
    "Self-directed": [], "Ambitious": [], "Analytical": [], "Visual acuity": [], "Preparedness": [], "Consistent": [],
    "Creative": ["creativity"], "Empathy": [], "Problem-solving skills": ["problem-solving", "problem solving"],
    "Organizational skills": [], "Willingness to learn": [], "Client interaction": [], "Conduct research": [],
    "Professionalism": [], "Entrepreneurial": [], "Confidentiality": [], "Collaboration": ["collaborative", "collaborate"],
    "Teamwork": ["team player"], "Curiosity": ["curious"], "Attention to detail": ["detail-oriented"], "Adaptability": ["adaptable"],
    "Time management": [], "Ownership": [],
}

# Pairs written both ways in a resume for literal ATSs (Workday, Greenhouse, SmartRecruiters).
ABBREVIATIONS = {
    "NLP": "Natural Language Processing", "LLMs": "Large Language Models", "ML": "Machine Learning", "AI": "Artificial Intelligence",
    "UI": "User Interface", "API": "Application Programming Interface", "GCP": "Google Cloud Platform", "AWS": "Amazon Web Services",
    "SDLC": "Software Development Life Cycle", "RAG": "Retrieval-Augmented Generation", "CV": "Computer Vision",
    "PLC": "Programmable Logic Controller", "OCR": "Optical Character Recognition", "QA": "Quality Assurance",
    "HMIS": "Hospital Management Information System", "LIMS": "Laboratory Information Management System",
}

# Words the dictionary must never treat as skills on their own (too ambiguous).
STOP_SURFACE = {"go": r"\bgo\b(?!lang)", "r": r"(?<![\w&])R(?![\w&])", "c": r"(?<![\w+#])C(?![\w+#/])"}
