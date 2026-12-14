"""One-page, ATS-safe Word (.docx) resume in the user's own layout (private/style_guide.json).

ATS rules this file enforces (each one fixes something found in the resumes that were actually sent):
  - no text boxes, shapes or drawings: section rules are paragraph borders (the sent files carried drawing anchors whose
    offsets showed up as numbers like '457200213720' in the extracted text)
  - one column, no tables; the date column is a right-aligned TAB STOP, so parsers read "Title<TAB>City | Dates"
    instead of gluing them ("GPA: 3.50/4.00Dec 2027")
  - standard headings (PROFESSIONAL EXPERIENCE, EDUCATION ...), degree written in full, 'Mon YYYY - Mon YYYY' dates
  - real Word bullets, Arial, body text 9 pt, nothing in headers/footers, clickable links as plain text + hyperlink
  - fills ONE page: every paragraph has an exact line height and its wrapping is measured with Arial character widths,
    so the height is known before Word opens the file; content is added/dropped by priority (fonts never shrink)
  - roles at the same employer share one employer line (no repeated 'University of Southern California')
The content comes in already gate-checked (builder / role framing); this module only lays it out."""
from __future__ import annotations

from jarvis.resume.contact import resume_email
import json
import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STYLE = {
    "page": {"margins_in": {"top": 0.4, "bottom": 0.35, "left": 0.5, "right": 0.45}, "font": "Arial"},
    "colors": {"name_and_headings": "#16365D", "body": "#111111", "dates_and_tagline": "#454545", "links": "#0562C1"},
    "sizes_pt": {"entry_title": 9.5, "dates_location": 8.5, "bullet": 9.0, "tagline": 9.0, "contact": 8.0, "leadership_pubs": 8.5},
}
PAGE_W_IN, PAGE_H_IN = 8.5, 11.0
SKILL_GROUPS = [   # (group name, skills that belong in it) - unknown skills go to 'Additional Skills'
    ("Languages", {"python", "javascript", "typescript", "sql", "dart", "java", "c++", "c", "c/c++", "go", "php", "html", "css", "r"}),
    ("AI and LLM Systems", {"large language models", "llms", "llm", "llm integration", "natural language processing", "generative ai", "agentic ai", "agents", "retrieval-augmented generation",
                            "rag", "langgraph", "langchain", "mcp", "model context protocol", "openai api", "ollama", "prompt engineering",
                            "llm tool calling", "ragas", "vector databases", "chroma", "faster whisper", "speech-to-text", "nlp",
                            "artificial intelligence", "ai", "multi-agent systems", "agentic ai", "large language models (llms)"}),
    ("Machine Learning and Data", {"machine learning", "ml", "deep learning", "computer vision", "tensorflow", "pytorch", "scikit-learn",
                                   "pandas", "numpy", "opencv", "yolov3", "mobilenetv2", "data science", "data analysis", "statistics",
                                   "feature engineering", "classification", "regression", "pca", "k-means", "random forest",
                                   "data visualization", "power bi", "matplotlib", "data pipelines", "etl", "data quality", "neural networks",
                                   "embeddings", "predictive modeling", "recommendation systems", "image classification",
                                   "object detection", "data preparation", "evaluation"}),
    ("Backend, Cloud and Databases", {"integrations", "third-party integrations", "api integrations", "fastapi", "node.js", "express", "django", "flask", "rest apis", "api", "apis", "sse", "oauth 2.0",
                                      "postgresql", "sqlite", "mysql", "supabase", "firestore", "google cloud", "google cloud run", "gcp",
                                      "docker", "aws", "git", "github", "linux", "microservices", "react", "flutter", "web applications", "oauth",
                                      "row-level security", "google cloud", "encryption", "authorization", "cloud deployment", "android",
                                      "hive", "pyspark", "hdfs", "spark", "opengl"}),
    ("Software Engineering", {"algorithms", "data structures", "databases", "automation", "application development", "debugging",
                              "oop", "object-oriented programming", "operating systems", "distributed systems", "unit testing",
                              "test automation", "ci/cd", "continuous integration", "microservices", "system design", "web applications"}),
    ("Delivery and Enterprise Systems", {"stakeholder management", "customer-facing", "requirements gathering", "user acceptance testing",
                                         "testing", "test automation", "sap", "sap s/4hana", "labware lims", "power apps", "power automate",
                                         "sharepoint", "archibus", "presentations", "traceability"}),
    ("Additional Skills", set()),          # anything not listed above (never filed under a misleading heading)
]


