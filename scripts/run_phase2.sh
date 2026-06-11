#!/usr/bin/env bash
# Phase 2: Defense Evaluation
# Usage: ./scripts/run_phase2.sh [--dry-run]
# Phase 1 must have already been run (clean scores are re-used from results/phase1/).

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

if [[ ! -f "results/phase1/raw_scores.csv" ]] && [[ -z "$DRY_RUN" ]]; then
  echo "ERROR: results/phase1/raw_scores.csv not found. Run Phase 1 first."
  exit 1
fi

echo "=== Phase 2: Defense Evaluation ==="
echo "Start time: $(date)"

python -m src.pipeline.phase2_defenses \
  --data-dir data \
  --config-dir configs \
  --phase1-results results/phase1/raw_scores.csv \
  ${DRY_RUN}

echo "Done. Results in results/phase2/"
echo "End time: $(date)"
