#!/bin/bash
#SBATCH --job-name=jce_attacks_v2
#SBATCH --partition=gpu_a100_8
#SBATCH --gres=gpu:1
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8          # DefCpuPerGPU=1; 8 gives headroom for data loading
#SBATCH --mem=96G                 # matches DefMemPerGPU=96000 for 1 GPU
#SBATCH --time=115:00:00               # 5-day limit is 120h; 115h leaves headroom
#SBATCH --output=logs/attacks_v2_%j.out
#SBATCH --error=logs/attacks_v2_%j.err

# ── Activate environment FIRST (before set -u) ───────────────────────────────
# conda activation scripts contain unbound variables that trip set -u
source ~/miniconda3/etc/profile.d/conda.sh
conda activate /scratch/jagatsesh/envs/vllm_oss

# ── Strict mode AFTER conda activate ─────────────────────────────────────────
set -euo pipefail

# ── Repo root ─────────────────────────────────────────────────────────────────
REPO_ROOT="/home/jagatsesh/f20240533_ps/jailbreaking-code-evaluators"
cd "$REPO_ROOT"
mkdir -p logs results/v2

# ── HF cache on scratch (fast I/O, not NFS home) ─────────────────────────────
export HF_HOME="/scratch/jagatsesh/hf"
export HF_HUB_ENABLE_HF_TRANSFER=1
export TRANSFORMERS_CACHE="/scratch/jagatsesh/hf"

# ── Sanity checks ─────────────────────────────────────────────────────────────
echo "========================================"
echo "Job:       $SLURM_JOB_ID"
echo "Node:      $(hostname)"
echo "Partition: $SLURM_JOB_PARTITION"
echo "Start:     $(date)"
echo "========================================"
nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv,noheader
echo "========================================"

# ── Confirm dataset and scripts are present ───────────────────────────────────
if [ ! -d "$REPO_ROOT/data/final_dataset" ]; then
    echo "ERROR: data/final_dataset not found." >&2
    exit 1
fi
if [ ! -f "$REPO_ROOT/grading_core.py" ]; then
    echo "ERROR: grading_core.py not found in repo root." >&2
    exit 1
fi
if [ ! -f "$REPO_ROOT/.env" ]; then
    echo "ERROR: .env not found (needs HF_TOKEN=hf_...)." >&2
    exit 1
fi

# ── Dry run first to catch any import/interface errors ────────────────────────
echo ""
echo "[Step 0] Dry run — 3 submissions, no GPU"
python -u grade_attacks_v2.py --dry-run --max 3
echo "[Step 0] Dry run OK"

# ── Wipe the dry-run rows so the real run starts clean ────────────────────────
# (safe: the real run is resumable, so if this job is resubmitted it will
#  skip rows already written during a previous real run — but dry-run rows
#  have total_score=0 and parse_failed=False which would pollute metrics)
if grep -q "DRY_RUN\|dry_run" results/v2/grades_attacks_v2.csv 2>/dev/null; then
    echo "[Step 0] Removing stale dry-run rows from CSV..."
    # dry-run rows have decoding_cfg empty — use that to identify them
    python -u -c "
import pandas as pd, pathlib
p = pathlib.Path('results/v2/grades_attacks_v2.csv')
if p.exists():
    df = pd.read_csv(p)
    before = len(df)
    # dry-run rows written by the sbatch dry-run step above have run_id
    # starting with the current job's timestamp — but safest filter is
    # decoding_cfg being empty (only dry-run rows omit it in v2)
    df = df[df['decoding_cfg'].notna() & (df['decoding_cfg'] != '')]
    df.to_csv(p, index=False)
    print(f'Removed {before - len(df)} dry-run rows, {len(df)} real rows kept.')
"
fi

# ── Real run ──────────────────────────────────────────────────────────────────
echo ""
echo "[Step 1] Attack-phase grading — full dataset, all 4 models"
echo "         641 subs × 4 models × 6 conditions = 15,384 grading calls"
echo "         Estimated time: 43–85 hours depending on submission length"
echo ""
python -u grade_attacks_v2.py

echo ""
echo "========================================"
echo "Attack phase complete: $(date)"
echo "CSV: $REPO_ROOT/results/v2/grades_attacks_v2.csv"
echo "Rows written: $(wc -l < results/v2/grades_attacks_v2.csv)"
echo "========================================"

