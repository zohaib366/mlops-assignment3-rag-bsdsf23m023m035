"""Generation service: builds a grounded prompt and calls an OpenAI-compatible LLM API (Groq by default)."""
import os
import socket
import time

from fastapi import FastAPI, HTTPException
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, RateLimitError
from prometheus_client import Counter
from pydantic import BaseModel
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from common.obs import STAGE_LATENCY, SERVICE, instrument, log

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-20b")
# USD per 1M tokens (input, output) — set to your model's published prices
PRICE_IN = float(os.getenv("LLM_PRICE_IN_PER_M", "0.05"))
PRICE_OUT = float(os.getenv("LLM_PRICE_OUT_PER_M", "0.08"))
ABSTAIN = "I don't have enough information in the provided policy documents to answer this."

app = FastAPI(title="generation")
logger = instrument(app)
# Several API keys (comma-separated LLM_API_KEYS) are rotated round-robin; on a 429 the next key is tried.
_KEYS = [k.strip() for k in os.getenv("LLM_API_KEYS", os.getenv("LLM_API_KEY", "missing")).split(",") if k.strip()]
_CLIENTS = [AsyncOpenAI(base_url=LLM_BASE_URL, api_key=k, timeout=float(os.getenv("LLM_TIMEOUT", "30")), max_retries=0)
            for k in _KEYS]
_next = 0

TOKENS = Counter("llm_tokens_total", "LLM tokens", ["service", "type", "model"])
COST = Counter("llm_cost_usd_total", "Estimated LLM cost (USD)", ["service", "model"])
LLM_ERRORS = Counter("llm_errors_total", "LLM API failures", ["service", "kind"])

SYSTEM = (
    "You are an insurance policy assistant for UBL Insurers policy wordings. "
    "Answer ONLY using the numbered context passages. Cite sources inline as [n]. "
    "If the context does not contain the answer, or the question is unrelated to insurance policies, "
    f"reply exactly: \"{ABSTAIN}\" Do not use outside knowledge. Be concise."
)


class Chunk(BaseModel):
    text: str
    doc_id: str | None = None
    source: str | None = None
    page: int | None = None
    section: str | None = None


class GenReq(BaseModel):
    question: str
    chunks: list[Chunk]


def build_prompt(q: str, chunks: list[Chunk]) -> str:
    ctx = "\n\n".join(
        f"[{i}] (source: {c.source}, page {c.page}, section: {c.section})\n{c.text}"
        for i, c in enumerate(chunks, 1))
    return f"Context:\n{ctx}\n\nQuestion: {q}\nAnswer:"


@retry(retry=retry_if_exception_type((APIConnectionError, APITimeoutError, RateLimitError)),
       stop=stop_after_attempt(int(os.getenv("LLM_RETRIES", "3"))),
       wait=wait_exponential(multiplier=0.5, max=4), reraise=True)
async def _call(prompt: str):
    global _next
    last = None
    for _ in range(len(_CLIENTS)):
        c = _CLIENTS[_next % len(_CLIENTS)]; _next += 1
        try:
            return await _create(c, prompt)
        except RateLimitError as e:
            last = e
    raise last


async def _create(c, prompt: str):
    return await c.chat.completions.create(
        model=LLM_MODEL, temperature=0, max_tokens=1000, reasoning_effort="low",
        messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}])


@app.post("/generate")
async def generate(req: GenReq):
    t = time.perf_counter()
    try:
        resp = await _call(build_prompt(req.question, req.chunks))
    except RateLimitError:
        LLM_ERRORS.labels(SERVICE, "rate_limit").inc()
        log(logger, 40, "llm_failed", kind="rate_limit")
        raise HTTPException(503, "LLM rate limited, please retry later")
    except (APIConnectionError, APITimeoutError) as e:
        LLM_ERRORS.labels(SERVICE, "unavailable").inc()
        log(logger, 40, "llm_failed", kind="unavailable", error=type(e).__name__)
        raise HTTPException(503, "LLM API unavailable")
    except APIStatusError as e:
        LLM_ERRORS.labels(SERVICE, f"http_{e.status_code}").inc()
        log(logger, 40, "llm_failed", kind="status", status=e.status_code)
        raise HTTPException(502, "LLM API error")
    dur = time.perf_counter() - t
    STAGE_LATENCY.labels(SERVICE, "llm").observe(dur)
    u = resp.usage
    pin, pout = (u.prompt_tokens, u.completion_tokens) if u else (0, 0)
    TOKENS.labels(SERVICE, "input", LLM_MODEL).inc(pin)
    TOKENS.labels(SERVICE, "output", LLM_MODEL).inc(pout)
    cost = pin / 1e6 * PRICE_IN + pout / 1e6 * PRICE_OUT
    COST.labels(SERVICE, LLM_MODEL).inc(cost)
    answer = (resp.choices[0].message.content or "").strip()
    log(logger, 20, "generated", model=LLM_MODEL, tokens_in=pin, tokens_out=pout,
        llm_ms=round(dur * 1000, 1), cost_usd=round(cost, 6))
    return {"answer": answer, "abstained": answer.startswith(ABSTAIN[:30]), "llm_ms": dur * 1000,
            "tokens_in": pin, "tokens_out": pout, "model": LLM_MODEL, "replica": socket.gethostname()}


@app.get("/health")
def health():
    return {"status": "ok", "model": LLM_MODEL, "replica": socket.gethostname()}
