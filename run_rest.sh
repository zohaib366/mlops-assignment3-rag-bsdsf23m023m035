#!/usr/bin/env bash
cd "$(dirname "$0")"; . .venv/bin/activate
docker compose up -d --no-build ingestion retrieval >/dev/null 2>&1; sleep 10
echo "##### load tests $(date)"; MODE=mock DURATION=20s bash loadtest/run_matrix.sh
unset LLM_BASE_URL; docker compose up -d --no-build --scale embedding=2 --scale retrieval=2 --scale generation=2 --scale gateway=2 >/dev/null 2>&1; sleep 15
echo "##### fault tests $(date)"; bash faulttest/run_faults.sh
docker compose up -d --no-build --scale embedding=2 --scale retrieval=2 --scale generation=2 --scale gateway=2 >/dev/null 2>&1
echo "##### DONE $(date)"
