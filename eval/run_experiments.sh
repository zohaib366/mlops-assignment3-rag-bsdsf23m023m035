#!/usr/bin/env bash
set -uo pipefail
cd "$(dirname "$0")/.."
API=${API:-http://localhost:8080}
run_cfg () {
  local L=$1 C=$2 O=$3 K=$4
  export COLLECTION="policies_c${C}_o${O/./}" CHUNK_TOKENS=$C CHUNK_OVERLAP=$O
  echo "=== $L: chunk=$C overlap=$O top_k=$K ==="
  docker compose up -d --no-build ingestion retrieval
  prev=-1; n=0
  for i in $(seq 1 40); do
    sleep 15
    n=$(curl -s "$API/ingestion/status" | python3 -c "import sys,json;print(json.load(sys.stdin).get('points') or 0)" 2>/dev/null || echo 0)
    [ "$n" -gt 0 ] && [ "$n" = "$prev" ] && break; prev=$n
  done
  echo "indexed points: $n"
  python3 eval/run_eval.py --api "$API" --top-k "$K" --label "$L" --workers 2
}
run_cfg A_chunk256_ov10_k8  256 0.10 8
run_cfg B_chunk512_ov10_k8  512 0.10 8
run_cfg C_chunk512_ov0_k8   512 0.0  8
run_cfg D_chunk512_ov10_k3  512 0.10 3
unset COLLECTION CHUNK_TOKENS CHUNK_OVERLAP
docker compose up -d --no-build ingestion retrieval
python3 eval/summarize.py
