"""Automated RAG evaluation (Ragas) + abstention accuracy + latency.

Usage:
  python eval/run_eval.py --api http://localhost:8080 --top-k 5 --label A_c512_o10_k5
Needs: LLM_API_KEY (judge LLM, OpenAI-compatible; Groq by default) in the environment.
Outputs results/eval/<label>.json and <label>_per_question.csv
"""
import argparse
import json
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pandas as pd

ABSTAIN_PREFIX = "I don't have enough information"


def ask(api, q, top_k):
    t = time.perf_counter()
    for attempt in range(4):
        try:
            r = httpx.post(f"{api}/query", json={"question": q["question"], "top_k": top_k}, timeout=90)
            if r.status_code == 200:
                d = r.json()
                return {**q, "response": d["answer"], "contexts": d.get("contexts", []),
                        "abstained": d["abstained"] or d["answer"].startswith(ABSTAIN_PREFIX),
                        "latency_s": time.perf_counter() - t, "sources": d.get("sources", [])}
        except httpx.HTTPError:
            pass
        time.sleep(2 ** attempt)  # bounded backoff (LLM rate limits)
    return {**q, "response": "", "contexts": [], "abstained": False, "error": True,
            "latency_s": time.perf_counter() - t, "sources": []}


def ragas_scores(rows):
    from langchain_community.embeddings import FastEmbedEmbeddings
    from langchain_openai import ChatOpenAI
    from ragas import EvaluationDataset, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import (AnswerCorrectness, Faithfulness, LLMContextPrecisionWithReference,
                               LLMContextRecall, ResponseRelevancy)
    from ragas.run_config import RunConfig

    llm = LangchainLLMWrapper(ChatOpenAI(
        model=os.getenv("JUDGE_MODEL", "llama-3.3-70b-versatile"),
        base_url=os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
        api_key=os.environ["LLM_API_KEY"], temperature=0))
    emb = LangchainEmbeddingsWrapper(FastEmbedEmbeddings(model_name="BAAI/bge-small-en-v1.5"))
    ds = EvaluationDataset.from_list([{
        "user_input": r["question"], "response": r["response"],
        "retrieved_contexts": r["contexts"] or [""], "reference": r["reference_answer"]} for r in rows])
    res = evaluate(ds, metrics=[Faithfulness(), ResponseRelevancy(), LLMContextPrecisionWithReference(),
                                LLMContextRecall(), AnswerCorrectness()],
                   llm=llm, embeddings=emb,
                   run_config=RunConfig(max_workers=int(os.getenv("EVAL_WORKERS", "4")), timeout=180))
    return res.to_pandas()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8080")
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--label", default="default")
    ap.add_argument("--workers", type=int, default=4, help="parallel query workers")
    ap.add_argument("--questions", default=str(Path(__file__).with_name("questions.json")))
    a = ap.parse_args()

    qs = json.load(open(a.questions))
    with ThreadPoolExecutor(a.workers) as ex:
        rows = list(ex.map(lambda q: ask(a.api, q, a.top_k), qs))

    answerable = [r for r in rows if not r["expect_abstain"] and r["reference_answer"] != "TODO_FROM_PDF"]
    neg = [r for r in rows if r["expect_abstain"]]
    lat = [r["latency_s"] for r in rows if not r.get("error")]
    summary = {
        "label": a.label, "top_k": a.top_k, "n_questions": len(rows),
        "errors": sum(1 for r in rows if r.get("error")),
        "avg_latency_s": statistics.mean(lat) if lat else None,
        "p95_latency_s": sorted(lat)[int(0.95 * (len(lat) - 1))] if lat else None,
        "abstention_accuracy_unanswerable": _acc(neg, "unanswerable"),
        "abstention_accuracy_irrelevant": _acc(neg, "irrelevant"),
        "false_abstention_rate": sum(r["abstained"] for r in answerable) / max(len(answerable), 1),
    }
    if answerable and os.getenv("LLM_API_KEY"):
        df = ragas_scores(answerable)
        for col in ["faithfulness", "answer_relevancy", "llm_context_precision_with_reference",
                    "context_recall", "answer_correctness"]:
            if col in df:
                summary[col] = float(df[col].mean(skipna=True))
        per_cat = pd.DataFrame(answerable)[["id", "category"]].join(df)
        summary["by_category"] = per_cat.groupby("category").mean(numeric_only=True).round(3).to_dict("index")
    else:
        df = pd.DataFrame()
    out = Path("results/eval"); out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).drop(columns=["contexts"]).to_csv(out / f"{a.label}_per_question.csv", index=False)
    if not df.empty:
        df.to_csv(out / f"{a.label}_ragas.csv", index=False)
    json.dump(summary, open(out / f"{a.label}.json", "w"), indent=2)
    print(json.dumps(summary, indent=2))


def _acc(rows, cat):
    sub = [r for r in rows if r["category"] == cat]
    return sum(r["abstained"] for r in sub) / len(sub) if sub else None


if __name__ == "__main__":
    main()
