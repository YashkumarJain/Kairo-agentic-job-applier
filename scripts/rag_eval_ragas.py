"""Step 2 of the RAG evaluation: score docs/eval/rag_runs.json with RAGAS (faithfulness, answer relevancy,
context precision, context recall). Run in a separate venv with ragas==0.4.3 (it pins an older langchain).
Judge LLM: NVIDIA Nemotron 3 Nano Omni 30B - a model that is NOT used anywhere on the answer path, to limit self-bias\n(Groq Qwen was tried first but its free-tier rate limits timed RAGAS out).
Embeddings (answer relevancy): the same local bge-small model as the index.
Resumable in batches: python scripts/rag_eval_ragas.py [BATCH]"""
import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
import ragas.metrics as M  # noqa: E402
from langchain_core.embeddings import Embeddings  # noqa: E402
from langchain_openai import ChatOpenAI  # noqa: E402
from ragas import EvaluationDataset, RunConfig, evaluate  # noqa: E402
from ragas.embeddings import LangchainEmbeddingsWrapper  # noqa: E402
from ragas.llms import LangchainLLMWrapper  # noqa: E402

JUDGE = os.environ.get("RAGAS_JUDGE_MODEL", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning")
RUNS = json.loads((ROOT / "docs/eval/rag_runs.json").read_text())
OUT = ROOT / "docs/eval/ragas_scores.final.json"

llm = LangchainLLMWrapper(ChatOpenAI(model=JUDGE, base_url="https://integrate.api.nvidia.com/v1", api_key=os.environ["NVIDIA_API_KEY"],
                                     temperature=0, max_tokens=2048, timeout=120, max_retries=3,
                                     extra_body={"chat_template_kwargs": {"enable_thinking": False}}))


class BGE(Embeddings):
    """bge-small via fastembed (same model as the index); exposes `model` as a string for ragas' usage tracking."""
    model = "BAAI/bge-small-en-v1.5"

    def __init__(self):
        from fastembed import TextEmbedding
        self._m = TextEmbedding(self.model, cache_dir=os.environ.get("EMBED_CACHE_DIR"))

    def embed_documents(self, texts):
        return [v.tolist() for v in self._m.embed(texts)]

    def embed_query(self, text):
        return self.embed_documents([text])[0]


emb = LangchainEmbeddingsWrapper(BGE())
METRICS = [M._Faithfulness(), M._ResponseRelevancy(strictness=1), M._LLMContextPrecisionWithReference(), M._LLMContextRecall()]

batch = int(sys.argv[1]) if len(sys.argv) > 1 else 4
done = json.loads(OUT.read_text()) if OUT.exists() else {"judge": JUDGE, "rows": []}
have = {r["id"] for r in done["rows"]}
todo = [r for r in RUNS if r["id"] not in have][:batch]
if todo:
    ds = EvaluationDataset.from_list([{"user_input": r["question"], "response": r["answer"], "retrieved_contexts": r["contexts"] or [""],
                                       "reference": r["reference"]} for r in todo])
    t0 = time.time()
    res = evaluate(ds, metrics=METRICS, llm=llm, embeddings=emb, run_config=RunConfig(timeout=150, max_workers=3, max_retries=6, max_wait=30),
                   show_progress=False, raise_exceptions=False)
    df = res.to_pandas()
    for r, (_, row) in zip(todo, df.iterrows()):
        if all(row[k] != row[k] for k in ("faithfulness", "answer_relevancy", "llm_context_precision_with_reference", "context_recall")):
            print("all metrics failed for", r["id"], "- not saved, will retry")
            continue
        done["rows"].append({"id": r["id"], **{k: (None if row[k] != row[k] else round(float(row[k]), 4)) for k in
                                               ("faithfulness", "answer_relevancy", "llm_context_precision_with_reference", "context_recall")}})
    OUT.write_text(json.dumps(done, indent=1))
    print(f"scored {len(todo)} in {time.time() - t0:.0f}s")
rows = done["rows"]
means = {k: round(sum(r[k] for r in rows if r[k] is not None) / max(1, sum(r[k] is not None for r in rows)), 4)
         for k in ("faithfulness", "answer_relevancy", "llm_context_precision_with_reference", "context_recall")}
print(f"{len(rows)}/{len(RUNS)} rows", means)


# --fill: re-score only the metrics that failed (provider 503s) for rows that already exist
if "--fill" in sys.argv:
    names = {"faithfulness": M._Faithfulness(), "answer_relevancy": M._ResponseRelevancy(strictness=1),
             "llm_context_precision_with_reference": M._LLMContextPrecisionWithReference(), "context_recall": M._LLMContextRecall()}
    by_id = {r["id"]: r for r in RUNS}
    t0 = time.time()
    for row in done["rows"]:
        missing = [k for k, v in row.items() if k != "id" and v is None]
        if not missing or time.time() - t0 > 120:
            continue
        r = by_id[row["id"]]
        ds = EvaluationDataset.from_list([{"user_input": r["question"], "response": r["answer"], "retrieved_contexts": r["contexts"] or [""],
                                           "reference": r["reference"]}])
        res = evaluate(ds, metrics=[names[k] for k in missing], llm=llm, embeddings=emb,
                       run_config=RunConfig(timeout=120, max_workers=2, max_retries=6, max_wait=30), show_progress=False, raise_exceptions=False)
        got = res.to_pandas().iloc[0]
        for k in missing:
            if got[k] == got[k]:
                row[k] = round(float(got[k]), 4)
        OUT.write_text(json.dumps(done, indent=1))
        print("filled", row)
    left = sum(1 for row in done["rows"] for k, v in row.items() if v is None)
    print("missing metric values left:", left)
