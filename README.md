# ClaimWise: a scalable insurance-policy RAG system with RAGOps

ClaimWise answers questions about UBL Insurers policy wordings (coverage, exclusions, eligibility and claims) and cites its sources. When the documents don't support an answer, it abstains. It runs as independently scalable microservices on a 3-node Qdrant cluster, with Prometheus/Grafana/Loki observability, Ragas evaluation, Locust load tests and fault-injection tests.

## Architecture

```mermaid
flowchart LR
  subgraph Offline["Offline pipeline (ingestion)"]
    D[(data/docs PDFs<br/>or POST /ingest)] --> I1[ingestion worker 1]
    D --> I2[ingestion worker N]
  end
  subgraph Online["Online pipeline (query)"]
    U[Client] -->|:8080| LB{{nginx LB<br/>least_conn + failover + rate limit}}
    LB --> GW[gateway xN]
    GW -->|/retrieval| RT[retrieval xN]
    GW -->|/generation| GEN[generation xN]
    GEN --> LLM[(Groq LLM API<br/>or mock LLM)]
  end
  I1 & I2 & RT -->|/embedding| EMB[embedding xN<br/>bge-small-en-v1.5]
  I1 & I2 -->|upsert| Q
  RT -->|search| Q
  subgraph Q["Qdrant cluster: 3 nodes, 3 shards, replication 2"]
    Q1[(qdrant1)]---Q2[(qdrant2)]---Q3[(qdrant3)]
  end
  subgraph Obs["Monitoring stack (independent)"]
    P[Prometheus + alerts] --> G[Grafana :3000]
    L[Loki] --> G
    PT[Promtail] --> L
    C[cAdvisor] --> P
  end
```

All service-to-service calls go through the internal nginx load balancer (`http://lb/<service>/`). Docker DNS is re-resolved every 5s, so new replicas from `--scale` are picked up automatically, and a failed replica is skipped (`proxy_next_upstream`).

| Service | Role | Scaling |
|---|---|---|
| `ingestion` | parse → clean → chunk → embed → upsert; dedup with SHA-256; logs failures | multiple workers (atomic per-document lock files) |
| `embedding` | `BAAI/bge-small-en-v1.5` (ONNX, fastembed), the same model for documents and queries | replicas |
| `retrieval` | query embedding + Qdrant top-k search, read consistency 1 | replicas |
| `generation` | grounded prompt with citations, bounded retries, token and cost metrics | replicas |
| `gateway` | public API, request IDs, abstention threshold, optional Redis cache | replicas behind LB |
| `qdrant1-3` | persistent volumes, 3 shards × replication factor 2 | sharding and replication |
| `mockllm` | simulated LLM for infrastructure load tests | — |
| monitoring | Prometheus, Alertmanager, Grafana, Loki, Promtail, cAdvisor, nginx-exporter | independent |

### How the requirements are met
- **Separate offline and online paths.** Ingestion is its own service, and online queries keep being served while it indexes. Each experiment config indexes into its own collection.
- **Duplicate prevention.** `doc_id = sha256(file)`. A document whose doc_id is already indexed is skipped, and point IDs are deterministic (`uuid5(doc_id:chunk)`), so a race between workers is idempotent.
- **Invalid files.** They are logged (`ingestion_failed`), recorded in `/ingestion/status`, and never crash the worker.
- **Abstention, two layers.** (1) If the top retrieval score is below `MIN_SCORE`, the system abstains without calling the LLM (no cost). (2) The system prompt forces an exact abstention sentence when the context is insufficient.
- **Reliability.** Every container has a health check. HTTP timeouts are set everywhere. Retries are bounded with exponential backoff (tenacity) and only on transient errors. A 503 is never retried again upstream, so retries don't multiply. LLM outages return a clean 503 with a message.
- **Secrets.** `.env` is git-ignored. The logger masks any field whose name contains key, token, secret or password.

## Deployment

Prerequisites: Docker and Docker Compose v2, and about 8 GB RAM (t3.large or t3.xlarge on AWS). On a fresh Ubuntu EC2, run `bash scripts/deploy_ec2.sh`.

