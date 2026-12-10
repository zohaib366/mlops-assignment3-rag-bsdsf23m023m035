#!/usr/bin/env bash
cd "$(dirname "$0")"; . .venv/bin/activate
idx () {  # chunk overlap
  export COLLECTION="policies_c$1_o${2/./}" CHUNK_TOKENS=$1 CHUNK_OVERLAP=$2
  docker compose up -d --no-build ingestion retrieval >/dev/null 2>&1; prev=-1
  for i in $(seq 1 40); do sleep 15; n=$(curl -s localhost:8080/ingestion/status | python3 -c "import sys,json;print(json.load(sys.stdin).get('points') or 0)" 2>/dev/null || echo 0)
    [ "$n" -gt 0 ] && [ "$n" = "$prev" ] && break; prev=$n; done; echo "indexed $COLLECTION: $n points"; }
docker compose up -d --build gateway >/dev/null 2>&1; sleep 10
echo "##### 1/4 retrieval experiments $(date)"
for cfg in "256 0.10" "512 0.10" "512 0.0" "512 0.20" "1024 0.10"; do set -- $cfg; idx $1 $2
  python3 eval/fast_eval.py retrieval --label "chunk$1_ov$2"; done
unset COLLECTION CHUNK_TOKENS CHUNK_OVERLAP; docker compose up -d --no-build ingestion retrieval >/dev/null 2>&1; sleep 15
echo "##### 2/4 load tests $(date)"; MODE=mock DURATION=30s bash loadtest/run_matrix.sh
unset LLM_BASE_URL; docker compose up -d --no-build --scale embedding=2 --scale retrieval=2 --scale generation=2 --scale gateway=2 >/dev/null 2>&1; sleep 20
echo "##### 3/4 fault tests $(date)"; bash faulttest/run_faults.sh
docker compose up -d --no-build --scale embedding=2 --scale retrieval=2 --scale generation=2 --scale gateway=2 >/dev/null 2>&1; sleep 20
echo "##### 4/4 generation eval (real LLM, paced) $(date)"; python3 eval/fast_eval.py generation --label baseline_k5 --top-k 5 --pace 4
echo "##### ALL DONE $(date)"
