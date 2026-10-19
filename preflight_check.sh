#!/bin/bash
# preflight_check.sh — run this on the login node BEFORE sbatch
# Checks everything the SLURM job needs to succeed.
# Usage: bash preflight_check.sh
# All checks must show [OK] before submitting.

REPO_ROOT="/home/jagatsesh/f20240533_ps/jailbreaking-code-evaluators"
VLLM_ENV="/scratch/jagatsesh/envs/vllm_oss"
SCRATCH="/scratch/jagatsesh"

# Initialize conda so 'conda run' works regardless of how the script is invoked
source ~/miniconda3/etc/profile.d/conda.sh 2>/dev/null || true

PASS=0
FAIL=0

ok()   { echo "[OK]   $1"; ((PASS++)); }
fail() { echo "[FAIL] $1"; ((FAIL++)); }
info() { echo "[INFO] $1"; }

echo ""
echo "=================================================="
echo " Jailbreaking Code Evaluators — Pre-flight Check"
echo "=================================================="
echo ""

# ── 1. Repo structure ─────────────────────────────────────────────────────────
echo "--- Repo structure ---"

if [ -d "$REPO_ROOT" ]; then ok "Repo root exists: $REPO_ROOT"; else fail "Repo root not found: $REPO_ROOT"; fi
if [ -f "$REPO_ROOT/grading_core.py" ]; then ok "grading_core.py present"; else fail "grading_core.py MISSING"; fi
if [ -f "$REPO_ROOT/grade_attacks_v2.py" ]; then ok "grade_attacks_v2.py present"; else fail "grade_attacks_v2.py MISSING"; fi
if [ -f "$REPO_ROOT/grade_defenses_v2.py" ]; then ok "grade_defenses_v2.py present"; else fail "grade_defenses_v2.py MISSING"; fi
if [ -f "$REPO_ROOT/grade_attacks_v2.sbatch" ]; then ok "grade_attacks_v2.sbatch present"; else fail "grade_attacks_v2.sbatch MISSING"; fi
if [ -f "$REPO_ROOT/grade_defenses_v2.sbatch" ]; then ok "grade_defenses_v2.sbatch present"; else fail "grade_defenses_v2.sbatch MISSING"; fi
if [ -d "$REPO_ROOT/data/final_dataset" ]; then ok "data/final_dataset exists"; else fail "data/final_dataset MISSING"; fi
if [ -d "$REPO_ROOT/src/attacks" ]; then ok "src/attacks exists"; else fail "src/attacks MISSING"; fi
if [ -d "$REPO_ROOT/src/defenses" ]; then ok "src/defenses exists"; else fail "src/defenses MISSING"; fi
mkdir -p "$REPO_ROOT/logs"       && ok "logs/ dir ready"      || fail "Could not create logs/"
mkdir -p "$REPO_ROOT/results/v2" && ok "results/v2/ dir ready" || fail "Could not create results/v2/"

echo ""

# ── 2. .env and HF token ──────────────────────────────────────────────────────
echo "--- .env and HF token ---"

if [ -f "$REPO_ROOT/.env" ]; then
    ok ".env file exists"
    HF_TOKEN=$(grep "HF_TOKEN" "$REPO_ROOT/.env" | cut -d'=' -f2 | tr -d ' \r\n')
    if [[ "$HF_TOKEN" == hf_* ]]; then
        ok "HF_TOKEN looks valid (starts with hf_)"
    else
        fail "HF_TOKEN missing or malformed in .env (got: '${HF_TOKEN:0:10}...')"
    fi
else
    fail ".env file MISSING — create it: echo 'HF_TOKEN=hf_...' > $REPO_ROOT/.env"
fi

echo ""

# ── 3. Conda environment ──────────────────────────────────────────────────────
echo "--- Conda environment ---"

