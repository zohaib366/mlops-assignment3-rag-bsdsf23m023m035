"""Shared observability helpers: structured JSON logging, request IDs, Prometheus metrics."""
import json
import logging
import os
import sys
import time
import uuid
from contextvars import ContextVar

from fastapi import FastAPI, Request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.responses import Response

SERVICE = os.getenv("SERVICE_NAME", "unknown")
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_SECRET_KEYS = ("key", "token", "secret", "password", "authorization")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        out = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created))
            + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "service": SERVICE,
            "request_id": request_id_var.get(),
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_fields", None)
        if extra:
            for k, v in extra.items():
                # never log credentials
                out[k] = "***" if any(s in k.lower() for s in _SECRET_KEYS) else v
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def get_logger(name: str = SERVICE) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(JsonFormatter())
        logger.addHandler(h)
        logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))
        logger.propagate = False
    return logger


def log(logger, level, msg, **fields):
    logger.log(level, msg, extra={"extra_fields": fields})


HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP requests", ["service", "path", "method", "status"]
)
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency",
    ["service", "path"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 20, 30),
)
STAGE_LATENCY = Histogram(
    "rag_stage_duration_seconds",
    "Latency per RAG stage",
    ["service", "stage"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 20),
)


def instrument(app: FastAPI):
    """Adds request-id propagation, access logging and /metrics to a FastAPI app."""
    logger = get_logger()

    @app.middleware("http")
    async def _mw(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        token = request_id_var.set(rid)
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["x-request-id"] = rid
            return response
        finally:
            dur = time.perf_counter() - start
            path = request.url.path
            if path not in ("/metrics", "/health"):
                HTTP_REQUESTS.labels(SERVICE, path, request.method, str(status)).inc()
                HTTP_LATENCY.labels(SERVICE, path).observe(dur)
                log(logger, logging.INFO, "request", path=path, method=request.method,
                    status=status, duration_ms=round(dur * 1000, 1))
            request_id_var.reset(token)

    @app.get("/metrics")
    def _metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return logger
