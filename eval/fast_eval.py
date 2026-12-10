"""Rate-limit-friendly RAG evaluation (Ragas-equivalent metrics).
retrieval mode : hit@k, precision@k, MRR vs. manually referenced source pages (no LLM).
generation mode: abstention accuracy, answer correctness (semantic similarity to reference),
                 answer relevancy (question-answer similarity), faithfulness (answer sentences
                 supported by retrieved context), latency. Embeddings: bge-small-en-v1.5."""
import argparse, json, re, statistics, time
from pathlib import Path
import httpx, numpy as np

ROOT = Path(__file__).resolve().parent.parent
QS = json.load(open(ROOT / "eval/questions.json"))
OUT = ROOT / "results/eval"; OUT.mkdir(parents=True, exist_ok=True)

def refs(q):
    out = []
    for r in q["source_refs"]:
        m = re.match(r"(\S+\.pdf)\s*(.*)", r)
        if not m: continue
        pages = set()
        for a, b in re.findall(r"p(\d+)(?:-(\d+))?", m.group(2)):
            pages.update(range(int(a), int(b or a) + 1))
        out.append((m.group(1), pages))
    return out

def rel(src, ref):
    return any(src.get("source") == f and (not ps or src.get("page") in ps) for f, ps in ref)

def post(api, body, tries=8):
    for i in range(tries):
        try:
            r = httpx.post(f"{api}/query", json=body, timeout=120)
            if r.status_code == 200: return r.json()
        except httpx.HTTPError: pass
        time.sleep(min(60, 5 * (i + 1)))
    return None

def retrieval(api, label, ks=(3, 5, 8)):
    ans = [q for q in QS if not q["expect_abstain"]]
    res = {"label": label}
    for k in ks:
        hits, precs, rr, lat = [], [], [], []
        for q in ans:
            d = post(api, {"question": q["question"], "top_k": k, "retrieve_only": True})
            if not d: continue
            ref = refs(q); flags = [rel(s, ref) for s in d["sources"]]
            hits.append(any(flags)); precs.append(sum(flags) / max(len(flags), 1))
            rr.append(next((1 / (i + 1) for i, f in enumerate(flags) if f), 0))
            lat.append(d["latency_ms"]["retrieval"])
        res[f"k{k}"] = {"hit_rate": round(np.mean(hits), 3), "precision": round(np.mean(precs), 3),
                        "mrr": round(np.mean(rr), 3), "avg_retrieval_ms": round(np.mean(lat), 1), "n": len(hits)}
    json.dump(res, open(OUT / f"retrieval_{label}.json", "w"), indent=2); print(json.dumps(res, indent=2))

def generation(api, label, k, pace):
    from fastembed import TextEmbedding
    m = TextEmbedding("BAAI/bge-small-en-v1.5")
    emb = lambda xs: np.array(list(m.embed(xs)))
    cos = lambda a, b: float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))
    rows = []
    for q in QS:
        t = time.perf_counter()
        d = post(api, {"question": q["question"], "top_k": k})
        lat = time.perf_counter() - t
        if not d:
            rows.append({**q, "error": True}); continue
        r = {"id": q["id"], "category": q["category"], "expect_abstain": q["expect_abstain"],
             "abstained": d["abstained"], "latency_s": lat, "llm_ms": d["latency_ms"].get("llm"),
             "answer": d["answer"]}
        if not q["expect_abstain"] and not d["abstained"]:
            a, ref, qq = emb([d["answer"], q["reference_answer"], q["question"]])
            r["answer_correctness"] = cos(a, ref); r["answer_relevancy"] = cos(a, qq)
            sents = [s for s in re.split(r"(?<=[.!?])\s+", re.sub(r"\[\d+\]", "", d["answer"])) if len(s) > 15]
            if sents and d["contexts"]:
                S, C = emb(sents), emb(d["contexts"])
                sim = (S / np.linalg.norm(S, axis=1, keepdims=True)) @ (C / np.linalg.norm(C, axis=1, keepdims=True)).T
                r["faithfulness"] = float((sim.max(axis=1) >= 0.6).mean())
        rows.append(r); print(r["id"], r["category"], "abstained" if r["abstained"] else "answered", f"{lat:.1f}s", flush=True)
        json.dump(rows, open(OUT / f"generation_{label}_rows.json", "w"), indent=1)
        time.sleep(pace)
    ok = [r for r in rows if not r.get("error")]
    ans = [r for r in ok if not r["expect_abstain"]]
    g = lambda key: round(statistics.mean([r[key] for r in ans if key in r]), 3) if any(key in r for r in ans) else None
    summ = {"label": label, "top_k": k, "n": len(rows), "errors": len(rows) - len(ok),
            "answer_correctness": g("answer_correctness"), "answer_relevancy": g("answer_relevancy"),
            "faithfulness": g("faithfulness"),
            "false_abstention_rate": round(sum(r["abstained"] for r in ans) / max(len(ans), 1), 3),
            "abstention_acc_unanswerable": round(statistics.mean([r["abstained"] for r in ok if r["category"] == "unanswerable"] or [0]), 3),
            "abstention_acc_irrelevant": round(statistics.mean([r["abstained"] for r in ok if r["category"] == "irrelevant"] or [0]), 3),
            "avg_latency_s": round(statistics.mean([r["latency_s"] for r in ok]), 2),
            "p95_latency_s": round(sorted(r["latency_s"] for r in ok)[int(.95 * (len(ok) - 1))], 2)}
    json.dump(summ, open(OUT / f"generation_{label}.json", "w"), indent=2); print(json.dumps(summ, indent=2))

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["retrieval", "generation"]); ap.add_argument("--label", default="baseline")
    ap.add_argument("--api", default="http://localhost:8080"); ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--pace", type=float, default=4)
    a = ap.parse_args()
    retrieval(a.api, a.label) if a.mode == "retrieval" else generation(a.api, a.label, a.top_k, a.pace)