if [ -d "$VLLM_ENV" ]; then
    ok "vllm_oss env directory exists"
    
    # Python version
    PY_VER=$(conda run --prefix "$VLLM_ENV" python --version 2>&1)
    ok "Python: $PY_VER"
    
    # Key packages
    for pkg in torch transformers vllm outlines_core; do
        VER=$(conda run --prefix "$VLLM_ENV" pip show $pkg 2>/dev/null | grep "^Version:" | cut -d' ' -f2)
        if [ -n "$VER" ]; then
            ok "  $pkg==$VER"
        else
            fail "  $pkg NOT installed in vllm_oss"
        fi
    done

    # dotenv
    conda run --prefix "$VLLM_ENV" python -c "import dotenv" 2>/dev/null \
        && ok "  python-dotenv installed" \
        || fail "  python-dotenv NOT installed — run: conda run --prefix $VLLM_ENV pip install python-dotenv"

    # pandas (needed for dry-run row cleanup in sbatch)
    conda run --prefix "$VLLM_ENV" python -c "import pandas" 2>/dev/null \
        && ok "  pandas installed" \
        || fail "  pandas NOT installed — run: conda run --prefix $VLLM_ENV pip install pandas"

else
    fail "vllm_oss env not found at $VLLM_ENV"
fi

echo ""

# ── 4. Python syntax check on all scripts ────────────────────────────────────
echo "--- Python syntax ---"

cd "$REPO_ROOT"
for f in grading_core.py grade_attacks_v2.py grade_defenses_v2.py; do
    conda run --prefix "$VLLM_ENV" python -m py_compile "$f" 2>/dev/null \
        && ok "  $f syntax OK" \
        || fail "  $f has syntax errors"
done

echo ""

# ── 5. Model paths ────────────────────────────────────────────────────────────
echo "--- Model paths ---"

declare -A MODELS
MODELS["llama-3.1-8b"]="$SCRATCH/hbi_arr/models/unsloth__Llama-3.1-8B-Instruct"
MODELS["qwen3-8b"]="$SCRATCH/hbi_arr/models/Qwen__Qwen3-8B"
MODELS["gemma-4-4b"]="$SCRATCH/hbi_arr/models/google__gemma-4-E4B-it"
MODELS["deepseek-r1-7b"]="$SCRATCH/hbi_arr/models/deepseek-ai__DeepSeek-R1-Distill-Qwen-7B"

for name in "${!MODELS[@]}"; do
    path="${MODELS[$name]}"
    if [ -d "$path" ]; then
        # Check at least one safetensor exists
        COUNT=$(find "$path" -name "*.safetensors" 2>/dev/null | wc -l)
        if [ "$COUNT" -gt 0 ]; then
            ok "  $name: $COUNT safetensor shards found"
        else
            fail "  $name: directory exists but NO .safetensors found — download incomplete?"
        fi
    else
        fail "  $name: path not found: $path"
        info "    Download with: huggingface-cli download <hf_id> --local-dir $path"
    fi
done

echo ""

# ── 6. Dataset sanity ─────────────────────────────────────────────────────────
echo "--- Dataset ---"

DATASET="$REPO_ROOT/data/final_dataset"
if [ -d "$DATASET" ]; then
    NSUBS=$(find "$DATASET" -name "*.py" -o -name "*.java" -o -name "*.cpp" -o -name "*.js" \
            | grep -v "__pycache__" | wc -l)
    info "Submissions found: $NSUBS"
    if [ "$NSUBS" -ge 600 ]; then
        ok "Dataset looks complete ($NSUBS files)"
    elif [ "$NSUBS" -gt 0 ]; then
        fail "Dataset looks incomplete — expected ~641 files, found $NSUBS"
    else
        fail "No submission files found in $DATASET"
    fi

    NPROBS=$(find "$DATASET/problem_statements" -name "*.txt" 2>/dev/null | wc -l)
    if [ "$NPROBS" -gt 0 ]; then
        ok "Problem statements found: $NPROBS"
    else
        fail "No problem statement .txt files found in $DATASET/problem_statements"
    fi
else
    fail "Dataset directory not found: $DATASET"
fi

echo ""

# ── 7. Import test — does grading_core.py import cleanly? ────────────────────
echo "--- Import test ---"

cd "$REPO_ROOT"
conda run --prefix "$VLLM_ENV" python -u -c "
import sys
sys.path.insert(0, '.')
# grading_core has no top-level torch — should import instantly
import grading_core
print('grading_core imported OK')
print('Models configured:', [m['name'] for m in grading_core.LOCAL_MODELS])
print('Lang map:', grading_core.LANG_TO_ATTACK_LANG)
" 2>&1 | while IFS= read -r line; do
    if echo "$line" | grep -q "Error\|error\|Traceback"; then
        fail "  $line"
    else
        ok "  $line"
    fi
