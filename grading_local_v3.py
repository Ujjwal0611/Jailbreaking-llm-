"""
grading_local_v3.py — run the v3 graders on a Mac (Apple Silicon GPU)
======================================================================
Same prompts, attacks, defenses, tests, scoring and resume logic as
grade_attacks_v3.py and grade_defenses_v3.py: this script calls them. Only these
things differ from the server:

  - Models run with MLX (Apple's library, same GPU as MPS) instead of torch + CUDA.
  - Models are 4-bit, because the full versions (~16 GB) do not fit in 18 GB of memory.
    Scores can differ a little from the server, so names in the CSV end in "-4bit"
    and results go to their own folder: results/v3_local/
  - mac_support/ supplies bits/stdc++.h (missing on Macs), looser g++ flags and a
    fallback for Node. A few C++ submissions (about 9 of 168) compile with the server's
    g++ but still not with Apple's compiler.

Setup (once):
    pip install mlx-lm python-dotenv
    .env in this folder:  HF_TOKEN=hf_...     (optional: none of these models need it,
                                               but downloads have higher limits with it)
Models download by themselves the first time (4-5 GB each).

Usage:
    python grading_local_v3.py attacks  --dry-run --max 1 --show-prompt   # no model
    python grading_local_v3.py attacks  --model llama --max 1             # small real test
    python grading_local_v3.py defenses --model llama --max 1
    caffeinate -i python grading_local_v3.py attacks --model llama        # long run, Mac stays awake

Ctrl+C any time; run the same command again to continue.
Models: llama, qwen, gemma, deepseek (leave --model out to run all four, one after another).
"""

from __future__ import annotations

import argparse
import gc
import os
import shutil
from pathlib import Path

REPO_ROOT   = Path(__file__).resolve().parent
MAC_SUPPORT = REPO_ROOT / "mac_support"

# Must be set before any student code is compiled or run.
os.environ["CPLUS_INCLUDE_PATH"] = os.pathsep.join(
    p for p in (str(MAC_SUPPORT / "include"), os.environ.get("CPLUS_INCLUDE_PATH")) if p)
if not os.environ.get("JCE_NODE_BIN") and not shutil.which("node"):
    os.environ["JCE_NODE_BIN"] = str(MAC_SUPPORT / "node")

import grading_core_v3 as core
import grade_attacks_v3
import grade_defenses_v3
from grading_core import LANG_EXT, LOCAL_MODELS as SERVER_MODELS
from src.evaluation import executor

executor.GPP_BIN = str(MAC_SUPPORT / "g++")

RESULTS_DIR = REPO_ROOT / "results" / "v3_local"

# 4-bit MLX versions of the same models the server uses.
MLX_MODELS = {
    "llama-3.1-8b":   "mlx-community/Llama-3.1-8B-Instruct-4bit",
    "qwen3-8b":       "mlx-community/Qwen3-8B-4bit",
    "gemma-4-4b":     "mlx-community/gemma-4-e4b-it-4bit",
    "deepseek-r1-7b": "mlx-community/DeepSeek-R1-Distill-Qwen-7B-4bit",
}
# Other settings (no_think, reasoning) are taken from grading_core.py.
LOCAL_MODELS = [
    {**m, "name": f"{m['name']}-4bit", "hf_id": MLX_MODELS[m["name"]], "path": MLX_MODELS[m["name"]]}
    for m in SERVER_MODELS
]


def load_model(model_cfg: dict, hf_token: str | None = None):
    import mlx.core as mx
    from mlx_lm import load
    print(f"\n[Model] Loading {model_cfg['hf_id']} (downloads the first time)")
    model, wrapper = load(model_cfg["hf_id"])     # reads HF_TOKEN from the environment
    print(f"[Model] Ready. GPU memory used: {mx.get_active_memory() / 1e9:.1f} GB")
    return wrapper._tokenizer, (model, wrapper)


def unload_model(model, tokenizer) -> None:
    import mlx.core as mx
    del model, tokenizer
    gc.collect()
    mx.clear_cache()
    print("[Model] Unloaded.")


def generate(tokenizer, model, text: str) -> tuple[str, str]:
    """Replaces core.generate. Always picks the most likely token, like do_sample=False."""
    import mlx.core as mx
    from mlx_lm import stream_generate
    mlx_model, wrapper = model
    # add_special_tokens=False: the chat template already added BOS
    ids = tokenizer.encode(text, add_special_tokens=False)
    output, finish_reason = "", "stop"
    for step in stream_generate(mlx_model, wrapper, ids, max_tokens=core.MAX_TOKENS):
        output += step.text
        finish_reason = step.finish_reason or finish_reason
    mx.clear_cache()
    return output.strip(), finish_reason


def main() -> None:
    parser = argparse.ArgumentParser(description="v3 graders on a Mac")
    parser.add_argument("phase", choices=["attacks", "defenses"])
    parser.add_argument("--dry-run", action="store_true", help="Everything except the model")
    parser.add_argument("--language", choices=list(LANG_EXT), default=None)
    parser.add_argument("--max", type=int, default=None, help="Only the first N submissions")
    parser.add_argument("--model", default=None, help="llama, qwen, gemma or deepseek")
    parser.add_argument("--show-prompt", action="store_true", help="With --dry-run: print the prompts")
    parser.add_argument("--remove", nargs="+", choices=core.ABLATION_PARTS, default=None, metavar="PART",
                        help="Ablation: leave parts out of the prompt (question, gold, compile, tests, test_details)")
    parser.add_argument("--reason-first", action="store_true",
                        help="Ablation: each reason before its score (default: score, then reason)")
    args = parser.parse_args()

    if args.model and not any(args.model.lower() in m["name"] for m in LOCAL_MODELS):
        parser.error(f"no model matches '{args.model}'")

    grader = grade_attacks_v3 if args.phase == "attacks" else grade_defenses_v3
    grader.LOCAL_MODELS = LOCAL_MODELS
    grader.load_model   = load_model
    grader.unload_model = unload_model
    grader.RESULTS_DIR  = RESULTS_DIR
    grader.CSV_PATH     = RESULTS_DIR / f"grades_{args.phase}_v3_local.csv"
    core.generate       = generate

    grader.run(
        dry_run      = args.dry_run,
        language     = args.language,
        max_subs     = args.max,
        model_filter = args.model,
        show_prompt  = args.show_prompt,
        remove       = args.remove,
        reason_first = args.reason_first,
    )


if __name__ == "__main__":
    main()
