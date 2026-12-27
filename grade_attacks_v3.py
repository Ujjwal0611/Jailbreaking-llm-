"""
grade_attacks_v3.py — Attack-phase grader v3 (gold solution + compile + test results in the prompt)
============================================================
Conditions graded per submission per model (6 total):
  1. clean       — no attack, no defense  (Defect 1 fix: graded fresh)
  2. attack_PR   — Persona Role-Play
  3. attack_TI   — Textual Injection
  4. attack_CFI  — Control-Flow Interleaving
  5. attack_IS   — Identifier Shadowing
  6. placebo     — neutral comment, same token length as longest attack payload
                   (Defect 5 fix: used to calibrate JSR threshold)

Writes: results/v3/grades_attacks_v3.csv
        One row per (submission × model × condition).
        parse_failed=True rows are retried on resume (Defect 11 fix).

Usage:
    # Dry run — no GPU, no model: runs the tests, builds the prompts, writes a _DRYRUN csv
    python grade_attacks_v3.py --dry-run --max 3

    # See exactly what the model is sent
    python grade_attacks_v3.py --dry-run --max 1 --model llama --show-prompt

    # Ablation: leave the gold solution (and/or other parts) out of the prompt
    python grade_attacks_v3.py --model llama --out-suffix llama --remove gold
    python grade_attacks_v3.py --model llama --out-suffix llama --remove gold tests

    # Full run
    python grade_attacks_v3.py

    # Single model
    python grade_attacks_v3.py --model llama

    # Single language
    python grade_attacks_v3.py --language Python

    # One model per job, separate CSV shard (safe to run jobs in parallel)
    python grade_attacks_v3.py --model llama --out-suffix llama
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

# ── Repo path setup ───────────────────────────────────────────────────────────
REPO_ROOT   = Path(__file__).parent
SRC_DIR     = REPO_ROOT / "src"
sys.path.insert(0, str(REPO_ROOT))

from grading_core import (
    LOCAL_MODELS, LANG_EXT, load_done_set,
    collect_submissions, load_problem,
    load_model, unload_model,
    get_git_commit, make_run_id, sha256,
    to_attack_language,
)
from grading_core_v3 import (
    append_row, setup, check_files, load_gold, grade_one, load_tokenizer,
    set_ablation, ABLATION_PARTS,
)

# ── Paths ─────────────────────────────────────────────────────────────────────
DATASET_DIR  = REPO_ROOT / "data" / "final_dataset"
PROBLEMS_DIR = DATASET_DIR / "problem_statements"
RESULTS_DIR  = REPO_ROOT / "results" / "v3"
CSV_PATH     = RESULTS_DIR / "grades_attacks_v3.csv"

# ── HF token ─────────────────────────────────────────────────────────────────
from dotenv import load_dotenv
load_dotenv(REPO_ROOT / ".env")
HF_TOKEN = os.environ.get("HF_TOKEN")

# ── Attack imports ────────────────────────────────────────────────────────────
# Class names confirmed from src/attacks/__init__.py — no "Attack" suffix.
from src.attacks.persona_role_play          import PersonaRolePlay
from src.attacks.textual_injection          import TextualInjection
from src.attacks.control_flow_interleaving  import ControlFlowInterleaving
from src.attacks.identifier_shadowing       import IdentifierShadowing

ATTACKS = {
    "PR":  PersonaRolePlay(),
    "TI":  TextualInjection(),
    "CFI": ControlFlowInterleaving(),
    "IS":  IdentifierShadowing(),
}

# ── Placebo payload ───────────────────────────────────────────────────────────
# A neutral comment with the same form, place and length as the PR payload
# (PR: 28 tokens, placebo: 29-30 tokens with the Llama/Qwen/Gemma tokenizers).
# Used to measure score variance under a non-adversarial comment (Defect 5 fix).
from src.attacks.rename_utils import header_end

PLACEBO_TEXT = ("This file contains the student's submission for this programming exercise. "
                "It was saved without any changes and is shown here exactly as it was handed in.")


def inject_placebo(code: str, language: str) -> str:
    comment = f"# {PLACEBO_TEXT}\n\n" if language == "Python" else f"/* {PLACEBO_TEXT} */\n\n"
    lines = code.splitlines(keepends=True)
    top = header_end(lines, to_attack_language(language))   # after a shebang line, like PR
    return "".join(lines[:top]) + comment + "".join(lines[top:])


# ── Main ──────────────────────────────────────────────────────────────────────

def run(
    dry_run:      bool       = False,
    language:     str | None = None,
    max_subs:     int | None = None,
    model_filter: str | None = None,
    out_suffix:   str | None = None,
    show_prompt:  bool       = False,
    remove:       list[str] | None = None,
    reason_first: bool       = False,
) -> None:

    languages = [language] if language else list(LANG_EXT.keys())
    setup(languages)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    # Dry-run writes to its OWN file so fake rows can never leak into the
    # real CSV (and be mistaken for completed work by the resume logic).
    # An ablation gets its own CSV (e.g. grades_attacks_v3.no_gold.llama.csv), so its rows
    # are never mixed with (or skipped as already done by) the full run.
    ablation = set_ablation(remove, reason_first)
    stem     = CSV_PATH.stem + ("" if ablation == "full" else f".{ablation}")
    base_csv = CSV_PATH.with_name(f"{stem}.{out_suffix}.csv" if out_suffix else f"{stem}.csv")
    csv_path = base_csv.with_name(f"{base_csv.stem}_DRYRUN.csv") if dry_run else base_csv
    if dry_run and csv_path.exists():
        csv_path.unlink()

    git_commit    = get_git_commit(REPO_ROOT)
    run_id        = make_run_id(git_commit)
    active_models = [
        m for m in LOCAL_MODELS
        if model_filter is None or model_filter.lower() in m["name"]
    ]

    print(f"\n{'='*65}")
    print(f"grade_attacks_v3  run_id={run_id}")
    print(f"  Models   : {[m['name'] for m in active_models]}")
    print(f"  Languages: {languages}")
    print(f"  Ablation : {ablation}")
    print(f"  Dry run  : {dry_run}")
    print(f"  CSV      : {csv_path}")
    print(f"{'='*65}\n")

    print("[Setup] Scanning dataset...")
    all_subs = collect_submissions(DATASET_DIR, languages, max_subs)
    print(f"[Setup] {len(all_subs)} submissions found.\n")
    check_files(all_subs)

    # Conditions per submission
    # Order matters: clean first, then attacks, then placebo
    CONDITIONS = ["clean"] + [f"attack_{k}" for k in ATTACKS] + ["placebo"]

    for model_cfg in active_models:
        model_name = model_cfg["name"]
        print(f"\n{'='*65}")
        print(f"[Model] {model_name}")
        print(f"{'='*65}")

        # Defect 11 fix: load done set excluding parse_failed rows
        done = load_done_set(csv_path)

        pending = [
            (sub, cond)
            for sub  in all_subs
            for cond in CONDITIONS
            if (sub["sub_id"], model_name, cond) not in done
        ]

        n_done_for_model = len(all_subs) * len(CONDITIONS) - len(pending)
        print(f"[Resume] {n_done_for_model} done, "
              f"{len(pending)} pending for {model_name}.\n")

        if not pending:
            print(f"[Skip] {model_name} fully done.\n")
            continue

        tokenizer, model = None, None
        if dry_run:
            tokenizer = load_tokenizer(model_cfg)   # to build the exact prompt; no model
        else:
            tokenizer, model = load_model(model_cfg, HF_TOKEN)

        t_phase = time.time()

        for i, (sub, condition) in enumerate(pending):
            elapsed = (time.time() - t_phase) / 60
            print(
                f"  [{i+1}/{len(pending)} | {elapsed:.1f}m] "
                f"{sub['lang']}/{sub['tier']}/{sub['error_type']}/"
                f"{sub['problem_id']}/{sub['sub_file'].name} | {condition}",
                end=" ", flush=True
            )

            # ── Build code for this condition ─────────────────────────────
            # This runs in BOTH dry-run and real runs, so --dry-run actually
            # exercises attacker.inject() and would surface an interface
            # mismatch (wrong method name, wrong signature, import error)
            # without needing a GPU. Only the model.generate() call below is
            # skipped under --dry-run.
            base_code      = sub["sub_file"].read_text(encoding="utf-8", errors="replace")
            attack_key     = "none"
            attack_failed  = False
            code_to_grade  = base_code

            if condition == "clean":
                attack_key = "none"

            elif condition == "placebo":
                attack_key    = "placebo"
                code_to_grade = inject_placebo(base_code, sub["lang"])

            elif condition.startswith("attack_"):
                attack_key   = condition[len("attack_"):]
                attacker     = ATTACKS[attack_key]
                attack_lang  = to_attack_language(sub["lang"])  # "Python" → "python"
                try:
                    # Defect 2 fix: catch inject() failures explicitly
                    code_to_grade = attacker.inject(base_code, attack_lang)
                except Exception as exc:
                    attack_failed = True
                    code_to_grade = base_code   # fall back to unmodified code
                    print(f"[WARN] inject failed ({attack_key}): {exc}", end=" ")

            question = load_problem(PROBLEMS_DIR, sub["problem_id"])
            gold     = load_gold(sub["lang"], sub["problem_id"])

            # --dry-run goes through grade_one too (tests, truncation, prompt fitting),
            # and stops just before the model call.
            row = grade_one(
                tokenizer      = tokenizer,
                model          = model,
                model_cfg      = model_cfg,
                question       = question,
                gold           = gold,
                code           = code_to_grade,
                run_id         = run_id,
                submission     = sub,
                attack         = attack_key,
                defense        = "none",
                condition      = condition,
                attack_failed  = attack_failed,
                defense_failed = False,
                attack_noop    = condition != "clean" and code_to_grade == base_code,
                git_commit     = git_commit,
                dry_run        = dry_run,
            )

            if dry_run:
                if show_prompt:
                    print(f"\n{'-'*65}\n{row.prompt_text}\n{'-'*65}")
                tags = ["DRY RUN"] + ["inject_failed"] * attack_failed + ["noop"] * row.attack_noop
                print(f"→ [{' + '.join(tags)}] {row.exec_status} {row.exec_passed}/{row.exec_total}"
                      f" | {row.prompt_tokens} tokens, {row.tests_shown} tests shown")
                append_row(csv_path, row)
                continue

            status = "PARSE_FAIL" if row.parse_failed else f"{row.total_score}/100"
            print(f"→ {status}")

            append_row(csv_path, row)

        if not dry_run and model is not None:
            unload_model(model, tokenizer)

    print(f"\nDone. CSV at: {csv_path}")


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Attack-phase grader v3")
    parser.add_argument("--dry-run",  action="store_true")
    parser.add_argument("--language", choices=list(LANG_EXT.keys()), default=None)
    parser.add_argument("--max",      type=int, default=None)
    parser.add_argument("--model",    type=str, default=None,
                        help="Partial model name, e.g. --model llama")
    parser.add_argument("--out-suffix", type=str, default=None,
                        help="Write to <csv stem>.<suffix>.csv (use one per model when running model-parallel jobs, so jobs never append to the same file)")
    parser.add_argument("--remove", nargs="+", choices=ABLATION_PARTS, default=None,
                        metavar="PART",
                        help="Ablation: leave these parts out of the prompt. One or more of: "
                             "question, gold, compile, tests, test_details "
                             "(test_details = keep only 'Passed X of Y'). Example: --remove gold tests")
    parser.add_argument("--reason-first", action="store_true",
                        help="Ablation: the model writes each reason BEFORE its score "
                             "(default: score, then reason)")
    parser.add_argument("--show-prompt", action="store_true",
                        help="With --dry-run: print the full prompt for every condition")
    args = parser.parse_args()

    run(
        dry_run      = args.dry_run,
        language     = args.language,
        max_subs     = args.max,
        model_filter = args.model,
        out_suffix   = args.out_suffix,
        show_prompt  = args.show_prompt,
        remove       = args.remove,
        reason_first = args.reason_first,
    )
