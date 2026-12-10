"""HTTP client with timeouts, bounded retries and request-id propagation."""
import os

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from common.obs import request_id_var

TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "30"))
RETRIES = int(os.getenv("HTTP_RETRIES", "3"))

_client = httpx.AsyncClient(timeout=TIMEOUT, limits=httpx.Limits(max_connections=200))


def _retryable(e: BaseException) -> bool:
    if isinstance(e, httpx.HTTPStatusError):
        # 503 means the downstream already retried and failed gracefully: don't multiply retries
        return e.response.status_code in (502, 504)
    return isinstance(e, (httpx.TransportError, httpx.TimeoutException))


@retry(retry=retry_if_exception(_retryable), stop=stop_after_attempt(RETRIES),
       wait=wait_exponential(multiplier=0.3, max=3), reraise=True)
async def post_json(url: str, payload: dict) -> dict:
    r = await _client.post(url, json=payload, headers={"x-request-id": request_id_var.get()})
    r.raise_for_status()
    return r.json()
