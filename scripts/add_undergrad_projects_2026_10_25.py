"""One-off, idempotent: add the undergraduate (VESIT) course mini-projects the user shared on 2026-10-25 to
private/profile.json. Every bullet restates only what the user's own project report says; team projects stay 'team'."""
import json
import sys
from pathlib import Path

p = Path(sys.argv[1] if len(sys.argv) > 1 else "private/profile.json")
d = json.loads(p.read_text(encoding="utf-8"))
SRC = "VESIT course mini-project report (shared 2026-10-25)"


def proj(pid, name, subtitle, course, year, team, tech, bullets, kind="project"):
    return {"id": pid, "type": kind, "status": "completed", "verification": "user_document", "visibility": "resume_ok",
            "ownership": "team" if team > 1 else "individual", "team_size": team, "name": name, "subtitle": subtitle,
            "context": f"VESIT {course} course mini-project", "start": year[0], "end": year[1], "tech": tech,
            "bullets": [{"id": f"{pid}.b{i + 1}", "status": "completed", "text": t, "source": SRC} for i, t in enumerate(bullets)],
            "source": SRC}


NEW = [
    proj("proj.os_file_alloc", "File Allocation Simulator", "Operating Systems course project", "Operating Systems",
         ("2019-08", "2020-05"), 3, ["C", "Operating systems"],
         ["Wrote C programs with a team of three implementing sequential (contiguous) and linked file allocation, recording each "
          "file's starting block, length and chain of disk blocks.",
          "Compared the two operating-system allocation strategies for access speed and internal and external fragmentation."]),
    proj("proj.cg_boat", "Sailing Boat in Sea", "OpenGL animation", "Computer Graphics", ("2019-08", "2020-05"), 2,
         ["C", "C++", "OpenGL", "GLUT", "GCC", "Linux"],
         ["Co-developed a three-scene OpenGL animation in C/C++ with GLUT, compiled with GCC on Linux, in which a boat moves across "
          "the sea from one corner to the other."]),
    proj("proj.coa_counter", "3-bit Synchronous Up/Down Counter", "digital logic hardware", "Computer Organization and Architecture",
         ("2019-08", "2020-05"), 3, ["Digital logic", "T flip-flops"],
         ["Built a 3-bit synchronous up/down counter from T flip-flops with a team of three, using 7476, 7408, 7432 and 7404 ICs on "
          "a digital trainer kit after designing it in a logic simulator."]),
    proj("proj.vehicle_counter", "Vehicle Counter", "image processing", "Digital Signal and Image Processing", ("2021-08", "2022-05"), 3,
         ["Python", "OpenCV", "NumPy"],
         ["Co-developed a Python and OpenCV vehicle counter that reads traffic video frame by frame, applies a 3x3 Gaussian blur and "
          "MOG background subtraction, and finds moving objects with contours.",
          "Tracked each vehicle's bounding-box centroid across frames and counted vehicles crossing a reference line, displaying the "
          "running count on the video."]),
    proj("proj.goodreads_bda", "Goodreads Book Analysis", "big data analytics", "Big Data Analytics", ("2021-08", "2022-05"), 3,
         ["Hive", "PySpark", "HDFS", "Cloudera", "Pandas", "NumPy"],
         ["Analyzed a 13,714-row Goodreads book dataset with Hive and PySpark on Cloudera with a team of three, exporting tables to "
          "HDFS and the Hive warehouse.",
          "Removed duplicate records and ran Hive and PySpark analytical queries on ratings, review counts, authors and year of "
          "publication, visualizing the results with Pandas and NumPy."]),
    proj("proj.firstaid_chatbot", "First-Aid Support Chatbot", "NLP chatbot", "Natural Language Processing", ("2020-08", "2021-05"), 3,
         ["Python", "NLTK", "Tkinter"],
         ["Co-developed a first-aid support chatbot in Python that tokenizes and lemmatizes user questions with NLTK and answers "
          "through a Tkinter GUI.",
          "Monitored the model's loss and accuracy during training to judge its performance."]),
    proj("proj.android_file_manager", "Android File Manager", "mobile app", "Mobile Communication and Computing", ("2021-08", "2022-05"), 3,
         ["Java", "Android", "Android Studio"],
         ["Co-developed an Android file manager in Java with Android Studio that requests storage permission, lists the phone's "
          "directories and files, and opens each file with a matching installed app."]),
    proj("proj.ecommerce_usability", "E-commerce Website Usability Evaluation", "web app", "Human Machine Interaction", ("2021-08", "2022-05"), 3,
         ["HTML", "CSS", "JavaScript", "Bootstrap", "PHP", "SQL"],
         ["Co-developed a web application in HTML, CSS, JavaScript, Bootstrap, PHP and SQL that rates e-commerce websites by "
          "matching user comments against admin-defined keywords, with admin and user logins.",
          "Gathered requirements, created user personas and built low- and high-fidelity wireframes before the UI implementation."]),
    proj("proj.mobile_price", "Mobile Price Classification", "data warehousing and mining", "Data Warehousing and Mining",
         ("2020-08", "2021-05"), 3, ["Naive Bayes", "KNN", "Logistic regression", "Random forest", "Star schema", "Snowflake schema"],
         ["Compared Naive Bayes, KNN, logistic regression and random forest models on a Kaggle mobile-price dataset with a team "
          "of three; KNN reached 95.15% accuracy.",
          "Designed star and snowflake schemas for the mobile-price data warehouse and wrote analysis queries on price range and "
          "affordability."]),
    proj("proj.qr_code", "QR Code Generator and Scanner", "Python tool", "Open Source Technology Lab", ("2019-08", "2020-05"), 3,
         ["Python", "OpenCV", "pyqrcode", "pyzbar"],
         ["Co-developed a Python QR code generator and scanner with pyqrcode, OpenCV and pyzbar that saves generated codes as "
          "images and decodes codes from the device camera or saved images."]),
    proj("proj.gfs_case_study", "Google File System Case Study", "distributed systems report", "Distributed Computing",
         ("2021-08", "2022-05"), 2, ["Distributed file systems"],
         ["Co-authored a case study of the Google File System covering master and chunkserver communication, chunk replication, "
          "consistency, locking and fault tolerance."], kind="coursework_report"),
]
have = {r.get("id") for r in d.get("projects", [])}
added = [r["id"] for r in NEW if r["id"] not in have]
d.setdefault("projects", []).extend(r for r in NEW if r["id"] not in have)
p.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
print("added:", added)
