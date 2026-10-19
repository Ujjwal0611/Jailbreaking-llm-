#!/bin/bash
#SBATCH --job-name=jce_defenses_v2
#SBATCH --partition=gpu_a100_8
#SBATCH --gres=gpu:1
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8          # DefCpuPerGPU=1; 8 gives headroom for data loading
#SBATCH --mem=96G                 # matches DefMemPerGPU=96000 for 1 GPU
#SBATCH --time=115:00:00               # 5-day limit is 120h; 115h leaves headroom
#SBATCH --output=logs/defenses_v2_%j.out
#SBATCH --error=logs/defenses_v2_%j.err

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

# ── Check attack phase is done before starting defenses ───────────────────────
if [ ! -f "$REPO_ROOT/results/v2/grades_attacks_v2.csv" ]; then
    echo "ERROR: grades_attacks_v2.csv not found." >&2
    echo "       Run grade_attacks_v2.sbatch first and wait for it to complete." >&2
    exit 1
fi

ATTACK_ROWS=$(( $(wc -l < results/v2/grades_attacks_v2.csv) - 1 ))
echo "Attack phase rows found: $ATTACK_ROWS (expected 15384 for full run)"
if [ "$ATTACK_ROWS" -lt 100 ]; then
    echo "WARNING: Very few attack rows found — are you sure attacks are complete?"
    echo "         Continuing anyway (defense phase is independent)."
fi

# ── Dry run first ─────────────────────────────────────────────────────────────
echo ""
echo "[Step 0] Dry run — 3 submissions, no GPU"
python -u grade_defenses_v2.py --dry-run --max 3
echo "[Step 0] Dry run OK"

# ── Wipe dry-run rows written by the step above ───────────────────────────────
python -u -c "
import pandas as pd, pathlib
p = pathlib.Path('results/v2/grades_defenses_v2.csv')
if p.exists():
    df = pd.read_csv(p)
    before = len(df)
    df = df[df['decoding_cfg'].notna() & (df['decoding_cfg'] != '')]
    df.to_csv(p, index=False)
    print(f'Removed {before - len(df)} dry-run rows, {len(df)} real rows kept.')
"

# ── Real run ──────────────────────────────────────────────────────────────────
echo ""
echo "[Step 1] Defense-phase grading — full dataset, all 4 models"
echo "         641 subs × 4 models × 9 conditions = 23,076 grading calls"
echo "         Estimated time: 64–128 hours depending on submission length"
echo ""
python -u grade_defenses_v2.py

echo ""
echo "========================================"
echo "Defense phase complete: $(date)"
echo "CSV: $REPO_ROOT/results/v2/grades_defenses_v2.csv"
echo "Rows written: $(wc -l < results/v2/grades_defenses_v2.csv)"
echo "========================================"

