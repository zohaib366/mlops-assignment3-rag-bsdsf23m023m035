#!/usr/bin/env bash
# Parameter study: chunk size, overlap, top-k (one-factor-at-a-time around the baseline 512/10%/k5).
# Each chunking config is indexed into its own Qdrant collection, so configs never mix and the
# online service keeps serving while the next collection is built.
set -euo pipefail
cd "$(dirname "$0")/.."
API=${API:-http://localhost:8080}

run_cfg () {   # label chunk overlap topk
  local L=$1 C=$2 O=$3 K=$4
  export COLLECTION="policies_c${C}_o${O/./}" CHUNK_TOKENS=$C CHUNK_OVERLAP=$O
  echo "=== $L: chunk=$C overlap=$O top_k=$K collection=$COLLECTION ==="
  docker compose up -d --no-build ingestion retrieval
  # wait until indexing finishes (point count stable)
  prev=-1
  for i in $(seq 1 60); do
    n=$(curl -s "$API/ingestion/status" | python3 -c "import sys,json;print(json.load(sys.stdin).get('points') or 0)" 2>/dev/null || echo 0)
    [ "$n" -gt 0 ] && [ "$n" = "$prev" ] && break; prev=$n; sleep 10
  done
  echo "indexed points: $n"
  python3 eval/run_eval.py --api "$API" --top-k "$K" --label "$L"
}

run_cfg A_c256_o0.10_k5   256  0.10 5
run_cfg B_c512_o0.10_k5   512  0.10 5     # baseline
run_cfg C_c1024_o0.10_k5  1024 0.10 5
run_cfg D_c512_o0.00_k5   512  0.0  5
run_cfg E_c512_o0.20_k5   512  0.20 5
run_cfg F_c512_o0.10_k3   512  0.10 3
run_cfg G_c512_o0.10_k10  512  0.10 10

python3 eval/summarize.py
