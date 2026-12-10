"""Simulated OpenAI-compatible LLM endpoint for infrastructure load tests (no rate limits, no cost).
Results using it are reported separately from real end-to-end RAG performance."""
import asyncio
import os
import random

from fastapi import FastAPI

app = FastAPI(title="mock-llm")
MEAN = float(os.getenv("MOCK_LATENCY_MS", "600")) / 1000


@app.post("/v1/chat/completions")
async def chat(body: dict):
    await asyncio.sleep(max(0.05, random.gauss(MEAN, MEAN * 0.2)))
    return {
        "id": "mock", "object": "chat.completion", "model": body.get("model", "mock"),
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": "Simulated answer based on context [1]."}}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 60, "total_tokens": 960},
    }


@app.get("/health")
def health():
    return {"status": "ok"}
