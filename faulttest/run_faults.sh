#!/usr/bin/env bash
# Reliability & fault-tolerance tests (Section 9). Writes results/faults.md
# Run on the deployment host after `docker compose up --build -d` and initial ingestion.
set -uo pipefail
cd "$(dirname "$0")/.."
API=${API:-http://localhost:8080}
OUT=results/faults.md; mkdir -p results
Q='{"question":"What risks are covered under the motor insurance policy?"}'
probe () {  # n requests -> "ok/total"
  local ok=0 n=${1:-20}
  for i in $(seq 1 $n); do
    c=$(curl -s -o /dev/null -w '%{http_code}' -m 60 -H 'content-type: application/json' -d "$Q" "$API/query")
    [ "$c" = 200 ] && ok=$((ok+1))
  done; echo "$ok/$n"
}
log () { echo -e "$*" | tee -a "$OUT"; }
echo "# Fault-tolerance results ($(date -u +%FT%TZ))" > "$OUT"

log "\n## 1. Embedding replica fails"
docker compose up -d --no-build --scale embedding=2 >/dev/null; sleep 15
VICTIM=$(docker compose ps -q embedding | head -1); docker kill "$VICTIM" >/dev/null
log "Killed one embedding replica ($VICTIM). Successful queries: $(probe 20)"
docker compose up -d --no-build --scale embedding=2 >/dev/null

log "\n## 2. Qdrant node fails (replication_factor=2)"
docker compose stop qdrant3 >/dev/null; sleep 5
log "qdrant3 stopped. Successful queries: $(probe 20)"
docker compose start qdrant3 >/dev/null

log "\n## 3. LLM API unavailable"
LLM_TIMEOUT=5 LLM_BASE_URL=http://10.255.255.1/v1 docker compose up -d --no-build generation >/dev/null; sleep 12
R=$(curl -s -w ' HTTP %{http_code} in %{time_total}s' -m 90 -H 'content-type: application/json' -d "$Q" "$API/query")
log "Response with unreachable LLM (bounded retries, then graceful error): \`$R\`"
docker compose up -d --no-build generation >/dev/null

log "\n## 4. Invalid document uploaded"
echo "this is not a pdf" > /tmp/invalid.pdf
R=$(curl -s -F "file=@/tmp/invalid.pdf" "$API/ingest")
log "Upload response: \`$R\`  — ingestion health: $(curl -s -o /dev/null -w '%{http_code}' $API/ingestion/status)"

log "\n## 5. Duplicate document uploaded"
F=$(ls data/docs/*.pdf | head -1)
R=$(curl -s -F "file=@$F;filename=dup_copy.pdf" "$API/ingest")
log "Re-upload of $(basename "$F") under a new name: \`$R\`"
rm -f data/docs/dup_copy.pdf

log "\n## 6. High concurrent load"
log "See load-test results (results/load_*); nginx least_conn + per-IP limit_req returns 429 instead of overloading."
R=$(seq 1 300 | xargs -P 100 -I{} curl -s -o /dev/null -w '%{http_code}\n' -m 60 -H 'content-type: application/json' -d "$Q" "$API/query" | sort | uniq -c | tr '\n' ' ')
log "300 requests @100 parallel, status counts: $R"

log "\n## 7. Relevant context unavailable"
for q in "Does travel insurance cover damage to a spacecraft?" "What is the price of Bitcoin today?"; do
  R=$(curl -s -m 60 -H 'content-type: application/json' -d "{\"question\":\"$q\"}" "$API/query" | python3 -c "import sys,json;d=json.load(sys.stdin);print(d['abstained'],'|',d['answer'][:90])")
  log "- $q → abstained=$R"
done
echo; echo "Saved to $OUT"