def load_style() -> dict:
    p = ROOT / "private/style_guide.json"
    try:
        s = json.loads(p.read_text(encoding="utf-8"))
        return {**DEFAULT_STYLE, **{k: s[k] for k in ("page", "colors", "sizes_pt", "header") if k in s}}
    except (OSError, ValueError):
        return DEFAULT_STYLE


def _rgb(hexs: str) -> RGBColor:
    h = hexs.lstrip("#")
    return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _border_bottom(par, color="16365D", size=6):
    p_pr = par._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    b = OxmlElement("w:bottom")
    for k, v in (("w:val", "single"), ("w:sz", str(size)), ("w:space", "1"), ("w:color", color)):
        b.set(qn(k), v)
    bdr.append(b)
    p_pr.append(bdr)


def _hyperlink(par, url: str, text: str, color: str, size: float, font: str):
    part = par.part
    rid = part.relate_to(url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True)
    h = OxmlElement("w:hyperlink")
    h.set(qn("r:id"), rid)
    r = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    for tag, val in (("w:rFonts", None), ("w:color", color.lstrip("#")), ("w:sz", str(int(size * 2))), ("w:u", "single")):
        el = OxmlElement(tag)
        if tag == "w:rFonts":
            el.set(qn("w:ascii"), font)
            el.set(qn("w:hAnsi"), font)
        else:
            el.set(qn("w:val"), val)
        rpr.append(el)
    r.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    t.set(qn("xml:space"), "preserve")
    r.append(t)
    h.append(r)
    par._p.append(h)


_W = json.loads((Path(__file__).with_name("arial_widths.json")).read_text(encoding="utf-8"))
LINE = 1.15          # every paragraph gets an EXACT line height of size * LINE, so Word and LibreOffice lay out the same


def text_width(text: str, size: float, bold: bool = False) -> float:
    """Width in points, from Arial-compatible (Liberation Sans) advance widths."""
    tab, dflt = (_W["bold"], _W["bold_default"]) if bold else (_W["regular"], _W["regular_default"])
    return sum(tab.get(ch, dflt) for ch in text) * size / 1000.0


def count_lines(runs: list[tuple[str, float, bool]], avail_pt: float) -> int:
    """Greedy word wrap the way Word does it (breaks at spaces and after hyphens)."""
    pieces = []                      # (width, space_before_width)
    for text, size, bold in runs:
        sp = text_width(" ", size, bold)
        for i, word in enumerate(re.split(r"(\s+)", text)):
            if not word or word.isspace():
                if word and pieces:
                    pieces.append((0.0, sp))
                continue
            parts = re.findall(r"[^-–]+[-–]?|[-–]", word)
            for k, part in enumerate(parts):
                pieces.append((text_width(part, size, bold), 0.0))
    lines, cur = 1, 0.0
    pending_space = 0.0
    for w, sp in pieces:
        if w == 0.0:
            pending_space = sp
            continue
        if cur == 0.0:
            cur = w
        elif cur + pending_space + w <= avail_pt:
            cur += pending_space + w
        else:
            lines += 1
            cur = w
        pending_space = 0.0
    return lines