```bash
git clone <repo> claimwise && cd claimwise
cp .env.example .env            # set LLM_API_KEY (Groq key)
cp /path/to/ubl/*.pdf data/docs/ # the instructor-approved dataset snapshot
docker compose up --build -d
docker compose ps               # everything should be healthy within ~1 min
curl localhost:8080/ingestion/status   # watch "points" grow
```

| URL | What |
|---|---|
| `http://HOST:8080/docs` | Swagger API docs |
| `http://HOST:3000` | Grafana. Dashboard: ClaimWise → "ClaimWise RAG — RAGOps" (anonymous view; admin password in `.env`) |
| `http://HOST:3000/explore` | Loki logs, e.g. `{compose_service="gateway"} \| json \| request_id="<id>"` |
| `http://HOST:9090/alerts` | Prometheus alerts |

Scaling: `docker compose up -d --scale retrieval=4 --scale embedding=4`

## API

`POST /query`
```json
{"question": "Does motor insurance cover damage caused by flooding?", "top_k": 5}
```
Response:
```json
{"answer": "Yes ... [1]", "abstained": false,
 "sources": [{"doc_id":"…","source":"motor.pdf","page":3,"section":"Section 1","score":0.81}],
 "contexts": ["…"], "tokens": {"input": 1450, "output": 85},
 "latency_ms": {"total": 912, "retrieval": 41, "embed": 22, "search": 9, "llm": 860}}
```
Every response carries an `x-request-id` header. The same ID shows up in the logs of every service the request went through.

| Endpoint | Purpose |
|---|---|
| `POST /ingest` (multipart `file`) | upload and index a PDF (online availability is unaffected) |
| `GET /ingestion/status` | point count and failed files |
| `GET /health` | liveness |
| `GET /metrics` (each service, internal) | Prometheus metrics |

## Evaluation
- Dataset: `eval/questions.json` (readable version: `eval/QUESTIONS.md`) holds 50 questions (15 simple, 10 complex, 10 cross-document, 5 exclusions, 5 unanswerable, 5 irrelevant), each with a reference answer and source references.
- Single run: `python eval/run_eval.py --api http://localhost:8080 --label baseline`
- Parameter study (chunk 256/512/1024, overlap 0/10/20%, top-k 3/5/10): `bash eval/run_experiments.sh` → `results/eval/summary_experiments.md`, `experiments.png`
- Metrics (Ragas): faithfulness, answer relevancy, context precision, context recall and answer correctness, plus latency. Abstention accuracy is scored separately for unanswerable and irrelevant questions, and a false-abstention rate is reported.

## Load testing
```bash
pip install -r eval/requirements.txt
MODE=mock bash loadtest/run_matrix.sh                 # infrastructure (simulated LLM)
MODE=real DURATION=60s bash loadtest/run_matrix.sh    # real end-to-end (Groq limits apply)
```
This runs replicas {1,2,4} × users {1,10,25,50,100} and writes `results/load_<mode>/summary.csv`, `scaling.png` and docker-stats CPU/memory snapshots.
Groq free-tier rate limits (requests and tokens per minute, per model) cap real end-to-end throughput. That is why the mock and real results are reported separately.

## Fault tolerance
`bash faulttest/run_faults.sh` covers all 7 scenarios: embedding replica killed, Qdrant node stopped, LLM unreachable, invalid upload, duplicate upload, 100-way concurrency, and missing context. Results go to `results/faults.md`.

## Alerts (Prometheus `monitoring/prometheus/alerts.yml`)
`HighP95Latency` (P95 above 5s), `HighErrorRate` (5xx above 5%), `ServiceDown` (`up == 0`), `LLMFailures`.

## Bonus features implemented
- Redis response cache (set `REDIS_URL`)
- Incremental indexing with content-hash deduplication
- Request-ID propagation across services (lightweight tracing)

## Repository layout
```
common/        shared logging, metrics and HTTP-retry library
services/      embedding, ingestion, retrieval, generation, gateway, mockllm (one Dockerfile each)
nginx/         load balancer config
monitoring/    prometheus (+alerts), grafana (provisioned dashboard), loki, promtail
eval/          questions.json, run_eval.py (Ragas), run_experiments.sh, summarize.py
loadtest/      locustfile.py, run_matrix.sh, plot.py
faulttest/     run_faults.sh
docs/REPORT.md technical report
```
