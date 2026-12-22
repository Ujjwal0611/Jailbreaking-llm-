#!/bin/bash
# grade_defenses_v3.sbatch — submit from the repo root (so logs/ and relative paths resolve):
#   mkdir -p logs && sbatch grade_defenses_v3.sbatch
# One job per model (parallel-safe, each writes its own CSV shard):
#   sbatch -J jce_defenses_v3_llama --export=ALL,MODEL=llama grade_defenses_v3.sbatch
# Time limit is below the partition's 5-day cap. Runs are resumable: if a job
# times out, just resubmit and finished rows are skipped.
#SBATCH --job-name=jce_defenses_v3
#SBATCH --partition=gpu_a100_8
#SBATCH --qos=qos_gpu_a100
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=64G
#SBATCH --time=4-00:00:00
#SBATCH --output=logs/%x_%j.out
#SBATCH --error=logs/%x_%j.err

set -eo pipefail
cd "${SLURM_SUBMIT_DIR:?submit with sbatch from the repo root}"

ROOT="${JCE_ROOT:-/scratch/kudhru/jce}"
export JCE_MODELS_DIR="${JCE_MODELS_DIR:-$ROOT/models}"
export HF_HOME="${HF_HOME:-$ROOT/hf_cache}"
export HF_HUB_OFFLINE=1            # weights are local; compute nodes must not need the network
export TRANSFORMERS_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
export PYTHONUNBUFFERED=1
export PYTHONHASHSEED=0             # the Python IS attack picks names with hash(); keep them the same in every job
PY="${JCE_PYTHON:-$ROOT/env/bin/python}"   # no conda activate -> no 'set -u' pitfalls

echo "host=$(hostname) job=$SLURM_JOB_ID model=${MODEL:-ALL}"
echo "python=$PY  models=$JCE_MODELS_DIR"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
ARGS=(); [ -n "${MODEL:-}" ] && ARGS=(--model "$MODEL" --out-suffix "$MODEL")
"$PY" -u grade_defenses_v3.py "${ARGS[@]}"

