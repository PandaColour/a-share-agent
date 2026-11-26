#!/usr/bin/env bash
# R-016 真实验证包装：默认 Mock 全路径；REAL=1 时请求 real（外部不足自动降级并写 unverified）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$ROOT/outputs/r016_validation_$(date +%Y%m%d_%H%M%S)}"
IDENTITY="${DATA_IDENTITY:-mock}"
if [[ "${REAL:-0}" == "1" ]]; then
  IDENTITY="real"
fi
mkdir -p "$OUT"
cd "$ROOT"
.venv/bin/python main.py \
  --engine v2 \
  --mode both \
  --r016-validate \
  --data-identity "$IDENTITY" \
  --as-of "${AS_OF:-2024-11-04}" \
  --output-dir "$OUT"
echo "R-016 output: $OUT"
echo "NOTE: Mock/degraded path != real Agent session success. See r016_unverified.json."
