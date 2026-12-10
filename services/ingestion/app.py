"""Offline ingestion worker(s).

* Watches DOCS_DIR (shared volume) and also accepts uploads via POST /ingest.
* Parses PDFs page by page, cleans text, detects section headings, chunks with overlap.
* Embeds through the embedding load balancer, upserts into Qdrant with metadata.
* Duplicate prevention: doc_id = sha256(file bytes); already-indexed doc_ids are skipped and
  point IDs are deterministic (uuid5), so even a race between workers is idempotent.
* Multiple workers coordinate with an atomic lock file per document.
* Invalid files are logged and recorded, never crash the worker.
* Runs completely separately from the online path, so indexing never interrupts queries.
"""
import asyncio
import hashlib
import os
import re
import shutil
import socket
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from prometheus_client import Counter, Gauge, Histogram
from pypdf import PdfReader
from qdrant_client import AsyncQdrantClient, models

from common.http import post_json
from common.obs import SERVICE, instrument, log

DOCS_DIR = Path(os.getenv("DOCS_DIR", "/data/docs"))
STATE_DIR = DOCS_DIR / ".state"
EMBED_URL = os.getenv("EMBED_URL", "http://lb/embedding/embed")
QDRANT_URL = os.getenv("QDRANT_URL", "http://qdrant1:6333")
COLLECTION = os.getenv("COLLECTION", "policies")
DIM = int(os.getenv("EMBED_DIM", "384"))
CHUNK_TOKENS = int(os.getenv("CHUNK_TOKENS", "512"))
OVERLAP = float(os.getenv("CHUNK_OVERLAP", "0.10"))
POLL = int(os.getenv("POLL_SECONDS", "15"))
SHARDS = int(os.getenv("QDRANT_SHARDS", "3"))
REPLICAS = int(os.getenv("QDRANT_REPLICATION", "2"))
NS = uuid.UUID("6f1c6c7e-7b7e-4b8a-9a52-0c1b2c3d4e5f")

app = FastAPI(title="ingestion")
logger = instrument(app)
qdrant = AsyncQdrantClient(url=QDRANT_URL, timeout=30)

DOCS = Counter("ingest_documents_total", "Documents processed", ["service", "outcome"])
CHUNKS = Counter("ingest_chunks_total", "Chunks indexed", ["service"])
DOC_TIME = Histogram("ingest_document_seconds", "Time to ingest one document", ["service"],
                     buckets=(0.5, 1, 2, 5, 10, 20, 40, 80, 160))
LAST_RUN = Gauge("ingest_last_scan_timestamp", "Last scan time", ["service"])


async def ensure_collection():
    for _ in range(30):
        try:
            if not await qdrant.collection_exists(COLLECTION):
                await qdrant.create_collection(
                    COLLECTION,
                    vectors_config=models.VectorParams(size=DIM, distance=models.Distance.COSINE),
                    shard_number=SHARDS, replication_factor=REPLICAS, write_consistency_factor=1)
                await qdrant.create_payload_index(COLLECTION, "doc_id", models.PayloadSchemaType.KEYWORD)
                log(logger, 20, "collection_created", shards=SHARDS, replication=REPLICAS)
            return
        except Exception as e:
            if "already exists" in str(e):
                return
            log(logger, 30, "qdrant_not_ready", error=str(e))
            await asyncio.sleep(3)
    raise RuntimeError("Qdrant unavailable")


def clean(text: str) -> str:
    text = text.encode("utf-8", "ignore").decode("utf-8", "ignore")  # drop broken surrogates
    text = text.replace("\x00", " ")
    text = re.sub(r"-\n(\w)", r"\1", text)        # de-hyphenate line breaks
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


HEADING = re.compile(r"^(?:SECTION\s+[\dIVX]+.*|[A-Z][A-Z0-9 &/,\-()]{4,80}|\d+(?:\.\d+)*\s+[A-Z][^\n]{2,80})$")


OCR = os.getenv("OCR_FALLBACK", "true").lower() == "true"


def ocr_page(path: Path, pno: int) -> str:
    """OCR fallback for scanned pages (some UBL policy PDFs are image-only)."""
    from pdf2image import convert_from_path
    import pytesseract
    img = convert_from_path(str(path), dpi=200, first_page=pno, last_page=pno)[0]
    return pytesseract.image_to_string(img)


def parse_pdf(path: Path):
    """Yields (page_no, section, paragraph_text)."""
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        reader.decrypt("")
    section = "General"
    for pno, page in enumerate(reader.pages, 1):
        raw = page.extract_text() or ""
        if len(raw.strip()) < 50 and OCR:
            try:
                raw = ocr_page(path, pno)
                log(logger, 20, "ocr_page", file=path.name, page=pno, chars=len(raw))
            except Exception as e:
                log(logger, 30, "ocr_failed", file=path.name, page=pno, error=str(e))
        text = clean(raw)
        for line in text.split("\n"):
            s = line.strip()
            if not s:
                continue
            if HEADING.match(s) and len(s.split()) <= 12:
                section = s.title()[:80]
            yield pno, section, s


