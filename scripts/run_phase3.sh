#!/usr/bin/env bash
# Phase 3: Prompt Sensitivity Ablation Study
# Usage: ./scripts/run_phase3.sh [--dry-run]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

source .env 2>/dev/null || true

DRY_RUN=""
for arg in "$@"; do
  if [[ "$arg" == "--dry-run" ]]; then
    DRY_RUN="--dry-run"
  fi
done

echo "=== Phase 3: Prompt Sensitivity Ablation ==="
echo "Start time: $(date)"

python -m src.pipeline.phase3_ablation \
  --data-dir data \
  --config-dir configs \
  ${DRY_RUN}

echo "Done. Results in results/phase3/"
echo "End time: $(date)"
