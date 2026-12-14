"""Agent 4, part 3: resume <-> job FIT model trained on public data (training/public/train_fit_model.py).

It answers a different question from the two gates: not "will an ATS parse and rank this" (ats_score) or
"is this an honest, well-written resume for the job" (quality_score) but "does this candidate look like a
Good / Potential / No fit for the role", learned from thousands of labelled resume-job pairs.
Used as an advisory signal (shown next to the gates, and used by Jarvis to rank jobs before building a
resume) - it is never a gate, because its labels come from public datasets, not from this user.

Inference is pure Python (a small multinomial logistic regression stored in fit_model.json), so the
Cloud Run image needs no ML libraries.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from jarvis.analysis.keywords import _scan, extract_job_keywords, match_resume

MODEL_FILE = Path(__file__).with_name("fit_model.json")
LABELS = ["No Fit", "Potential Fit", "Good Fit"]
_WORD = re.compile(r"[a-z][a-z0-9+#]{1,}")
STOP = set("""a about above after again all also am an and any are as at be because been being below between both but by can
could did do does doing down during each few for from further had has have having he her here hers herself him himself his how
i if in into is it its itself just me more most my myself no nor not now of off on once only or other our ours ourselves out
over own same she should so some such than that the their theirs them themselves then there these they this those through to
too under until up very was we were what when where which while who whom why will with you your yours yourself yourselves
experience work working job role team company skills ability strong including etc using use used new years year""".split())


def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in STOP]


@lru_cache(maxsize=1)
def _model() -> dict:
    return json.loads(MODEL_FILE.read_text())


def _tfidf_cosine(a: str, b: str, idf: dict[str, float], default_idf: float) -> float:
    va, vb = Counter(_tokens(a)), Counter(_tokens(b))
    wa = {t: (1 + math.log(c)) * idf.get(t, default_idf) for t, c in va.items()}
    wb = {t: (1 + math.log(c)) * idf.get(t, default_idf) for t, c in vb.items()}
    dot = sum(w * wb[t] for t, w in wa.items() if t in wb)
    na, nb = math.sqrt(sum(w * w for w in wa.values())), math.sqrt(sum(w * w for w in wb.values()))
    return dot / (na * nb) if na and nb else 0.0


FEATURES = ["hard_cov", "soft_cov", "required_cov", "jobscan_tier_cov", "log_matched_hard", "log_jd_hard",
            "skill_jaccard", "tfidf_cosine", "title_overlap", "log_resume_words", "emb_cosine"]


def emb_cosine(resume: str, jd: str) -> float:
    """Cosine of bge-small embeddings (same local model as the RAG index; texts truncated to 512 tokens)."""
    from jarvis.rag.store import embed
    a, b = embed([resume, jd])
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def fit_features(resume: str, jd: str, title: str = "", idf: dict | None = None, default_idf: float | None = None,
                 emb: float | None = None) -> dict:
    if idf is None:
        m = _model()
        idf, default_idf = m["idf"], m["default_idf"]
    if not title and jd.strip():
        title = jd.strip().splitlines()[0][:120]
    kws = [k for k in extract_job_keywords(jd, title) if not k.get("boilerplate_only")]
    mm = match_resume(resume, kws)
    hard = [k for k in mm if k["kind"] == "hard"]
    soft = [k for k in mm if k["kind"] == "soft"]
    req = [k for k in mm if k["required"]]
    js = [k for k in mm if k["tier"] == "jobscan"]
    w = lambda k: 1 + math.log(k["jd_count"])
    cov = lambda ks: sum(w(k) for k in ks if k["matched"]) / sum(w(k) for k in ks) if ks else 0.0
    rs = set(_scan(resume))
    jd_skills = {k["skill"] for k in mm}
    jacc = len(jd_skills & rs) / len(jd_skills | rs) if (jd_skills or rs) else 0.0
    tt = set(_tokens(title))
    rt = set(_tokens(resume))
    return {"hard_cov": cov(hard), "soft_cov": cov(soft), "required_cov": cov(req), "jobscan_tier_cov": cov(js),
            "log_matched_hard": math.log1p(sum(1 for k in hard if k["matched"])), "log_jd_hard": math.log1p(len(hard)),
            "skill_jaccard": jacc, "tfidf_cosine": _tfidf_cosine(resume, jd, idf, default_idf),
            "title_overlap": len(tt & rt) / len(tt) if tt else 0.0, "log_resume_words": math.log1p(len(resume.split())),
            "emb_cosine": emb if emb is not None else emb_cosine(resume, jd)}


def _predict_vector(raw: list[float]) -> dict[str, float]:
    """Class probabilities from raw feature values (standardised here)."""
    m = _model()
    x = [(v - mu) / sd if sd else 0.0 for v, mu, sd in zip(raw, m["mean"], m["scale"])]
    if m.get("kind") == "grad_boost":
        logits = list(m["baseline"])
        for it in m["trees"]:
            for c, nodes in enumerate(it):
                i = 0
                while not nodes[i][5]:
                    f, thr, left, right = nodes[i][:4]
                    i = left if x[f] <= thr else right
                logits[c] += nodes[i][4]
    else:
        logits = [b + sum(c * v for c, v in zip(row, x)) for row, b in zip(m["coef"], m["intercept"])]
    mx = max(logits)
    ex = [math.exp(z - mx) for z in logits]
    return {k: e / sum(ex) for k, e in zip(m["classes"], ex)}


def predict_fit(resume: str, jd: str, title: str = "") -> dict:
    """{'label': 'Good Fit', 'probabilities': {...}, 'fit_score': 0-100, 'features': {...}}"""
    f = fit_features(resume, jd, title)
    probs = _predict_vector([f[k] for k in FEATURES])
    score = 100 * (0.5 * probs.get("Potential Fit", 0) + probs.get("Good Fit", 0))
    return {"label": max(probs, key=probs.get), "probabilities": {k: round(v, 3) for k, v in probs.items()},
            "fit_score": round(score, 1), "features": {k: round(v, 3) for k, v in f.items()},
            "note": "Advisory: learned from public resume-job fit data, not a gate."}
