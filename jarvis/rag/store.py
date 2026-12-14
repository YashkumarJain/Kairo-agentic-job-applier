"""RAG pipeline: ingestion (load -> chunk -> embed), storage (Chroma), retrieval (top-k with citations).

Corpus ("Jarvis career knowledge base"):
- 863 real U.S. tech job postings from 187 employers on 9 ATSs (makenomistakes/tech-job-postings-9-ats,
  CC BY 4.0, snapshot 2026-09-22) - answers questions like "which companies ask for PyTorch and sponsor visas";
- the Jarvis playbook (corpus/playbook/*.md) - how ATS matching, eligibility screening, discovery and the
  quality gates work, written from the project's own calibration results.
Chunking: postings are split on paragraph boundaries into ~900-character chunks with 150 characters of overlap,
each prefixed with "Company | Title | Location" so a chunk is self-describing; playbook files split on '##' headings.
Embeddings: BAAI/bge-small-en-v1.5 (384-d) run locally through fastembed/ONNX - no embedding API cost.
"""
from __future__ import annotations

import hashlib
import os
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INDEX_DIR = Path(os.environ.get("CHROMA_PERSIST_DIR", ROOT / "chroma_index"))
COLLECTION = "career_kb"
EMBED_MODEL = os.environ.get("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
MODEL_CACHE = Path(os.environ.get("EMBED_CACHE_DIR", ROOT / "models"))
CHUNK, OVERLAP = 900, 150
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "   # bge retrieval instruction

TECH_TITLE = re.compile(r"software|machine learning|\bml\b|\bai\b|data (?:scien|engineer|analy)|backend|frontend|full[- ]stack|"
                        r"intern|new grad|forward deployed|platform|infrastructure|devops|security engineer|research engineer|"
                        r"applied scien", re.I)


@lru_cache(maxsize=1)
def embedder():
    from fastembed import TextEmbedding
    return TextEmbedding(EMBED_MODEL, cache_dir=str(MODEL_CACHE))


def embed(texts: list[str], query: bool = False) -> list[list[float]]:
    texts = [QUERY_PREFIX + t for t in texts] if query else texts
    return [v.tolist() for v in embedder().embed(texts, batch_size=32)]


def split_text(text: str, size: int = CHUNK, overlap: int = OVERLAP) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=[-•*] )", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size:                       # very long paragraph: hard split on sentence ends
            cut = p.rfind(". ", 0, size)
            cut = cut + 1 if cut > size // 2 else size
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(p[:cut].strip())
            p = p[max(0, cut - overlap):].strip()
        if len(cur) + len(p) + 1 > size and cur:
            chunks.append(cur)
            cur = cur[-overlap:].split(" ", 1)[-1] + "\n" + p
        else:
            cur = (cur + "\n" + p).strip()
    if cur:
        chunks.append(cur)
    return chunks


def posting_docs(limit: int | None = None):
    import pandas as pd
    t = pd.read_parquet(ROOT / "data/public/jobs/tech9.parquet")
    t = t[(t.country == "US") & (t.description_text.str.len() > 800) & t.title.str.contains(TECH_TITLE)]
    t = t.drop_duplicates(["company", "title", "location_raw"])
    if limit:
        t = t.head(limit)
    for r in t.itertuples(index=False):
        head = f"{r.company} | {r.title} | {r.location_raw or 'location not stated'}"
        doc_id = f"posting:{r.ats}:{r.company_slug}:{r.job_id}"
        meta = {"source": doc_id, "kind": "job_posting", "company": r.company, "title": r.title,
                "location": r.location_raw or "", "ats": r.ats, "url": r.apply_url or r.source_url or "",
                "posted": str(r.posted_at or ""), "license": "CC BY 4.0 (makenomistakes/tech-job-postings-9-ats)"}
        yield doc_id, head, r.description_text, meta


def playbook_docs():
    for p in sorted((ROOT / "corpus/playbook").glob("*.md")):
        text = p.read_text(encoding="utf-8")
        title = text.splitlines()[0].lstrip("# ").strip()
        for i, sec in enumerate(re.split(r"\n(?=## )", text)):
            heading = sec.splitlines()[0].lstrip("# ").strip()
            yield f"playbook:{p.stem}#{i}", f"Jarvis playbook | {title} | {heading}", sec, {
                "source": f"playbook:{p.stem}", "kind": "playbook", "title": title, "section": heading,
                "url": f"/docs/playbook/{p.name}", "company": "", "location": "", "ats": "", "posted": "",
                "license": "project documentation"}


