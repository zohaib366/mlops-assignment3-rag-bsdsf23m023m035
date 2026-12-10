"""API gateway: public entry point. Orchestrates retrieval -> abstention check -> generation."""
import hashlib
import json
import os
import socket
import time

from fastapi import FastAPI, HTTPException
from prometheus_client import Counter
from pydantic import BaseModel, Field

from common.http import post_json
from common.obs import STAGE_LATENCY, SERVICE, instrument, log

RETRIEVAL_URL = os.getenv("RETRIEVAL_URL", "http://lb/retrieval/retrieve")
GENERATION_URL = os.getenv("GENERATION_URL", "http://lb/generation/generate")
MIN_SCORE = float(os.getenv("MIN_SCORE", "0.55"))  # abstain below this similarity
ABSTAIN = "I don't have enough information in the provided policy documents to answer this."

app = FastAPI(title="ClaimWise RAG API", version="1.0",
              description="Insurance policy question answering over UBL Insurers policy wordings.")
logger = instrument(app)
QUERIES = Counter("rag_queries_total", "RAG queries", ["service", "outcome"])

_cache = None
if os.getenv("REDIS_URL"):
    import redis.asyncio as redis
    _cache = redis.from_url(os.getenv("REDIS_URL"))


class QueryReq(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    top_k: int | None = Field(default=None, ge=1, le=20)
    retrieve_only: bool = False   # evaluation: return retrieved chunks without calling the LLM
    retrieve_only: bool = False   # evaluation: return retrieved chunks without calling the LLM


@app.post("/query")
async def query(req: QueryReq):
    t0 = time.perf_counter()
    key = None
    if _cache:
        key = "q:" + hashlib.sha256(f"{req.question}|{req.top_k}".encode()).hexdigest()
        try:
            hit = await _cache.get(key)
            if hit:
                QUERIES.labels(SERVICE, "cache_hit").inc()
                return {**json.loads(hit), "cached": True}
        except Exception:
            pass
    try:
        r = await post_json(RETRIEVAL_URL, {"query": req.question, "top_k": req.top_k})
    except Exception as e:
        QUERIES.labels(SERVICE, "error").inc()
        log(logger, 40, "retrieval_failed", error=str(e))
        raise HTTPException(503, "Retrieval unavailable, please retry")
    chunks = r["chunks"]
    sources = [{"doc_id": c.get("doc_id"), "source": c.get("source"), "page": c.get("page"),
                "section": c.get("section"), "score": round(c["score"], 4)} for c in chunks]
    contexts = [c.get("text", "") for c in chunks]
    t1 = time.perf_counter()
    if req.retrieve_only:
        return {"sources": sources, "contexts": contexts, "latency_ms": {"retrieval": (t1 - t0) * 1000}}

    if not chunks or chunks[0]["score"] < MIN_SCORE:
        QUERIES.labels(SERVICE, "abstained").inc()
        log(logger, 20, "abstained", reason="low_retrieval_score",
            top_score=chunks[0]["score"] if chunks else None)
        return {"answer": ABSTAIN, "abstained": True, "sources": [], "contexts": contexts,
                "latency_ms": {"total": (t1 - t0) * 1000, "retrieval": (t1 - t0) * 1000}}
    try:
        g = await post_json(GENERATION_URL, {"question": req.question, "chunks": chunks})
    except Exception as e:
        QUERIES.labels(SERVICE, "error").inc()
        log(logger, 40, "generation_failed", error=str(e))
        raise HTTPException(503, "Answer generation temporarily unavailable, please retry")
    t2 = time.perf_counter()
    STAGE_LATENCY.labels(SERVICE, "end_to_end").observe(t2 - t0)
    QUERIES.labels(SERVICE, "abstained" if g["abstained"] else "answered").inc()
    out = {
        "answer": g["answer"], "abstained": g["abstained"],
        "sources": [] if g["abstained"] else sources, "contexts": contexts,
        "tokens": {"input": g["tokens_in"], "output": g["tokens_out"]},
        "latency_ms": {"total": (t2 - t0) * 1000, "retrieval": (t1 - t0) * 1000,
                       "embed": r["embed_ms"], "search": r["search_ms"], "llm": g["llm_ms"]},
        "gateway_replica": socket.gethostname(),
    }
    log(logger, 20, "answered", total_ms=round((t2 - t0) * 1000, 1),
        doc_ids=sorted({s["doc_id"] for s in sources}), abstained=g["abstained"])
    if _cache and key:
        try:
            await _cache.set(key, json.dumps(out), ex=3600)
        except Exception:
            pass
    return out


@app.get("/health")
async def health():
    return {"status": "ok", "replica": socket.gethostname()}


from fastapi.responses import HTMLResponse
from pathlib import Path as _P


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def ui():
    return (_P(__file__).parent / "static" / "index.html").read_text()