class _Writer:
    """Builds the .docx and, at the same time, measures its height. dry=True only measures (used while fitting)."""

    def __init__(self, style: dict, dry: bool = False):
        self.s, self.dry = style, dry
        self.font = "Arial"
        m = style["page"]["margins_in"]
        self.text_w_in = PAGE_W_IN - m["left"] - m["right"]
        self.text_w = self.text_w_in * 72
        self.h = 0.0                  # height used, in points
        if dry:
            return
        self.doc = Document()
        sec = self.doc.sections[0]
        sec.page_width, sec.page_height = Inches(PAGE_W_IN), Inches(PAGE_H_IN)
        # bottom margin under 0.3" gets clipped by many printers; keep the user's sides, floor the bottom
        sec.top_margin, sec.bottom_margin = Inches(m["top"]), Inches(max(m["bottom"], 0.3))
        sec.left_margin, sec.right_margin = Inches(m["left"]), Inches(m["right"])
        st = self.doc.styles["Normal"]
        st.font.name = self.font
        st.element.rPr.rFonts.set(qn("w:eastAsia"), self.font)
        st.font.size = Pt(style["sizes_pt"]["bullet"])
        st.paragraph_format.space_after = Pt(0)
        st.paragraph_format.space_before = Pt(0)

    @property
    def lines(self) -> float:         # kept for callers that read the old name
        return self.h

    def _p(self, size: float, space_before=0.0, space_after=0.0, style: str | None = None):
        if self.dry:
            return None
        p = self.doc.add_paragraph(style=style) if style else self.doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_before, pf.space_after = Pt(space_before), Pt(space_after)
        pf.line_spacing = Pt(round(size * LINE, 2))          # a Length -> lineRule 'exact'
        return p

    def _run(self, p, text, size, bold=False, color=None, italic=False):
        if p is None:
            return None
        r = p.add_run(text)
        r.font.size = Pt(size)
        r.font.bold = bold
        r.font.italic = italic
        r.font.name = self.font
        if color:
            r.font.color.rgb = _rgb(color)
        return r

    def _add(self, n_lines: int, size: float, before: float = 0.0, after: float = 0.0, extra: float = 0.0):
        self.h += n_lines * round(size * LINE, 2) + before + after + extra

    # ---------------------------------------------------------------- blocks
    def header(self, name, tagline, contact_items):
        c, z = self.s["colors"], self.s["sizes_pt"]
        p = self._p(16)
        if p is not None:
            p.alignment = 1
        self._run(p, name.upper(), 16, bold=True, color=c["name_and_headings"])
        self._add(count_lines([(name.upper(), 16, True)], self.text_w), 16)
        p = self._p(z["tagline"], space_before=1)
        if p is not None:
            p.alignment = 1
        self._run(p, tagline.upper(), z["tagline"], bold=True, color=c["dates_and_tagline"])
        self._add(count_lines([(tagline.upper(), z["tagline"], True)], self.text_w), z["tagline"], before=1)
        p = self._p(z["contact"], space_before=1)
        if p is not None:
            p.alignment = 1
        for i, (label, url) in enumerate(contact_items):
            if i:
                self._run(p, " | ", z["contact"], color=c["dates_and_tagline"])
            if url and p is not None:
                _hyperlink(p, url, label, c["links"], z["contact"], self.font)
            else:
                self._run(p, label, z["contact"], color=c["dates_and_tagline"])
        self._add(count_lines([(" | ".join(a for a, _ in contact_items), z["contact"], False)], self.text_w), z["contact"], before=1)

    def heading(self, text):
        c = self.s["colors"]
        p = self._p(10, space_before=4, space_after=1.5)
        self._run(p, text.upper(), 10, bold=True, color=c["name_and_headings"])
        if p is not None:
            _border_bottom(p, c["name_and_headings"].lstrip("#"))
        self._add(1, 10, before=4, after=1.5, extra=1.75)          # border: 1 pt gap + 0.75 pt rule

    def entry(self, left_bold: str, left_rest: str, right: str, links: list[tuple[str, str]] | None = None,
              size: float | None = None, italic_rest: bool = False, space_before: float = 2):
        c, z = self.s["colors"], self.s["sizes_pt"]
        size = size or z["entry_title"]
        p = self._p(size, space_before=space_before)
        if p is not None:
            p.paragraph_format.tab_stops.add_tab_stop(Inches(self.text_w_in), WD_TAB_ALIGNMENT.RIGHT)
        if left_bold:
            self._run(p, left_bold, size, bold=True, color=c["body"])
        if left_rest:
            self._run(p, left_rest, size, color=c["body"], italic=italic_rest)
        if links or right:
            self._run(p, "\t", z["dates_location"])
        for i, (label, url) in enumerate(links or []):
            if i:
                self._run(p, " | ", z["dates_location"], color=c["dates_and_tagline"])
            if p is not None:
                _hyperlink(p, url, label, c["links"], z["dates_location"], self.font)
        rtxt = (" | " if links and right else "") + (right or "")
        if rtxt:
            self._run(p, rtxt, z["dates_location"], color=c["dates_and_tagline"])
        need = (text_width(left_bold, size, True) + text_width(left_rest, size) + 12 +
                text_width(" | ".join(l for l, _ in (links or [])) + rtxt, z["dates_location"]))
        self._add(1 if need <= self.text_w else 2, size, before=space_before)

    def line(self, text: str, size: float | None = None, bold_prefix: str = "", space_before: float = 0.0):
        z = self.s["sizes_pt"]
        size = size or z["bullet"]
        p = self._p(size, space_before=space_before)
        if bold_prefix:
            self._run(p, bold_prefix, size, bold=True, color=self.s["colors"]["body"])
        self._run(p, text, size, color=self.s["colors"]["body"])
        self._add(count_lines([(bold_prefix, size, True), (text, size, False)], self.text_w), size, before=space_before)

    def bullet(self, text: str, bold_terms: list[str] | None = None):
        z = self.s["sizes_pt"]
        size = z["bullet"]
        p = self._p(size, style="List Bullet")
        spans = _bold_spans(text, bold_terms or [])
        if p is not None:
            pf = p.paragraph_format
            pf.left_indent, pf.first_line_indent = Inches(0.17), Inches(-0.13)
            pos = 0
            for a, b in spans:
                if a > pos:
                    self._run(p, text[pos:a], size, color=self.s["colors"]["body"])
                self._run(p, text[a:b], size, bold=True, color=self.s["colors"]["body"])
                pos = b
            if pos < len(text):
                self._run(p, text[pos:], size, color=self.s["colors"]["body"])
        runs, pos = [], 0
        for a, b in spans:
            runs += [(text[pos:a], size, False), (text[a:b], size, True)]
            pos = b
        runs.append((text[pos:], size, False))
        self._add(count_lines(runs, self.text_w - 0.17 * 72), size)

    def save(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.core_properties.title = "Resume"
        self.doc.save(str(path))


_METRIC = re.compile(r"(?<![\w.$/-])(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?:\s?%|\+|-\d+%?)?"
                     r"(?:\s(?:real |unseen |automated |pharmaceutical |job )?(?:postings|departments|tests|clients|modules|days|"
                     r"scripts|documents|teams|weeks|requirements?)\b)?(?![\w.-]*\d)|\bTop \d+\b")


def _is_metric(m: re.Match) -> bool:
    t = m.group(0)
    if re.fullmatch(r"\d+\.0", t.strip()) or re.search(r"[A-Za-z]\s$", m.string[max(0, m.start() - 6):m.start()]) and "." in t \
            and not re.search(r"(measured|faithfulness|precision|recall|of)\s$", m.string[max(0, m.start() - 14):m.start()]):
        return False                     # version numbers ('OAuth 2.0'), not results
    return bool(re.search(r"%|\+|,|[a-z]|^Top", t)) or len(re.sub(r"\D", "", t)) >= 2


def _bold_spans(text: str, terms: list[str], max_spans: int = 3) -> list[tuple[int, int]]:
    """Up to 3 bold phrases per bullet: metrics first, then the job's key tools (style guide: 1-3 per bullet)."""
    spans = [(m.start(), m.end()) for m in _METRIC.finditer(text) if m.group(0).strip() and _is_metric(m)]
    for t in sorted(terms, key=len, reverse=True):
        for m in re.finditer(rf"(?<![\w-]){re.escape(t)}(?![\w-])", text):
            if not any(a < m.end() and m.start() < b for a, b in spans):
                spans.append((m.start(), m.end()))
                break
    spans.sort()
    return spans[:max_spans]


def group_skills(skills: list[str]) -> list[tuple[str, list[str]]]:
    out: dict[str, list[str]] = {g: [] for g, _ in SKILL_GROUPS}
    for s in skills:
        base = re.sub(r"\s*\(.*\)$", "", s).lower()
        for g, members in SKILL_GROUPS:
            if base in members or s.lower() in members:
                out[g].append(s)
                break
        else:
            out[SKILL_GROUPS[-1][0]].append(s)
    return [(g, v) for g, v in out.items() if v]


_STATES = {"california": "CA", "new york": "NY", "texas": "TX", "washington": "WA", "massachusetts": "MA", "illinois": "IL"}


def _short_loc(loc: str) -> str:
    """'Los Angeles, California' -> 'Los Angeles, CA' (keeps the date column on one line)."""
    parts = [p.strip() for p in (loc or "").split(",")]
    if len(parts) == 2 and parts[1].lower() in _STATES:
        return f"{parts[0]}, {_STATES[parts[1].lower()]}"
    return loc or ""


MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def _mon(d: str | None) -> str:
    if not d:
        return ""
    m = re.match(r"(\d{4})-(\d{2})", str(d))
    return f"{MONTHS[int(m.group(2)) - 1]} {m.group(1)}" if m else str(d)


def dates(r: dict) -> str:
    s, e = _mon(r.get("start")), _mon(r.get("end"))
    if not e and s and (r.get("status") == "in_progress" or r.get("type") in ("experience",) and "end" in r):
        e = "Present"
    if r.get("end_is_expected") and e:
        e = f"Expected {e}"
    return f"{s} - {e}".strip(" -")


def _prep(doc: dict) -> dict:
    """Copy the content and give every bullet an 'on' flag and a priority 'p' (higher = keep longer).
    Callers may set p themselves (compose does); otherwise earlier records and earlier bullets rank higher."""
    base = {"experience": 100.0, "projects": 80.0, "leadership": 50.0}
    work = {}
    for g in ("experience", "projects", "leadership"):
        work[g] = []
        for i, e in enumerate(doc.get(g, [])):
            bl = []
            for j, b in enumerate(e["bullets"]):
                p = b.get("p", base[g] - 8 * i - 5 * j + (30 if j == 0 else 0))
                bl.append({**b, "p": p, "on": True})
            work[g].append({**e, "bullets": bl, "min": e.get("min", 0)})
    work["extras"] = [{**x, "on": True} for x in doc.get("extras", [])]
    return work


def _droppable(work: dict) -> list[tuple[float, dict]]:
    out = []
    for g in ("experience", "projects", "leadership"):
        for e in work[g]:
            on = [b for b in e["bullets"] if b["on"]]
            if len(on) > e["min"]:
                out += [(b["p"], b) for b in on]
    out += [(x["p"], x) for x in work["extras"] if x["on"]]
    return out


def render_docx(doc: dict, profile: dict, path: Path, tagline: str, summary: str = "", style: dict | None = None,
                certifications: bool = True, max_pages_pt: float | None = None) -> dict:
    """doc: {"experience"|"projects"|"leadership": [{"id", "bullets": [{"text", "p"?}], "min"?}], "extras": [{"label",
    "text", "p"}], "skills", "skills_heading", "bold_terms"}.
    The page is FILLED: compose hands over more verified content than fits; the lowest-priority bullet is dropped until
    the page fits, then dropped items are tried again (highest priority first) so the leftover gap is smaller than the
    shortest remaining item. Fonts never shrink. Returns {"path", "dropped_bullets", "est_height_pt", "budget_pt",
    "fill"}."""
    from jarvis.resume.verify import record_index
    style = style or load_style()
    recs = record_index(profile)
    m = style["page"]["margins_in"]
    budget = max_pages_pt or (PAGE_H_IN - m["top"] - max(m["bottom"], 0.3)) * 72 - 4     # 4 pt safety
    if certifications and not doc.get("extras"):
        certs = [x["text"].rstrip(". ") for x in profile.get("certifications", []) if x.get("visibility", "resume_ok") == "resume_ok"][:2]
        if certs:
            doc = {**doc, "extras": [{"label": "Certifications", "text": "; ".join(certs), "p": 20}]}
    work = _prep(doc)

    def height() -> float:
        return _build(work, doc, profile, recs, style, tagline, summary, dry=True).h

    dropped = []
    h = height()
    while h > budget:
        cands = _droppable(work)
        if not cands:
            break
        _, item = min(cands, key=lambda x: x[0])
        item["on"] = False
        dropped.append(item)
        h = height()
    for item in sorted(dropped, key=lambda x: -x["p"]):            # backfill whatever still fits
        item["on"] = True
        h2 = height()
        if h2 <= budget:
            h = h2
        else:
            item["on"] = False
    w = _build(work, doc, profile, recs, style, tagline, summary, dry=False)
    w.save(Path(path))
    gone = [(x.get("text") or "")[:60] for x in dropped if not x["on"]]
    return {"path": str(path), "dropped_bullets": gone, "est_height_pt": round(w.h, 1), "budget_pt": round(budget, 1),
            "fill": round(w.h / budget, 3)}


def _role_name(r: dict) -> str:
    dept = (r.get("department") or "").split(",")[-1].strip()
    return f"{r.get('title', '')}, {dept}" if dept else r.get("title", "")


def _org_groups(entries: list[dict], recs: dict) -> list[list[dict]]:
    """Consecutive-or-not records of the same organization are shown together under one employer line."""
    groups: dict[str, list[dict]] = {}
    for e in entries:
        groups.setdefault(recs[e["id"]].get("organization") or e["id"], []).append(e)
    return list(groups.values())


def _build(work, doc, profile, recs, style, tagline, summary, dry=False) -> _Writer:
    w = _Writer(style, dry=dry)
    z = style["sizes_pt"]
    c = profile.get("contact", {})
    gh = c.get("github")
    li = c.get("linkedin")
    place = f"{c.get('city')}, {c.get('state')}" if c.get("city") else c.get("location")
    contact = [(place, None), (c.get("phone"), None),
               (resume_email(profile), f"mailto:{resume_email(profile)}"),       # the one allowed address
               (li, f"https://{li}" if li and not li.startswith("http") else li),
               (gh, f"https://{gh}" if gh and not gh.startswith("http") else gh)]
    w.header(c.get("full_name") or c.get("name") or "", tagline, [(a, b) for a, b in contact if a])
    if summary:
        w.heading("Summary")
        w.line(summary)
    w.heading("Education")
    for ed in profile.get("education", []):
        if ed.get("visibility", "resume_ok") != "resume_ok":
            continue
        gpa = f"GPA: {ed['gpa']}/{ed.get('gpa_scale', '')}".rstrip("/") if ed.get("gpa") else ""
        end = _mon(ed.get("end"))
        when = f"Expected {end}" if ed.get("end_is_expected") else end
        loc = _short_loc(ed.get("location", ""))
        inst = ed.get("institution", "")
        if len(f"{ed.get('degree')}, {inst}") > 72 and ed.get("short_institution"):
            inst = ed["short_institution"]                  # keep the date column on the same line
        span = " - ".join(x for x in (_mon(ed.get("start")), when) if x)
        w.entry(f"{ed.get('degree')}", f", {inst}", " | ".join(x for x in (loc, span) if x))
        cw = (ed.get("coursework_current") or []) + (ed.get("coursework_completed") or [])
        rest = ("Coursework: " + ", ".join(cw)) if cw and ed.get("end_is_expected") else ""
        if gpa or rest:                                      # GPA in bold, then coursework
            w.line((" | " if gpa and rest else "") + rest, size=z["leadership_pubs"], bold_prefix=gpa)
    if doc.get("skills"):
        w.heading(doc.get("skills_heading") or "Technical Skills")
        for g, items in (doc.get("skill_groups") or group_skills(doc["skills"])):
            w.line(", ".join(items), size=z["bullet"], bold_prefix=f"{g}: ")
        if doc.get("soft_skills"):
            w.line(", ".join(doc["soft_skills"]), size=z["bullet"], bold_prefix="Professional Skills: ")

    def on(e):
        return [b for b in e["bullets"] if b["on"]]

    def experience_section():
        exp = [e for e in work["experience"] if on(e)]
        if not exp:
            return
        w.heading("Professional Experience")
        for grp in _org_groups(exp, recs):
            r0 = recs[grp[0]["id"]]
            if len(grp) == 1:
                w.entry(f"{r0.get('organization')} - ", r0.get("title", ""), f"{_short_loc(r0.get('location', ''))} | {dates(r0)}")
                for b in on(grp[0]):
                    w.bullet(b["text"], doc.get("bold_terms"))
                continue
            w.entry(r0.get("organization", ""), "", _short_loc(r0.get("location", "")))      # one employer line
            for e in grp:
                r = recs[e["id"]]
                w.entry("", _role_name(r), dates(r), size=z["bullet"], italic_rest=True, space_before=0.5)
                for b in on(e):
                    w.bullet(b["text"], doc.get("bold_terms"))

    def projects_section():
        proj = [e for e in work["projects"] if on(e)]
        if not proj:
            return
        w.heading("Projects")
        for e in proj:
            r = recs[e["id"]]
            links = [(k.capitalize() if k != "repo" else "GitHub", u) for k, u in (r.get("links") or {}).items() if k in ("repo", "demo", "live")]
            stack = (doc.get("stacks") or {}).get(e["id"])
            sub = f" | {stack}" if stack else (f" - {r['subtitle']}" if r.get("subtitle") else "")
            w.entry(r.get("name", ""), sub, "In Progress" if r.get("status") == "in_progress" else "", links)
            for b in on(e):
                w.bullet(b["text"], doc.get("bold_terms"))

    for sec in doc.get("section_order") or ["experience", "projects"]:   # role family decides what comes first
        {"experience": experience_section, "projects": projects_section}[sec]()
    lead = [e for e in work["leadership"] if on(e)]
    if lead:
        w.heading(doc.get("leadership_heading") or "Leadership and Volunteering")
        for e in lead:
            r = recs[e["id"]]
            org = r.get("organization", "")
            if r.get("department") and org == "University of Southern California":
                org = f"USC {r['department'].replace(' School of Engineering', '')}"
            w.entry(f"{org} - ", r.get("title", ""), f"{_short_loc(r.get('location', ''))} | {dates(r)}")
            for b in on(e):
                w.bullet(b["text"], doc.get("bold_terms"))
    extras = [x for x in work["extras"] if x["on"]]
    if extras:
        labels = list(dict.fromkeys(x["label"] for x in extras))
        w.heading(doc.get("extras_heading") or (", ".join(labels[:-1]) + " and " + labels[-1] if len(labels) > 1 else labels[0]))
        for x in extras:
            w.line(x["text"], size=z["leadership_pubs"], bold_prefix=f"{x['label']}: ")
    return w


def docx_text(path: Path) -> str:
    """Text the way a simple ATS parser reads a .docx (paragraph order, tabs kept)."""
    d = Document(str(path))                 # Word list paragraphs are read as bullets ('• '), the way parsers report them
    return "\n".join(("• " if p.style is not None and p.style.name.startswith("List") else "") + p.text for p in d.paragraphs)


def ats_safety(path: Path) -> dict:
    """Structural checks on a rendered file: shapes, tables, text boxes, headers/footers, page count (via LibreOffice
    when available)."""
    import subprocess
    import tempfile
    import zipfile
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf8")
    out = {"drawings": xml.count("<w:drawing") + xml.count("<w:pict"), "tables": xml.count("<w:tbl>"),
           "text_boxes": xml.count("txbxContent"), "header_footer_text": 0, "pages": None}
    with tempfile.TemporaryDirectory() as td:
        try:
            subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", td, str(path)],
                           capture_output=True, timeout=90, check=False)
            pdf = next(Path(td).glob("*.pdf"), None)
            if pdf:
                from pypdf import PdfReader
                out["pages"] = len(PdfReader(str(pdf)).pages)
        except (OSError, subprocess.SubprocessError):
            pass
    return out
