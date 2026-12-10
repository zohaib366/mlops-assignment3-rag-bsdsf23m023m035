"""Embedding service: stateless, horizontally scalable. Same model for indexing and querying."""
import os
import socket
import time

from fastapi import FastAPI
from fastembed import TextEmbedding
from prometheus_client import Counter
from pydantic import BaseModel

from common.obs import STAGE_LATENCY, SERVICE, instrument

MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
app = FastAPI(title="embedding")
logger = instrument(app)
model = TextEmbedding(MODEL, cache_dir="/models")
TEXTS = Counter("embedding_texts_total", "Texts embedded", ["service"])


class EmbedReq(BaseModel):
    texts: list[str]
    kind: str = "passage"  # "query" or "passage"


@app.post("/embed")
def embed(req: EmbedReq):
    t = time.perf_counter()
    texts = req.texts
    if req.kind == "query":  # bge recommends an instruction prefix for queries
        texts = ["Represent this sentence for searching relevant passages: " + x for x in texts]
    vecs = [v.tolist() for v in model.embed(texts, batch_size=32)]
    STAGE_LATENCY.labels(SERVICE, "embed").observe(time.perf_counter() - t)
    TEXTS.labels(SERVICE).inc(len(texts))
    return {"vectors": vecs, "model": MODEL, "dim": len(vecs[0]) if vecs else 0,
            "replica": socket.gethostname()}


@app.get("/health")
def health():
    return {"status": "ok", "model": MODEL, "replica": socket.gethostname()}
