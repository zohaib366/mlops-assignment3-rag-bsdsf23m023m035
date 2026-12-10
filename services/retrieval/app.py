"""Retrieval service: embeds the query (via embedding LB) and searches Qdrant."""
import os
import socket
import time

from fastapi import FastAPI, HTTPException
from prometheus_client import Histogram
from pydantic import BaseModel
from qdrant_client import AsyncQdrantClient, models

from common.http import post_json
from common.obs import STAGE_LATENCY, SERVICE, instrument, log

EMBED_URL = os.getenv("EMBED_URL", "http://lb/embedding/embed")
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant1:6333")
COLLECTION = os.getenv("COLLECTION", "policies")
DEFAULT_TOP_K = int(os.getenv("TOP_K", "5"))

app = FastAPI(title="retrieval")
logger = instrument(app)
qdrant = AsyncQdrantClient(url=QDRANT_URL, timeout=10)
TOP_SCORE = Histogram("retrieval_top_score", "Top similarity score", ["service"],
                      buckets=(0.3, 0.4, 0.5, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 1.0))


class RetrieveReq(BaseModel):
    query: str
    top_k: int | None = None


@app.post("/retrieve")
async def retrieve(req: RetrieveReq):
    k = req.top_k or DEFAULT_TOP_K
    t0 = time.perf_counter()
    try:
        emb = await post_json(EMBED_URL, {"texts": [req.query], "kind": "query"})
    except Exception as e:
        log(logger, 40, "embedding_failed", error=str(e))
        raise HTTPException(503, "embedding service unavailable")
    t1 = time.perf_counter()
    try:
        res = await qdrant.query_points(
            COLLECTION, query=emb["vectors"][0], limit=k, with_payload=True,
            # read from any healthy replica so a node failure does not break retrieval
            consistency=1,
        )
    except Exception as e:
        log(logger, 40, "qdrant_failed", error=str(e))
        raise HTTPException(503, "vector store unavailable")
    t2 = time.perf_counter()
    STAGE_LATENCY.labels(SERVICE, "query_embed").observe(t1 - t0)
    STAGE_LATENCY.labels(SERVICE, "qdrant_search").observe(t2 - t1)
    chunks = [{"id": str(p.id), "score": p.score, **(p.payload or {})} for p in res.points]
    if chunks:
        TOP_SCORE.labels(SERVICE).observe(chunks[0]["score"])
    log(logger, 20, "retrieved", top_k=k, n=len(chunks),
        top_score=round(chunks[0]["score"], 3) if chunks else None,
        doc_ids=sorted({c.get("doc_id") for c in chunks}),
        embed_ms=round((t1 - t0) * 1000, 1), search_ms=round((t2 - t1) * 1000, 1))
    return {"chunks": chunks, "embed_ms": (t1 - t0) * 1000, "search_ms": (t2 - t1) * 1000,
            "replica": socket.gethostname()}


@app.get("/health")
async def health():
    return {"status": "ok", "replica": socket.gethostname()}
