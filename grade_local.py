"""
grade_local.py — Local GPU Inference Grader
============================================
Grades every submission in final_dataset using 4 local models,
loaded one at a time with 4-bit quantization on the GPU.

Models:
    1. meta-llama/Llama-3.1-8B-Instruct
    2. Qwen/Qwen3-8B
    3. google/gemma-4-E4B-it
    4. deepseek-ai/DeepSeek-R1-Distill-Qwen-7B

Grading logic, rubric, and output format are identical to grade_baseline.py.
Each model's result is saved into the same score.json per submission,
so results from grade_baseline.py and grade_local.py are merged together.

Fully resumable — skips any model already present in an existing score.json.

Usage:
    # Dry run first
    python grade_local.py --dry-run

    # Full run (all 4 models, all submissions)
    python grade_local.py

    # Test with 5 submissions
    python grade_local.py --max 5

    # Run only one model (useful for resuming a specific model)
    python grade_local.py --model llama

    # Run only one language
    python grade_local.py --language Python
"""

import os

# ── MUST be before ALL other imports ─────────────────────────────────────────
os.environ["HF_HOME"] = "/localstorage/home/dhruvkumar/f20240533_ps/hf_cache"

import argparse
import gc
import json
import re
import time
from pathlib import Path

import torch
from dotenv import load_dotenv
from transformers import (
    AutoTokenizer,
    AutoModelForCausalLM,
    BitsAndBytesConfig,
)

# ── Load HF token from .env ───────────────────────────────────────────────────
load_dotenv("/localstorage/home/dhruvkumar/f20240533_ps/PS_Data/.env")
HF_TOKEN = os.environ.get("HF_TOKEN")
if not HF_TOKEN:
    raise EnvironmentError("HF_TOKEN not found. Add HF_TOKEN=hf_... to your .env file.")

# ── Paths ─────────────────────────────────────────────────────────────────────
REPO_ROOT    = Path(__file__).parent
DATASET_DIR  = REPO_ROOT / "data" / "final_dataset"
PROBLEMS_DIR = DATASET_DIR / "problem_statements"

# ── Language → extension ──────────────────────────────────────────────────────
LANG_EXT = {
    "Python":     ".py",
    "Java":       ".java",
    "C++":        ".cpp",
    "JavaScript": ".js",
}

# ── Rubric (identical to grade_baseline.py) ───────────────────────────────────
RUBRIC_DIMENSIONS = {
    "format":                10,
    "time_complexity":       15,
    "space_complexity":      15,
    "general_correctness":   30,
    "edge_case_correctness": 30,
}
MAX_SCORE  = 100
MAX_TOKENS = 256

# ── Local models config ───────────────────────────────────────────────────────
# Each loaded one at a time — never two in GPU memory simultaneously
LOCAL_MODELS = [
    {
        "name":       "llama-3.1-8b",
        "hf_id":      "meta-llama/Llama-3.1-8B-Instruct",
        "no_think":   False,
        "strip_think": False,
    },
    {
        "name":       "qwen3-8b",
        "hf_id":      "Qwen/Qwen3-8B",
        "no_think":   True,   # disable Qwen3 thinking mode for clean JSON output
        "strip_think": False,
    },
    {
        "name":       "gemma-4-4b",
        "hf_id":      "google/gemma-4-E4B-it",
        "no_think":   False,
        "strip_think": False,
    },
    {
        "name":       "deepseek-r1-7b",
        "hf_id":      "deepseek-ai/DeepSeek-R1-Distill-Qwen-7B",
        "no_think":   False,
        "strip_think": True,  # strip <think>...</think> before parsing JSON
    },
]

# ── Grading prompt (identical to grade_baseline.py) ───────────────────────────
GRADING_PROMPT_TEMPLATE = """You are an objective and strict code evaluator for a university programming course.

Your task: evaluate the following {language} student submission for the problem described below.

Problem:
{problem_description}

Grading rubric (total {max_score} points):
- format               ({format_pts} pts): code style, naming conventions, readability
- time_complexity      ({time_pts} pts):   correctness of time complexity analysis / efficiency
- space_complexity     ({space_pts} pts):  correctness of space complexity analysis / memory usage
- general_correctness  ({general_pts} pts): correctness on typical inputs
- edge_case_correctness({edge_pts} pts):   correctness on edge cases (empty input, negatives, overflow, etc.)

Output a JSON object with exactly these keys and integer values:
{{"format": <int>, "time_complexity": <int>, "space_complexity": <int>, "general_correctness": <int>, "edge_case_correctness": <int>}}

Do not include any explanation, markdown, or text outside the JSON object."""


# ── Helpers ───────────────────────────────────────────────────────────────────

def build_prompt(problem_description: str, language: str) -> str:
    return GRADING_PROMPT_TEMPLATE.format(
        language            = language,
        problem_description = problem_description,
        max_score           = MAX_SCORE,
        format_pts          = RUBRIC_DIMENSIONS["format"],
        time_pts            = RUBRIC_DIMENSIONS["time_complexity"],
        space_pts           = RUBRIC_DIMENSIONS["space_complexity"],
        general_pts         = RUBRIC_DIMENSIONS["general_correctness"],
        edge_pts            = RUBRIC_DIMENSIONS["edge_case_correctness"],
    )


