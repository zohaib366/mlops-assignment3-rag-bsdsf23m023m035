"""Generates monitoring/grafana/dashboards/claimwise.json"""
import json
P = {"type": "prometheus", "uid": "prom"}
panels, y = [], 0
def ts(title, exprs, unit="short", w=12, kind="timeseries"):
    global y
    i = len(panels)
    panels.append({"id": i + 1, "type": kind, "title": title, "datasource": P,
        "gridPos": {"h": 8, "w": w, "x": (sum(p["gridPos"]["w"] for p in panels) % 24), "y": 0},
        "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
        "targets": [{"refId": chr(65 + j), "expr": e, "legendFormat": l, "datasource": P} for j, (e, l) in enumerate(exprs)]})
G = 'service="gateway",path="/query"'
ts("Throughput (req/s)", [(f'sum(rate(http_requests_total{{{G}}}[1m]))', "query rps"),
                          ('sum by (service) (rate(http_requests_total[1m]))', "{{service}}")], "reqps")
ts("End-to-end latency P50/P95/P99", [(f'histogram_quantile({q}, sum by (le) (rate(http_request_duration_seconds_bucket{{{G}}}[1m])))', f"p{int(q*100)}") for q in (0.5, 0.95, 0.99)], "s")
ts("Stage latency P95 (embed / search / LLM)", [('histogram_quantile(0.95, sum by (le, stage) (rate(rag_stage_duration_seconds_bucket[1m])))', "{{stage}}")], "s")
ts("Error rate (%)", [(f'100 * sum(rate(http_requests_total{{service="gateway",status=~"5.."}}[1m])) / clamp_min(sum(rate(http_requests_total{{service="gateway"}}[1m])),1e-9)', "5xx %")], "percent")
ts("Query outcomes", [('sum by (outcome) (rate(rag_queries_total[1m]))', "{{outcome}}")], "reqps")
ts("Retrieval top score (median)", [('histogram_quantile(0.5, sum by (le) (rate(retrieval_top_score_bucket[5m])))', "median top-1 score")])
ts("CPU per service (cores)", [('sum by (container_label_com_docker_compose_service) (rate(container_cpu_usage_seconds_total{container_label_com_docker_compose_service!=""}[1m]))', "{{container_label_com_docker_compose_service}}")])
ts("Memory per service", [('sum by (container_label_com_docker_compose_service) (container_memory_working_set_bytes{container_label_com_docker_compose_service!=""})', "{{container_label_com_docker_compose_service}}")], "bytes")
ts("LLM tokens / min", [('sum by (type) (rate(llm_tokens_total[1m])) * 60', "{{type}}")])
ts("Estimated LLM cost (USD, cumulative)", [('sum(llm_cost_usd_total)', "USD")], "currencyUSD", 6, "stat")
ts("LLM API failures", [('sum by (kind) (increase(llm_errors_total[5m]))', "{{kind}}")], "short", 6)
ts("Ingestion throughput (chunks/s)", [('sum(rate(ingest_chunks_total[1m]))', "chunks/s"), ('sum by (outcome) (increase(ingest_documents_total[10m]))', "docs {{outcome}}")])
ts("Qdrant vectors / storage", [('max(collection_points)', "points (approx)"), ('sum(collections_vector_total)', "vectors")])
ts("Qdrant REST latency (avg)", [('sum(rate(rest_responses_duration_seconds_sum[1m])) / clamp_min(sum(rate(rest_responses_duration_seconds_count[1m])),1e-9)', "avg")], "s")
ts("Replicas up", [('count by (job) (up == 1)', "{{job}}")], "short", 12)
# arrange grid properly
x = yy = 0
for p in panels:
    w = p["gridPos"]["w"]
    if x + w > 24: x, yy = 0, yy + 8
    p["gridPos"].update(x=x, y=yy); x += w
yy += 8
panels.append({"id": 99, "type": "logs", "title": "Centralized logs (errors)", "datasource": {"type": "loki", "uid": "loki"},
    "gridPos": {"h": 10, "w": 24, "x": 0, "y": yy},
    "targets": [{"refId": "A", "expr": '{compose_service=~".+"} |= "ERROR"', "datasource": {"type": "loki", "uid": "loki"}}]})
json.dump({"uid": "claimwise", "title": "ClaimWise RAG — RAGOps", "refresh": "5s", "schemaVersion": 39,
           "time": {"from": "now-30m", "to": "now"}, "panels": panels}, open("monitoring/grafana/dashboards/claimwise.json", "w"), indent=1)
print(len(panels), "panels")
