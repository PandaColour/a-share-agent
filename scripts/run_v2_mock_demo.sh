#!/usr/bin/env bash
# R-015 一键 Mock 演示包装（非新 AC；包装 R-014 CLI）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$ROOT/outputs/v2_mock_demo_$(date +%Y%m%d_%H%M%S)}"
mkdir -p "$OUT"
cd "$ROOT"
.venv/bin/python main.py --mode both --engine v2 --data-identity mock --output-dir "$OUT" --as-of "${AS_OF:-2024-01-02}"
.venv/bin/python - <<PY
from pathlib import Path
from src.research.e2e_demo import build_default_demo
out = Path("$OUT")
r = build_default_demo().run(output_dir=out, as_of="${AS_OF:-2024-01-02}", task_id="shell-demo", settle_as_of="${SETTLE_AS_OF:-2024-01-09}")
print("e2e_ok", r.ok, "steps", r.completed_steps, "artifact", out / "v2_mock_e2e_summary.json")
raise SystemExit(0 if r.ok else 1)
PY
echo "Mock demo output: $OUT"
echo "NOTE: Mock != real market success. See docs/V2_ARCHITECTURE.md and R-016."