def chunk(lines, chunk_tokens=CHUNK_TOKENS, overlap=OVERLAP):
    """Token-approximate chunking (1 token ~ 0.75 words) keeping page/section of the chunk start."""
    max_words = max(50, int(chunk_tokens * 0.75))
    step = max(1, int(max_words * (1 - overlap)))
    words, meta = [], []
    for pno, sec, line in lines:
        for w in line.split():
            words.append(w)
            meta.append((pno, sec))
    for start in range(0, len(words), step):
        piece = words[start:start + max_words]
        if len(piece) < 20 and start > 0:
            break
        yield {"text": " ".join(piece), "page": meta[start][0], "section": meta[start][1]}
        if start + max_words >= len(words):
            break


async def already_indexed(doc_id: str) -> bool:
    res = await qdrant.count(COLLECTION, count_filter=models.Filter(must=[
        models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))]), exact=True)
    return res.count > 0


async def ingest_file(path: Path) -> dict:
    t0 = time.perf_counter()
    data = path.read_bytes()
    doc_id = hashlib.sha256(data).hexdigest()[:16]
    STATE_DIR.mkdir(exist_ok=True)
    lock = STATE_DIR / f"{COLLECTION}_{doc_id}.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)  # atomic: one worker per doc
        os.write(fd, socket.gethostname().encode()); os.close(fd)
    except FileExistsError:
        if await already_indexed(doc_id):
            DOCS.labels(SERVICE, "duplicate").inc()
            log(logger, 20, "duplicate_skipped", file=path.name, doc_id=doc_id)
            return {"file": path.name, "doc_id": doc_id, "status": "duplicate"}
        return {"file": path.name, "doc_id": doc_id, "status": "in_progress_or_failed"}
    try:
        if await already_indexed(doc_id):
            DOCS.labels(SERVICE, "duplicate").inc()
            log(logger, 20, "duplicate_skipped", file=path.name, doc_id=doc_id)
            return {"file": path.name, "doc_id": doc_id, "status": "duplicate"}
        if not data.startswith(b"%PDF"):
            raise ValueError("not a PDF file")
        chunks = list(chunk(parse_pdf(path)))
        if not chunks:
            raise ValueError("no extractable text (scanned or empty PDF)")
        for i in range(0, len(chunks), 32):
            batch = chunks[i:i + 32]
            emb = await post_json(EMBED_URL, {"texts": [c["text"] for c in batch], "kind": "passage"})
            pts = [models.PointStruct(
                id=str(uuid.uuid5(NS, f"{doc_id}:{i + j}")), vector=v,
                payload={**c, "doc_id": doc_id, "source": path.name, "chunk_index": i + j,
                         "chunk_tokens": CHUNK_TOKENS, "overlap": OVERLAP})
                for j, (c, v) in enumerate(zip(batch, emb["vectors"]))]
            await qdrant.upsert(COLLECTION, pts, wait=True)
            CHUNKS.labels(SERVICE).inc(len(pts))
        dur = time.perf_counter() - t0
        DOCS.labels(SERVICE, "indexed").inc()
        DOC_TIME.labels(SERVICE).observe(dur)
        log(logger, 20, "document_indexed", file=path.name, doc_id=doc_id, chunks=len(chunks),
            seconds=round(dur, 2), chunks_per_sec=round(len(chunks) / dur, 1))
        return {"file": path.name, "doc_id": doc_id, "status": "indexed", "chunks": len(chunks)}
    except Exception as e:
        DOCS.labels(SERVICE, "failed").inc()
        log(logger, 40, "ingestion_failed", file=path.name, doc_id=doc_id, error=str(e))
        if isinstance(e, ValueError):   # permanent problem (invalid file): remember it
            (STATE_DIR / f"{COLLECTION}_{doc_id}.failed").write_text(f"{path.name}: {e}")
        else:                          # transient (e.g. Qdrant not ready): release lock so it is retried
            lock.unlink(missing_ok=True)
            _seen.discard((path.name, path.stat().st_size, path.stat().st_mtime))
        return {"file": path.name, "doc_id": doc_id, "status": "failed", "error": str(e)}


_seen: set = set()


async def scan_once(force: bool = False):
    results = []
    for p in sorted(DOCS_DIR.glob("*")):
        if p.is_file() and not p.name.startswith("."):
            st = p.stat()
            sig = (p.name, st.st_size, st.st_mtime)
            if sig in _seen and not force:
                continue
            _seen.add(sig)
            results.append(await ingest_file(p))
    LAST_RUN.labels(SERVICE).set_to_current_time()
    return results


async def loop():
    await ensure_collection()
    while True:
        try:
            await scan_once()
        except Exception as e:
            log(logger, 40, "scan_failed", error=str(e))
        await asyncio.sleep(POLL)


@app.on_event("startup")
async def _start():
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    asyncio.create_task(loop())


@app.post("/ingest")
async def upload(file: UploadFile = File(...)):
    name = Path(file.filename or "upload.pdf").name
    dest = DOCS_DIR / name
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    return await ingest_file(dest)


@app.post("/rescan")
async def rescan():
    return {"results": await scan_once(force=True)}


@app.get("/status")
async def status():
    info = await qdrant.get_collection(COLLECTION)
    failed = [f.read_text() for f in STATE_DIR.glob("*.failed")] if STATE_DIR.exists() else []
    return {"points": info.points_count, "status": str(info.status), "failed": failed}


@app.get("/health")
def health():
    return {"status": "ok", "replica": socket.gethostname()}
