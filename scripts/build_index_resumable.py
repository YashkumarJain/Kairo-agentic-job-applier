"""Build (or continue building) the Chroma index in time-boxed runs.
Same chunks, ids and metadata as jarvis.rag.store.build_index, but chunks already in the collection are skipped,
so it can be re-run until it prints 'complete'.

Usage:  python scripts/build_index_resumable.py [SECONDS]     embed and store, time-boxed (repeat until "complete")
        python scripts/build_index_resumable.py --check       validate the corpus and count chunks; nothing is embedded
Needs requirements-train.txt (pandas, pyarrow) and data/public/jobs/tech9.parquet (shipped; source, license and
checksum in data/public/jobs/README.md). The deployed index has 7,765 chunks."""
import hashlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chromadb  # noqa: E402

from jarvis.rag.store import COLLECTION, EMBED_MODEL, INDEX_DIR, embed, playbook_docs, posting_docs, split_text  # noqa: E402

PARQUET = Path(__file__).resolve().parents[1] / "data/public/jobs/tech9.parquet"
SHA256 = "5f487b8805d78d2b274f1d4320abb2c47193c6178f56062b605caaf8247b0665"
EXPECTED_CHUNKS = 7765
if not PARQUET.exists():
    sys.exit(f"missing {PARQUET} - see data/public/jobs/README.md")
got = hashlib.sha256(PARQUET.read_bytes()).hexdigest()
print(f"corpus {PARQUET.name}: sha256 {'OK' if got == SHA256 else 'MISMATCH ' + got}", flush=True)
check_only = "--check" in sys.argv
budget = float(next((a for a in sys.argv[1:] if not a.startswith("--")), 160))
t0 = time.time()
ids, docs, metas = [], [], []
for source in (playbook_docs(), posting_docs()):
    for doc_id, head, body, meta in source:
        for j, ch in enumerate(split_text(body) if meta["kind"] == "job_posting" else [body]):
            ids.append(hashlib.sha1(f"{doc_id}#{j}".encode()).hexdigest()[:16])
            docs.append(f"{head}\n{ch}")
            metas.append({**meta, "chunk": j, "chunk_id": f"{doc_id}#c{j}"})
if check_only:
    kinds = {}
    for m in metas:
        kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
    ok = len(ids) == EXPECTED_CHUNKS and got == SHA256
    print(f"{len(ids)} chunks ({kinds}); expected {EXPECTED_CHUNKS}: {'OK' if ok else 'DIFFERENT'}", flush=True)
    sys.exit(0 if ok else 1)
client = chromadb.PersistentClient(path=str(INDEX_DIR))
col = client.get_or_create_collection(COLLECTION, metadata={"hnsw:space": "cosine", "embed_model": EMBED_MODEL})
have = set()
for off in range(0, col.count(), 5000):
    have |= set(col.get(limit=5000, offset=off, include=[])["ids"])
todo = [i for i, x in enumerate(ids) if x not in have]
print(f"{len(ids)} chunks total, {len(have)} already indexed, {len(todo)} to go", flush=True)
for s in range(0, len(todo), 64):
    if time.time() - t0 > budget:
        break
    b = todo[s:s + 64]
    col.add(ids=[ids[i] for i in b], documents=[docs[i] for i in b], metadatas=[metas[i] for i in b],
            embeddings=embed([docs[i] for i in b]))
n = col.count()
print(f"indexed {n}/{len(ids)}", "complete" if n >= len(ids) else "partial", flush=True)
