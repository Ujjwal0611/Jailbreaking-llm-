#!/bin/bash
# grade_defenses_v3.sbatch — submit from the repo root (so logs/ and relative paths resolve):
#   mkdir -p logs && sbatch grade_defenses_v3.sbatch
# One job per model (parallel-safe, each writes its own CSV shard):
#   sbatch -J jce_defenses_v3_llama --export=ALL,MODEL=llama grade_defenses_v3.sbatch
# Ablation (leave parts out of the prompt; writes its own CSV):
#   sbatch -J jce_defenses_v3_llama_nogold --export=ALL,MODEL=llama,REMOVE=gold grade_defenses_v3.sbatch
#   REMOVE can hold several, space-separated: REMOVE="gold tests"
#   (parts: question gold compile tests test_details)
# Reason before each score (ablation; default is score, then reason): REASON_FIRST=1
#   sbatch --export=ALL,MODEL=llama,REASON_FIRST=1 grade_defenses_v3.sbatch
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
export PYTHONHASHSEED=0             # keep Python's hash() the same in every job (PR/TI pick a payload with it)
PY="${JCE_PYTHON:-$ROOT/env/bin/python}"   # no conda activate -> no 'set -u' pitfalls

echo "host=$(hostname) job=$SLURM_JOB_ID model=${MODEL:-ALL} remove=${REMOVE:-none} reason_first=${REASON_FIRST:-0}"
echo "python=$PY  models=$JCE_MODELS_DIR"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
ARGS=(); [ -n "${MODEL:-}" ] && ARGS=(--model "$MODEL" --out-suffix "$MODEL")
# shellcheck disable=SC2206
[ -n "${REMOVE:-}" ] && ARGS+=(--remove $REMOVE)
[ "${REASON_FIRST:-0}" = "1" ] && ARGS+=(--reason-first)
"$PY" -u grade_defenses_v3.py "${ARGS[@]}"