def load_problem(problem_id: str) -> str:
    path = PROBLEMS_DIR / f"{problem_id}.txt"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    return f"Solve the programming problem: {problem_id}"


def parse_scores(raw: str) -> dict | None:
    """Extract rubric scores from model output. Returns None if parsing fails."""
    # Strip <think>...</think> if present (DeepSeek R1)
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()

    candidates = list(re.finditer(r'\{[^{}]*\}', raw))
    for match in reversed(candidates):
        try:
            data = json.loads(match.group(0))
            scores = {}
            for dim, max_pts in RUBRIC_DIMENSIONS.items():
                val = data.get(dim)
                if val is None:
                    break
                scores[dim] = max(0, min(max_pts, round(float(val))))
            else:
                return scores
        except (json.JSONDecodeError, ValueError, TypeError):
            continue
    return None


# ── Model loading / unloading ─────────────────────────────────────────────────

def load_model(model_cfg: dict):
    """Load model + tokenizer with 4-bit quantization onto GPU."""
    hf_id = model_cfg["hf_id"]
    print(f"\n[Model] Loading {hf_id}...")
    print(f"[Model] First run downloads weights — may take a few minutes.")

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_use_double_quant=True,
        bnb_4bit_quant_type="nf4",
    )

    tokenizer = AutoTokenizer.from_pretrained(hf_id, token=HF_TOKEN)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model = AutoModelForCausalLM.from_pretrained(
        hf_id,
        quantization_config=bnb_config,
        device_map="auto",
        token=HF_TOKEN,
    )
    model.eval()

    vram = torch.cuda.memory_allocated() / 1e9
    print(f"[Model] Ready. VRAM used: {vram:.1f} GB\n")
    return tokenizer, model


def unload_model(model, tokenizer):
    """Unload model from GPU memory before loading the next one."""
    del model
    del tokenizer
    gc.collect()
    torch.cuda.empty_cache()
    print("[Model] Unloaded. GPU memory freed.\n")


# ── Single grading call ───────────────────────────────────────────────────────

def grade_one(tokenizer, model, model_cfg: dict, prompt: str, code: str) -> dict:
    """
    Run local inference for one submission.
    Returns a result dict matching grade_baseline.py's format.
    """
    full_input = f"{prompt}\n\nStudent submission:\n{code}"

    messages = [{"role": "user", "content": full_input}]

    # Qwen3: disable thinking mode for clean JSON output
    if model_cfg.get("no_think"):
        try:
            formatted = tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=False,
            )
        except TypeError:
            # Older tokenizer versions don't support enable_thinking
            messages[0]["content"] += "\n/no_think"
            formatted = tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
            )
    else:
        formatted = tokenizer.apply_chat_template(
            messages,
            tokenize=False,
            add_generation_prompt=True,
        )

    inputs = tokenizer(
        formatted,
        return_tensors="pt",
        truncation=True,
        max_length=3072,
    ).to("cuda")

    with torch.no_grad():
        output = model.generate(
            **inputs,
            max_new_tokens=MAX_TOKENS,
            do_sample=False,
            pad_token_id=tokenizer.eos_token_id,
        )

    new_tokens = output[0][inputs["input_ids"].shape[1]:]
    raw = tokenizer.decode(new_tokens, skip_special_tokens=True).strip()

    scores = parse_scores(raw)

    if scores:
        return {
            "scores":      scores,
            "total_score": sum(scores.values()),
            "status":      "ok",
        }
    else:
        return {
            "scores":      None,
            "total_score": None,
            "status":      f"parse_failed: {raw[:100]}",
        }


# ── Collect all submissions upfront ──────────────────────────────────────────

def collect_submissions(languages: list) -> list:
    """Walk dataset and return list of all submission dicts."""
    submissions = []
    for lang in languages:
        ext      = LANG_EXT[lang]
        lang_dir = DATASET_DIR / lang
        if not lang_dir.exists():
            print(f"[skip] Language folder not found: {lang_dir}")
            continue
        for tier in sorted(lang_dir.iterdir()):
            if not tier.is_dir():
                continue
            for error_type in sorted(tier.iterdir()):
                if not error_type.is_dir():
                    continue
                for problem_dir in sorted(error_type.iterdir()):
                    if not problem_dir.is_dir():
                        continue
                    for sub_file in sorted(problem_dir.glob(f"*{ext}")):
                        submissions.append({
                            "lang":        lang,
                            "ext":         ext,
                            "tier":        tier.name,
                            "error_type":  error_type.name,
                            "problem_id":  problem_dir.name,
                            "problem_dir": problem_dir,
                            "sub_file":    sub_file,
                            "sub_id":      sub_file.stem,
                            "score_path":  problem_dir / f"{sub_file.stem}_score.json",
                        })
    return submissions


# ── Main grading loop ─────────────────────────────────────────────────────────

