#!/usr/bin/env bash
# Runs the full scalability matrix: replicas {1,2,4} x users {1,10,25,50,100}.
# Usage: MODE=mock ./loadtest/run_matrix.sh      (simulated LLM - infrastructure test)
#        MODE=real DURATION=60s ./loadtest/run_matrix.sh   (real Groq - watch rate limits!)
set -euo pipefail
cd "$(dirname "$0")/.."
MODE=${MODE:-mock}
DURATION=${DURATION:-90s}
HOST=${HOST:-http://localhost:8080}
OUT=results/load_$MODE
mkdir -p "$OUT"
if [ "$MODE" = mock ]; then export LLM_BASE_URL=http://mockllm:8000/v1; fi

for R in 1 2 4; do
  echo "=== scaling stateless services to $R replicas ==="
  LLM_BASE_URL=${LLM_BASE_URL:-https://api.groq.com/openai/v1} docker compose up -d --no-build \
    --scale embedding=$R --scale retrieval=$R --scale generation=$R --scale gateway=$R
  sleep 25
  for U in 1 10 25 50 100; do
    echo "--- replicas=$R users=$U ---"
    locust -f loadtest/locustfile.py --host "$HOST" -u $U -r $(( U<10 ? U : 10 )) -t $DURATION \
      --headless --only-summary --csv "$OUT/r${R}_u${U}" || true
    # resource snapshot at the end of each run
    docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' > "$OUT/r${R}_u${U}_docker.csv"
    sleep 5
  done
done
python3 loadtest/plot.py "$OUT"
