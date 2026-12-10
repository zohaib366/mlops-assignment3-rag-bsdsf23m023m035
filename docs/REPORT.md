# ClaimWise: technical report
MLOps Assignment 03. Scalable RAG with RAGOps.

> Fill each **[RESULT]** marker with the measured numbers from `results/`. Every figure in this report must be one you actually measured.

## 1. Problem and scope
The goal is a question-answering system over UBL Insurers policy wordings (motor, home, travel, …) covering coverage, exclusions, eligibility and claim procedures. Every answer must be grounded and cited, and the system must abstain when the documents don't contain the answer. The evaluation focuses on engineering: independent scaling, observability, reliability and measured quality.

Dataset snapshot: **[RESULT: list the PDF files, their count and the download date]**

## 2. Architecture
See the diagram in the README. The key decisions and their reasons:

| Decision | Why | Trade-off |
|---|---|---|
| Split into microservices (embedding / retrieval / generation / gateway / ingestion) | Each stage has a different resource profile: embedding is CPU-bound, generation is I/O-bound waiting on the LLM. So each stage can be scaled on its own. | Extra network hops (~1–3 ms each) |
| nginx `least_conn` + Docker DNS `resolve` | Scaled replicas are discovered with no config change. `proxy_next_upstream` fails over to a healthy replica. | nginx is a single point of failure (Kubernetes Service/Ingress would fix this) |
| `bge-small-en-v1.5` through ONNX fastembed | 384-dim vectors, good retrieval quality for its size, runs on CPU, no torch, image ~400 MB | Lower quality than large embedding models |
| Qdrant 3 nodes, 3 shards, replication factor 2, read consistency 1 | Any single node can fail and retrieval continues | 2× storage. Eventual consistency on writes. |
| Abstention threshold on the top-1 cosine score, plus the prompt rule | Irrelevant questions never reach the LLM, which saves cost and stops hallucination | The threshold needs tuning: too high causes false abstention |
| Content-hash `doc_id` + deterministic point IDs | Exactly-once indexing even with several workers | Changed files are re-indexed as a new doc_id (versioning) |
| Bounded retries only on transient errors; 503 is not re-retried upstream | Avoids retry storms (multiplying retries) during an outage | — |

## 3. Offline pipeline
Steps: PDF (pypdf) → clean (de-hyphenation, whitespace) → heuristic section detection (upper-case or numbered headings) → word-window chunking (≈ tokens × 0.75 words) with overlap → batch embedding (32) → upsert with `doc_id, source, page, section, chunk_index`.
Ingestion throughput: **[RESULT: chunks/s from the Grafana "Ingestion throughput" panel or the `document_indexed` logs]**

## 4. Online pipeline
Steps: gateway → retrieval (query embed + search) → threshold check → generation (Groq `llama-3.1-8b-instant`, temperature 0, inline [n] citations) → answer + sources + per-stage latency.

## 5. Observability
- **Metrics.** Throughput, P50/P95/P99, per-stage latency, error rate, CPU and memory per service (cAdvisor), tokens, cost, ingestion rate, Qdrant stats, replicas up.
- **Logs.** JSON lines with ts, service, request_id, duration, doc_ids and errors, shipped to Loki by Promtail. Secrets are masked.
- **Alerts.** HighP95Latency, HighErrorRate, ServiceDown, LLMFailures.
- Screenshots: **[RESULT: dashboard under load; Loki query by request_id; an alert firing during the fault test]**

## 6. RAG evaluation
The 50 questions are in `eval/questions.json`. Ragas uses `llama-3.3-70b-versatile` as the judge.

### 6.1 Parameter study (one factor at a time; baseline 512 tokens, 10% overlap, k=5)
| Config | Chunk | Overlap | k | Faithf. | Relev. | Precision | Recall | Correctness | Avg latency |
|---|---|---|---|---|---|---|---|---|---|
| A | 256 | 10% | 5 | | | | | | |
| B | 512 | 10% | 5 | | | | | | |
| C | 1024 | 10% | 5 | | | | | | |
| D | 512 | 0% | 5 | | | | | | |
| E | 512 | 20% | 5 | | | | | | |
| F | 512 | 10% | 3 | | | | | | |
| G | 512 | 10% | 10 | | | | | | |
**[RESULT: paste results/eval/summary_experiments.md]**

### 6.2 Abstention
| | Accuracy |
|---|---|
| Unanswerable (5) | **[RESULT]** |
| Irrelevant (5) | **[RESULT]** |
| False abstention on answerable | **[RESULT]** |

### 6.3 Discussion: expected trade-offs, to confirm against the measured data
- Smaller chunks give more precise retrieval but lose context on multi-clause conditions, which hurts recall on the complex and cross-document questions.
- Larger chunks and larger k raise recall but add prompt tokens. That increases LLM latency and cost, and can lower faithfulness because the context gets noisier.
- Overlap protects clauses that cross a chunk boundary, at the cost of index size.
- Cost per query is roughly prompt tokens × input price. Going from k=3 to k=10 roughly triples the input tokens.

## 7. Load testing (replicas 1/2/4 × users 1–100)
- **Mock LLM (infrastructure):** **[RESULT: results/load_mock/scaling.png + summary.csv]**
- **Real Groq (end-to-end):** **[RESULT: results/load_real]** Groq rate limits: **[RESULT: RPM/TPM of the model from the Groq console]**

Bottleneck analysis, to confirm with the CPU panel:
- With the mock LLM, embedding is the CPU-heavy stage. Scaling embedding and retrieval should raise throughput until the host's vCPUs saturate. On a single VM, replicas share the same cores, so the gains flatten past the core count.
- With the real LLM, throughput is capped by the provider's rate limit no matter how many replicas run. Errors show up as 503 "rate limited" responses.

## 8. Fault tolerance
**[RESULT: paste results/faults.md]**

## 9. Limitations and improvements
- Single host: replicas don't add hardware, and nginx and the host are single points of failure. Next steps would be Kubernetes with HPA and multiple nodes.
- Section detection is heuristic. A layout-aware parser would improve it.
- Chunk-size tokens are estimated from words rather than counted with a tokenizer.
- Not yet added: a reranker (cross-encoder) and hybrid BM25 + dense search. Both should improve precision on exact clause wording.
- Next steps: semantic caching, asynchronous ingestion through a queue, OpenTelemetry/Tempo tracing, and CI with an evaluation regression gate.
