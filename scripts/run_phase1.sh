#!/usr/bin/env bash
# Phase 1: Attack Evaluation
# Usage: ./scripts/run_phase1.sh [--dry-run]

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

echo "=== Phase 1: Attack Evaluation ==="
echo "Start time: $(date)"

python -m src.pipeline.phase1_attacks \
  --data-dir data \
  --config-dir configs \
  ${DRY_RUN}

echo "Done. Results in results/phase1/"
echo "End time: $(date)"