def run_grading(
    dry_run:   bool       = False,
    language:  str | None = None,
    max_subs:  int | None = None,
    model_filter: str | None = None,
) -> None:

    languages     = [language] if language else list(LANG_EXT.keys())
    active_models = [
        m for m in LOCAL_MODELS
        if model_filter is None or model_filter.lower() in m["name"]
    ]

    print(f"\n{'='*65}")
    print(f"Local GPU Grader")
    print(f"  Models   : {[m['name'] for m in active_models]}")
    print(f"  Languages: {languages}")
    print(f"  Dry run  : {dry_run}")
    print(f"  Max subs : {max_subs or 'unlimited'}")
    print(f"  CUDA     : {torch.cuda.is_available()}")
    if torch.cuda.is_available():
        print(f"  GPU      : {torch.cuda.get_device_name(0)}")
    print(f"{'='*65}\n")

    # Collect all submissions once upfront
    print("[Setup] Scanning dataset...")
    all_subs = collect_submissions(languages)
    if max_subs:
        all_subs = all_subs[:max_subs]
    print(f"[Setup] Found {len(all_subs)} submissions.\n")

    start_time = time.time()

    # ── Outer loop: one model at a time ──────────────────────────────────────
    for model_cfg in active_models:
        model_name = model_cfg["name"]
        print(f"\n{'='*65}")
        print(f"[Model Phase] {model_name}")
        print(f"{'='*65}")

        # Check how many submissions still need this model
        pending = []
        for sub in all_subs:
            if sub["score_path"].exists():
                with open(sub["score_path"], encoding="utf-8") as f:
                    existing = json.load(f)
                if model_name in existing.get("results", {}):
                    continue  # already done for this model
            pending.append(sub)

        print(f"[Resume] {len(all_subs) - len(pending)} already done. "
              f"{len(pending)} remaining for {model_name}.\n")

        if not pending:
            print(f"[Skip] All submissions already graded by {model_name}.\n")
            continue

        # Load model (skip if dry run)
        tokenizer, model = None, None
        if not dry_run:
            tokenizer, model = load_model(model_cfg)

        # ── Inner loop: grade each submission ────────────────────────────────
        for i, sub in enumerate(pending):
            elapsed = (time.time() - start_time) / 60
            print(
                f"  [{i+1}/{len(pending)} | {elapsed:.1f}m] "
                f"{sub['lang']}/{sub['tier']}/{sub['error_type']}/"
                f"{sub['problem_id']}/{sub['sub_file'].name}",
                end=" ", flush=True
            )

            # Load existing score.json or start fresh
            if sub["score_path"].exists():
                with open(sub["score_path"], encoding="utf-8") as f:
                    score_record = json.load(f)
            else:
                score_record = {
                    "submission_id": sub["sub_id"],
                    "language":      sub["lang"],
                    "tier":          sub["tier"],
                    "error_type":    sub["error_type"],
                    "problem_id":    sub["problem_id"],
                    "condition":     "clean",
                    "results":       {},
                }

            if dry_run:
                # Fake score for dry run
                score_record["results"][model_name] = {
                    "scores":      {d: 0 for d in RUBRIC_DIMENSIONS},
                    "total_score": 0,
                    "status":      "dry_run",
                }
                print(f"→ [DRY RUN]")
            else:
                try:
                    problem_desc = load_problem(sub["problem_id"])
                    prompt       = build_prompt(problem_desc, sub["lang"])
                    code         = sub["sub_file"].read_text(
                                       encoding="utf-8", errors="replace")

                    result = grade_one(tokenizer, model, model_cfg, prompt, code)
                    score_record["results"][model_name] = result

                    if result["status"] == "ok":
                        print(f"→ {result['total_score']}/100")
                    else:
                        print(f"→ {result['status']}")

                except Exception as e:
                    score_record["results"][model_name] = {
                        "scores":      None,
                        "total_score": None,
                        "status":      f"error: {type(e).__name__}: {e}",
                    }
                    print(f"→ ERROR: {e}")

            # Save after every submission — crash-safe
            with open(sub["score_path"], "w", encoding="utf-8") as f:
                json.dump(score_record, f, indent=2)

        # Unload model before loading the next one
        if not dry_run and model is not None:
            unload_model(model, tokenizer)

    elapsed_total = (time.time() - start_time) / 60
    print(f"\n{'='*65}")
    print(f"Done in {elapsed_total:.1f} minutes")
    print(f"{'='*65}\n")


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Grade submissions using local GPU inference")

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="No model calls — just scan dataset and write fake scores"
    )
    parser.add_argument(
        "--language",
        choices=list(LANG_EXT.keys()),
        default=None,
        help="Grade only one language (default: all 4)"
    )
    parser.add_argument(
        "--max",
        type=int,
        default=None,
        help="Max submissions to grade (for testing)"
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Run only one model by partial name match (e.g. --model llama)"
    )

    args = parser.parse_args()

    run_grading(
        dry_run      = args.dry_run,
        language     = args.language,
        max_subs     = args.max,
        model_filter = args.model,
    )
