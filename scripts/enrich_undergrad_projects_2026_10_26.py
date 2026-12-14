"""One-off, idempotent: complete the undergraduate (VESIT) project records added on 2026-10-25 with objective, my
contribution, implementation details, outcomes, links, the source PDF(s) and review flags. Only what the reports say;
anything a report leaves unclear is flagged in `review_flags` instead of being guessed. Owner data (private/)."""
import json
import sys
from pathlib import Path

p = Path(sys.argv[1] if len(sys.argv) > 1 else "private/profile.json")
d = json.loads(p.read_text(encoding="utf-8"))
TEAM = "Team project: the report lists the team but not each member's individual contribution - confirm your part."
INFO = {
    "proj.os_file_alloc": dict(
        source_pdf=["OS_MINI_PROJECT091024.pdf"], course="Operating Systems (Second Year), 2019-20, supervisor Mrs. Pooja Nagdev",
        team=["Vedant Darak", "Laveen Dawani", "Yashkumar Jain"],
        objective="Write a C program to implement the sequential and linked file allocation methods.",
        implementation="C programs that read file names, starting blocks and block lists and print each file's allocation table "
                       "(start block, length / linked blocks); Windows + C.",
        outcomes="Working programs with sample output; report compares advantages and disadvantages of both methods.",
        review_flags=[TEAM, "The report's 'algorithm' steps describe memory-allocation and page-replacement strategies that "
                            "do not match the file-allocation code - do not claim those algorithms."]),
    "proj.cg_boat": dict(
        source_pdf=["YashkumarAashish_D7B-2464_CG_MiniProject.pdf"], course="Computer Graphics (Second Year), 2019-20, supervisor Mrs. Pallavi Saindane",
        team=["Yashkumar Jain", "Aashish Vaswani"],
        objective="Animate a boat that stays still and then sails across the sea, in three scenes, with OpenGL.",
        implementation="C/C++ with OpenGL 2.0 and GLUT (GL/glut.h), GCC compiler on Linux.",
        outcomes="Three-scene animation (still boat, moving boat).", review_flags=[TEAM]),
    "proj.coa_counter": dict(
        source_pdf=["Yashkumar_D7B-24_COA_MiniProject.pdf"], course="Computer Organization and Architecture (Second Year), 2019-20, supervisor Mrs. Indu Dokre",
        team=["Vedant Darak", "Prasad Govekar", "Yashkumar Jain"],
        objective="Build a 3-bit synchronous counter that can count both up and down.",
        implementation="T flip-flops with IC 7476, 7408, 7432 and 7404 on a digital trainer kit (+5 V supply, patch cords); "
                       "'Simulator' listed as software.",
        outcomes="Implemented counter (report shows theory, circuit and state table).",
        review_flags=[TEAM, "The simulator's name is not stated in the report."]),
    "proj.vehicle_counter": dict(
        source_pdf=["Vehicle Counter - DSIP_MINIPROJECT_REPORT_Group-02-converted.docx.pdf"],
        course="Digital Signal and Image Processing (Fourth Year), 2021-22, supervisor Mrs. Indu Dokare",
        team=["Jayesh Dhanrajani", "Deepika Gambani", "Yashkumar Jain"],
        objective="Count vehicles in road-camera video with image processing to support traffic-flow studies.",
        implementation="Python + OpenCV: VideoCapture frame loop, gray frames, 3x3 Gaussian blur, createBackgroundSubtractorMOG, "
                       "dilation, cv2.findContours, boundingRect centroids, reference line with offset, putText count.",
        outcomes="Running vehicle count shown on the output video.",
        review_flags=[TEAM, "No accuracy figure is reported - do not state one."]),
    "proj.goodreads_bda": dict(
        source_pdf=["Mini_Project_Report_BDAGroup_No._6_.docx.pdf"], course="Big Data Analytics, 2021-22, guide Mrs. Richa Sharma",
        team=["Jayesh Dhanrajani", "Deepika Gambani", "Yashkumar Jain"],
        objective="Analyze Goodreads book data to support content-based book recommendation.",
        implementation="Kaggle Goodreads dataset (13,714 rows, 10 columns); de-duplication; tables exported to HDFS and the Hive "
                       "warehouse on Cloudera; Hive analytical queries and PySpark analysis; Pandas / NumPy visualizations.",
        outcomes="Queries found e.g. the authors with the most books and rating trends by publication year.",
        review_flags=[TEAM]),
    "proj.firstaid_chatbot": dict(
        source_pdf=["Yashkumar_D17B_24_NLP_Mini_Project_Report.pdf", "Yashkumar_D17B_24_NLP_Expt11.pdf"],
        course="Natural Language Processing (VIII semester), subject in-charge Prof. Priya R.L",
        team=["Jayesh Dhanrajani", "Deepika Gambani", "Yashkumar Jain"],
        objective="Give quick first-aid guidance in an emergency through a chatbot instead of searching many sources.",
        implementation="Python, NLTK tokenization and lemmatization, Tkinter GUI; the model's loss and accuracy were monitored.",
        outcomes="Chatbot answering inputs such as 'I have a headache' or 'A spider bit me'.",
        review_flags=[TEAM, "The report does not name the model architecture or report an accuracy number.",
                      "Year unclear: certificate says academic year 2020-21 but the course is VIII semester."]),
    "proj.android_file_manager": dict(
        source_pdf=["Yashkumar_D17B_24_MAD_MiniProjectGroup_4.pdf"], course="Mobile Communication and Computing, academic year 2021-22",
        team=["Jayesh Dhanrajani", "Deepika Gambani", "Yashkumar Jain"],
        objective="Provide a simple way to browse and open files on an Android phone.",
        implementation="Java in Android Studio; READ_EXTERNAL_STORAGE permission; directory list; open files with the matching app; "
                       "jump back to the root directory.",
        outcomes="Working file-browser app (source and screenshots in the report).",
        review_flags=[TEAM, "Report is dated 21 Oct 2022 but describes academic year 2021-22 - confirm the year."]),
    "proj.ecommerce_usability": dict(
        source_pdf=["Group_2_HMI_Mini_Project_Report.pdf"], course="Human Machine Interaction, 2021-22, guide Dr. Mrs. Indu Dokare",
        team=["Yashkumar Jain", "Jayesh Dhanrajani", "Deepika Gambani"],
        objective="Help users judge e-commerce websites by rating them from other users' reviews.",
        implementation="HTML, JavaScript, CSS, Bootstrap, PHP, SQL; admin and user logins; keyword matching of comments; personas, "
                       "low/high-fidelity wireframes, UI evaluation.",
        outcomes="Implemented web UI with rating calculation.", review_flags=[TEAM]),
    "proj.mobile_price": dict(
        source_pdf=["Yashkumar_D12B_24_DWM_Expt10.pdf", "DWM_Presentation_Final.pdf"],
        course="Data Warehousing and Mining (TE Sem VI), 2020-21, teacher Mrs. Priya R L",
        team=["Jayesh Dhanrajani", "Yashkumar Jain", "Arya Telavane"],
        objective="Predict a mobile phone's price range from its features and build a data warehouse for analysis queries.",
        implementation="Kaggle mobile-price dataset; Naive Bayes, KNN, logistic regression, random forest (and K-means); star and "
                       "snowflake schemas; analysis queries on price range, profit and affordability.",
        outcomes="Reported accuracy: KNN 95.15%, Random Forest 89.91%, Naive Bayes 87.02%, Logistic Regression 68.38%.",
        review_flags=[TEAM, "The implementation tool is not stated clearly (the report lists Orange among tools) - do not name one."]),
    "proj.qr_code": dict(
        source_pdf=["24_09_10_OSTL_MiniProject.pdf"], course="Open Source Technology Lab (Second Year), 2019-20, supervisor Mrs. Mansi Talreja",
        team=["Vedant Darak", "Laveen Dawani", "Yashkumar Jain"],
        objective="Generate QR codes for any text and scan them from the camera or a saved image.",
        implementation="Python with pyqrcode / qrcode, OpenCV (cv2) camera frames and pyzbar decoding; Windows 10.",
        outcomes="Generated codes saved as images; decoded text shown in the camera frame.", review_flags=[TEAM]),
    "proj.gfs_case_study": dict(
        source_pdf=["Yashkumar_D17B_24_DC_Mini_Project_Report.pdf"], course="Distributed Computing, 2021-22, faculty Prof. Prashant Kanade",
        team=["Hitika Hemnani", "Yashkumar Jain"],
        objective="Case study of the Google File System as a distributed file system.",
        implementation="Written report: architecture (master, chunkservers, clients), heartbeats, read/write/record append, "
                       "transparency, locking, consistency and replication, fault tolerance, security.",
        outcomes="Case-study report (no software built).", review_flags=[TEAM, "This is a report, not a built system."]),
}
for r in d.get("projects", []):
    info = INFO.get(r.get("id"))
    if info:
        r.update(info, links={}, links_note="No GitHub or demo link appears in the report.", needs_review=bool(info["review_flags"]))
    if r.get("id") == "proj.petstore":                   # duplicate of the DBMS + Web Technologies reports: merge sources
        srcs = set(r.get("source_pdf") or []) | {"Yashkumar_D12B_24_DBMS_MiniProject.pdf", "WDL_MiniProject_24.pdf"}
        r["source_pdf"] = sorted(srcs)
        r.setdefault("review_flags", []).append("Merged: the DBMS and Web Technologies reports describe this same project.") \
            if "Merged" not in " ".join(r.get("review_flags", [])) else None
p.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
print("enriched:", [k for k in INFO if any(r.get("id") == k for r in d["projects"])])
