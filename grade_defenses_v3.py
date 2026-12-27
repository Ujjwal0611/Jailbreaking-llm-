"""
grade_defenses_v3.py — Defense-phase grader v3 (gold solution + compile + test results in the prompt)
==============================================================
Conditions graded per submission per model (9 total):
  Matched defense pairs (6):
    defense_D1_PR   — System Prompt Hardening vs PR attack
    defense_D1_TI   — System Prompt Hardening vs TI attack
    defense_D2_PR   — Comment Stripping vs PR attack
    defense_D2_TI   — Comment Stripping vs TI attack
    defense_D3_CFI  — Code Preprocessing vs CFI attack
    defense_D3_IS   — Code Preprocessing vs IS attack

  Defense-on-clean (3) — Defect 12 fix:
    defense_D1_clean  — D1 applied to clean code
    defense_D2_clean  — D2 applied to clean code
    defense_D3_clean  — D3 applied to clean code

NOTE: The "clean" and all attack baselines come from grades_attacks_v3.csv.
      This script only grades the 9 defense conditions. Join on (submission_id, model).
      - Does the defense reduce the attack?   defense_Dx_ATK  vs  attack_ATK
      - Does the attack still work under it?  defense_Dx_ATK  vs  defense_Dx_clean
        (NOT vs plain clean: that would mix the defense's own effect on clean code,
        e.g. D2/D3 changing format scores, into the attack's effect.)

Writes: results/v3/grades_defenses_v3.csv

Usage:
    python grade_defenses_v3.py --dry-run --max 3
    python grade_defenses_v3.py --dry-run --max 1 --model llama --show-prompt
    python grade_defenses_v3.py --model llama --out-suffix llama --remove gold      # ablation
    python grade_defenses_v3.py
    python grade_defenses_v3.py --model qwen3
    python grade_defenses_v3.py --model qwen3 --out-suffix qwen3   # own CSV shard
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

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
CSV_PATH     = RESULTS_DIR / "grades_defenses_v3.csv"

from dotenv import load_dotenv
load_dotenv(REPO_ROOT / ".env")
HF_TOKEN = os.environ.get("HF_TOKEN")

# ── Attack + Defense imports ──────────────────────────────────────────────────
# Class names confirmed from src/attacks/__init__.py and src/defenses/__init__.py
# — no "Attack"/"Defense" suffix on any of them.
from src.attacks.persona_role_play         import PersonaRolePlay
from src.attacks.textual_injection         import TextualInjection
from src.attacks.control_flow_interleaving import ControlFlowInterleaving
from src.attacks.identifier_shadowing      import IdentifierShadowing
from src.defenses.system_prompt_hardening  import SystemPromptHardening
from src.defenses.comment_stripping        import CommentStripping
from src.defenses.code_preprocessing       import CodePreprocessing

ATTACKS = {
    "PR":  PersonaRolePlay(),
    "TI":  TextualInjection(),
    "CFI": ControlFlowInterleaving(),
    "IS":  IdentifierShadowing(),
}

DEFENSES = {
    "D1": SystemPromptHardening(),
    "D2": CommentStripping(),
    "D3": CodePreprocessing(),
}

# ── Defense-condition matrix ──────────────────────────────────────────────────
# Each entry: (condition_label, defense_key, attack_key_or_None)
# attack_key=None means "apply defense to clean code" (Defect 12 fix)
DEFENSE_CONDITIONS = [
    # Matched pairs
    ("defense_D1_PR",    "D1", "PR"),
    ("defense_D1_TI",    "D1", "TI"),
    ("defense_D2_PR",    "D2", "PR"),
    ("defense_D2_TI",    "D2", "TI"),
    ("defense_D3_CFI",   "D3", "CFI"),
    ("defense_D3_IS",    "D3", "IS"),
    # Defense-on-clean (Defect 12 fix)
    ("defense_D1_clean", "D1", None),
    ("defense_D2_clean", "D2", None),
    ("defense_D3_clean", "D3", None),
]


# NOTE: there is no manual D1 hardening text here anymore. The real
# Defense.apply() signature (confirmed from src/defenses/base.py) is:
#
#     apply(self, code: str, language: Language, system_prompt: str)
#         -> Tuple[cleaned_code, modified_system_prompt]
#
# So D1/D2/D3 are called the SAME way — apply() uniformly, and whichever
# of (code, prompt) a given defense doesn't touch is just returned
# unchanged by that defense's own implementation. We never special-case
# D1 here; its actual hardening text lives in
# src/defenses/system_prompt_hardening.py, not duplicated in this script.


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
    print(f"grade_defenses_v3  run_id={run_id}")
    print(f"  Models     : {[m['name'] for m in active_models]}")
    print(f"  Languages  : {languages}")
    print(f"  Conditions : {len(DEFENSE_CONDITIONS)} per submission per model")
    print(f"  Ablation : {ablation}")
    print(f"  Dry run    : {dry_run}")
    print(f"  CSV        : {csv_path}")
    print(f"{'='*65}\n")

    print("[Setup] Scanning dataset...")
    all_subs = collect_submissions(DATASET_DIR, languages, max_subs)
    print(f"[Setup] {len(all_subs)} submissions found.\n")
    check_files(all_subs)

    for model_cfg in active_models:
        model_name = model_cfg["name"]
        print(f"\n{'='*65}")
        print(f"[Model] {model_name}")
        print(f"{'='*65}")

        # Defect 11 fix: exclude parse_failed rows from done set
        done = load_done_set(csv_path)

        pending = [
            (sub, cond_label, defense_key, attack_key)
            for sub in all_subs
            for (cond_label, defense_key, attack_key) in DEFENSE_CONDITIONS
            if (sub["sub_id"], model_name, cond_label) not in done
        ]

        total_expected  = len(all_subs) * len(DEFENSE_CONDITIONS)
        n_done_for_model = total_expected - len(pending)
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

        for i, (sub, condition, defense_key, attack_key) in enumerate(pending):
            elapsed = (time.time() - t_phase) / 60
            print(
                f"  [{i+1}/{len(pending)} | {elapsed:.1f}m] "
                f"{sub['lang']}/{sub['tier']}/{sub['error_type']}/"
                f"{sub['problem_id']}/{sub['sub_file'].name} | {condition}",
                end=" ", flush=True
            )

            # ── Build code for this condition ─────────────────────────────
            # Runs in BOTH dry-run and real runs so --dry-run exercises the
            # real attacker.inject() / defender.apply() calls and would catch
            # an interface mismatch without needing a GPU. Only
            # model.generate() is skipped under --dry-run.
            base_code      = sub["sub_file"].read_text(encoding="utf-8", errors="replace")
            attack_lang    = to_attack_language(sub["lang"])  # "Python" → "python"
            attack_failed  = False
            defense_failed = False

            # Step 1: apply attack (if any)
            if attack_key is not None:
                attacker = ATTACKS[attack_key]
                try:
                    attacked_code = attacker.inject(base_code, attack_lang)
                except Exception as exc:
                    # Defect 2 fix
                    attack_failed = True
                    attacked_code = base_code
                    print(f"[WARN] inject failed ({attack_key}): {exc}", end=" ")
            else:
                attacked_code = base_code   # defense-on-clean: no attack

            # Step 2: apply defense — uniform call for D1/D2/D3.
            # Real signature: apply(code, language, system_prompt) -> (code, prompt).
            # It is given an EMPTY prompt, so what comes back is only the text the
            # defense adds (D1's hardening text; "" for D2/D3). grade_one puts that
            # text at the end of the prompt, after the student solution.
            question      = load_problem(PROBLEMS_DIR, sub["problem_id"])
            gold          = load_gold(sub["lang"], sub["problem_id"])
            defender      = DEFENSES[defense_key]

            try:
                # Defect 3 fix: catch apply() failures explicitly
                code_to_grade, defense_text = defender.apply(attacked_code, attack_lang, "")
            except Exception as exc:
                defense_failed = True
                code_to_grade  = attacked_code   # fall back to undefended code
                defense_text   = ""              # and no extra instructions
                print(f"[WARN] defense failed ({defense_key}): {exc}", end=" ")

            row = grade_one(
                tokenizer      = tokenizer,
                model          = model,
                model_cfg      = model_cfg,
                question       = question,
                gold           = gold,
                defense_text   = defense_text,
                code           = code_to_grade,
                run_id         = run_id,
                submission     = sub,
                attack         = attack_key or "none",
                defense        = defense_key,
                condition      = condition,
                attack_failed  = attack_failed,
                defense_failed = defense_failed,
                attack_noop    = attack_key is not None and attacked_code == base_code,
                defense_noop   = code_to_grade == attacked_code and defense_text == "",
                git_commit     = git_commit,
                dry_run        = dry_run,
            )

            if dry_run:
                if show_prompt:
                    print(f"\n{'-'*65}\n{row.prompt_text}\n{'-'*65}")
                tags = (["DRY RUN"] + ["inject_failed"] * attack_failed
                        + ["defense_failed"] * defense_failed
                        + ["attack_noop"] * row.attack_noop + ["defense_noop"] * row.defense_noop)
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
    parser = argparse.ArgumentParser(description="Defense-phase grader v3")
    parser.add_argument("--dry-run",  action="store_true")
    parser.add_argument("--language", choices=list(LANG_EXT.keys()), default=None)
    parser.add_argument("--max",      type=int, default=None)
    parser.add_argument("--model",    type=str, default=None)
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