def build_index(limit: int | None = None, log=print) -> dict:
    import chromadb
    client = chromadb.PersistentClient(path=str(INDEX_DIR))
    try:
        client.delete_collection(COLLECTION)
    except Exception:
        pass
    col = client.create_collection(COLLECTION, metadata={"hnsw:space": "cosine", "embed_model": EMBED_MODEL})
    ids, docs, metas = [], [], []
    n_docs = 0
    for source in (playbook_docs(), posting_docs(limit)):
        for doc_id, head, body, meta in source:
            n_docs += 1
            for j, ch in enumerate(split_text(body) if meta["kind"] == "job_posting" else [body]):
                ids.append(hashlib.sha1(f"{doc_id}#{j}".encode()).hexdigest()[:16])
                docs.append(f"{head}\n{ch}")
                metas.append({**meta, "chunk": j, "chunk_id": f"{doc_id}#c{j}"})
    log(f"{n_docs} documents -> {len(docs)} chunks; embedding with {EMBED_MODEL}")
    for i in range(0, len(docs), 256):
        col.add(ids=ids[i:i + 256], documents=docs[i:i + 256], metadatas=metas[i:i + 256],
                embeddings=embed(docs[i:i + 256]))
        log(f"  indexed {min(i + 256, len(docs))}/{len(docs)}")
    return {"documents": n_docs, "chunks": len(docs)}


@lru_cache(maxsize=1)
def collection():
    import chromadb
    return chromadb.PersistentClient(path=str(INDEX_DIR)).get_collection(COLLECTION)


@lru_cache(maxsize=1)
def companies() -> dict[str, str]:
    """lower-case company name -> stored name, for metadata-filtered retrieval when a question names an employer."""
    col, out = collection(), {}
    for off in range(0, col.count(), 5000):
        for m in col.get(limit=5000, offset=off, include=["metadatas"])["metadatas"]:
            if m.get("company"):
                out[m["company"].lower()] = m["company"]
    return out


def companies_in(text: str) -> list[str]:
    low = text.lower()
    return [name for key, name in companies().items() if len(key) >= 3 and re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", low)]


def retrieve(query: str, k: int = 6, kind: str | None = None, company: str | None = None) -> list[dict]:
    """Top-k chunks with their citation ids. kind: 'job_posting' | 'playbook' | None; company: exact stored name."""
    conds = [c for c in ({"kind": kind} if kind else None, {"company": company} if company else None) if c]
    where = None if not conds else conds[0] if len(conds) == 1 else {"$and": conds}
    res = collection().query(query_embeddings=embed([query], query=True), n_results=k, where=where)
    out = []
    for i, (doc, meta, dist) in enumerate(zip(res["documents"][0], res["metadatas"][0], res["distances"][0]), start=1):
        out.append({"ref": f"S{i}", "text": doc, "score": round(1 - dist, 4), **meta})
    return out


def _contains(term: str) -> dict:
    """Chroma's $contains is case-sensitive: match the common spellings of one term."""
    vs = list(dict.fromkeys([term, term.lower(), term.capitalize(), term.title(), term.upper()]))
    return {"$contains": vs[0]} if len(vs) == 1 else {"$or": [{"$contains": v} for v in vs]}


def retrieve_all_terms(query: str, terms: list[str], k: int = 6, kind: str | None = "job_posting") -> dict:
    """Agentic-RAG tool (Kairo, 2026-11-27): postings whose text contains EVERY term (in any of its chunks), ranked by
    the query. A plain vector search cannot answer "which postings mention both PyTorch and visa sponsorship" because the
    two facts sit in different ~900-character chunks of one posting. Returns, per posting, the chunk that shows each term,
    so every condition can be cited. -> {"postings": n_matching, "chunks": [...]}"""
    terms = [t.strip() for t in terms if t and t.strip()][:4]
    col = collection()
    where = {"kind": kind} if kind else None
    by_term: dict[str, dict[str, list]] = {}
    for t in terms:
        got = col.get(where=where, where_document=_contains(t), include=["metadatas", "documents"], limit=4000)
        m: dict[str, list] = {}
        for doc, meta in zip(got["documents"], got["metadatas"]):
            m.setdefault(meta.get("source"), []).append((doc, meta))
        by_term[t] = m
    if not terms:
        return {"postings": 0, "chunks": []}
    common = set.intersection(*[set(v) for v in by_term.values()]) if by_term else set()
    if not common:
        return {"postings": 0, "chunks": [], "per_term": {t: len(v) for t, v in by_term.items()}}
    res = col.query(query_embeddings=embed([query], query=True), n_results=min(k * 4, 60),
                    where={"source": {"$in": sorted(common)[:500]}})
    order = list(dict.fromkeys(m.get("source") for m in res["metadatas"][0]))[:k]
    out = []
    for src in order:
        seen = set()
        for t in terms:
            doc, meta = by_term[t][src][0]
            if meta.get("chunk_id") in seen:
                continue
            seen.add(meta.get("chunk_id"))
            out.append({"ref": f"S{len(out) + 1}", "text": doc, "score": 1.0, "matched_terms": [x for x in terms if x.lower() in doc.lower()], **meta})
    return {"postings": len(common), "chunks": out, "per_term": {t: len(v) for t, v in by_term.items()}}


if __name__ == "__main__":
    import sys
    print(build_index(int(sys.argv[1]) if len(sys.argv) > 1 else None))