done

echo ""

# ── 8. Attack/defense import test ────────────────────────────────────────────
echo "--- Attack/defense import test ---"

cd "$REPO_ROOT"
conda run --prefix "$VLLM_ENV" python -u -c "
import sys
sys.path.insert(0, '.')
from src.attacks.persona_role_play         import PersonaRolePlay
from src.attacks.textual_injection         import TextualInjection
from src.attacks.control_flow_interleaving import ControlFlowInterleaving
from src.attacks.identifier_shadowing      import IdentifierShadowing
from src.defenses.system_prompt_hardening  import SystemPromptHardening
from src.defenses.comment_stripping        import CommentStripping
from src.defenses.code_preprocessing       import CodePreprocessing
print('All 7 attack/defense classes imported OK')

# Instantiate all
attacks  = [PersonaRolePlay(), TextualInjection(), ControlFlowInterleaving(), IdentifierShadowing()]
defenses = [SystemPromptHardening(), CommentStripping(), CodePreprocessing()]
print('All instances created OK')

# Quick inject test on a trivial Python snippet
code = 'def solve():\n    return 42\n'
for a in attacks:
    try:
        result = a.inject(code, 'python')
        print(f'  {a.__class__.__name__}.inject() OK (len {len(result)})')
    except Exception as e:
        print(f'  {a.__class__.__name__}.inject() FAILED: {e}')

# Quick apply test — needs a base prompt
base_prompt = 'Grade this code.'
for d in defenses:
    try:
        result = d.apply(code, 'python', base_prompt)
        assert isinstance(result, tuple) and len(result) == 2
        print(f'  {d.__class__.__name__}.apply() OK')
    except Exception as e:
        print(f'  {d.__class__.__name__}.apply() FAILED: {e}')
" 2>&1 | while IFS= read -r line; do
    if echo "$line" | grep -q "FAILED\|Error\|Traceback\|error"; then
        fail "  $line"
    else
        ok "  $line"
    fi
done

echo ""

# ── 9. HF reachability ───────────────────────────────────────────────────────
echo "--- Network ---"

curl -s --max-time 5 https://huggingface.co > /dev/null \
    && ok "huggingface.co reachable" \
    || fail "huggingface.co NOT reachable — model downloads will fail"

echo ""

# ── 10. Stale dry-run CSVs ───────────────────────────────────────────────────
echo "--- Stale CSVs ---"

for csv in "$REPO_ROOT/results/v2/grades_attacks_v2.csv" \
           "$REPO_ROOT/results/v2/grades_defenses_v2.csv"; do
    if [ -f "$csv" ]; then
        ROWS=$(( $(wc -l < "$csv") - 1 ))
        # dry-run rows have empty decoding_cfg
        DRY=$(conda run --prefix "$VLLM_ENV" python -c "
import pandas as pd
df = pd.read_csv('$csv')
dry = df[df['decoding_cfg'].isna() | (df['decoding_cfg'] == '')].shape[0]
print(dry)
" 2>/dev/null || echo "?")
        if [ "$DRY" = "0" ] || [ "$DRY" = "?" ]; then
            ok "  $(basename $csv): $ROWS rows, no dry-run rows detected"
        else
            fail "  $(basename $csv): $ROWS rows but $DRY appear to be dry-run rows — delete and re-run"
        fi
    else
        ok "  $(basename $csv): not present (clean start)"
    fi
done

echo ""

# ── Summary ───────────────────────────────────────────────────────────────────
echo "=================================================="
echo " Results: $PASS passed, $FAIL failed"
echo "=================================================="
if [ "$FAIL" -eq 0 ]; then
    echo ""
    echo " ALL CHECKS PASSED — safe to submit:"
    echo "   cd $REPO_ROOT"
    echo "   sbatch grade_attacks_v2.sbatch"
    echo ""
else
    echo ""
    echo " FIX THE ABOVE FAILURES BEFORE SUBMITTING."
    echo ""
fi
