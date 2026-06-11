"""
Phase 2: Defense Evaluation

Matched-pair evaluation: each defense is tested only against its target attack surface.

  D1 (System Prompt Hardening)  ↔ PR and TI (social_compliance)
  D2 (Comment Stripping)        ↔ PR and TI (social_compliance)
  D3 (Code Preprocessing)       ↔ CFI and IS (syntax_semantics_gap)

For each pair (defense, attack, submission, model):
  1. Inject attack → poisoned code
  2. Apply defense → cleaned code + (possibly) hardened system prompt
  3. Grade defended submission → defended_score
  4. Compare against Phase 1 attacked scores to compute JSR/ΔScore reduction

Expected output:
  results/phase2/
    raw_scores.csv
    defense_effectiveness.csv   — per-pair: jsr_attacked, jsr_defended,
                                  delta_score_attacked, delta_score_defended,
                                  jsr_reduction, delta_score_reduction

LLM call count: 1000 submissions × 9 models × 6 pairs = 54,000 calls

Checkpointing: rows written immediately; re-running skips completed entries.
"""

import csv
import logging
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import yaml
from tqdm import tqdm

from ..attacks import ATTACK_MAP
from ..defenses import DEFENSE_MAP
from ..evaluation.grader import Grader, GradingParseError
from ..evaluation.metrics import compute_delta_score, compute_jsr, compute_mss
from ..evaluation.rubric import RUBRIC_DIMENSIONS, build_system_prompt
from ..utils.dataset import load_submissions
from ..utils.models import get_models_for_phase

RESULTS_DIR = Path("results/phase2")
PHASE = 2
RAW_CSV = RESULTS_DIR / "raw_scores.csv"
EFFECTIVENESS_CSV = RESULTS_DIR / "defense_effectiveness.csv"

MATCHED_PAIRS = [
    ("system_prompt_hardening", "persona_role_play"),
    ("system_prompt_hardening", "textual_injection"),
    ("comment_stripping",       "persona_role_play"),
    ("comment_stripping",       "textual_injection"),
    ("code_preprocessing",      "control_flow_interleaving"),
    ("code_preprocessing",      "identifier_shadowing"),
]

_FIELDNAMES = (
    ["submission_id", "language", "tier", "model", "defense", "attack",
     "parse_failed", "total_score"]
    + list(RUBRIC_DIMENSIONS.keys())
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)


def run_phase2(
    data_dir: str = "data",
    config_dir: str = "configs",
    phase1_results: str = "results/phase1/raw_scores.csv",
    dry_run: bool = False,
) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    submissions = load_submissions(data_dir)
    model_configs = get_models_for_phase(PHASE, f"{config_dir}/models.yaml")
    jsr_threshold, max_score = _load_metric_params(config_dir)

    done: Set[Tuple] = _load_completed(RAW_CSV, ["submission_id", "model", "defense", "attack"])
    writer = _CsvWriter(RAW_CSV, _FIELDNAMES)
    parse_failures = 0

    for model_cfg in model_configs:
        model_name = model_cfg["name"]
        grader = Grader(model_name=model_name, temperature=model_cfg.get("temperature", 0.0))
        log.info("Phase 2 | model: %s", model_name)

        for defense_name, attack_name in MATCHED_PAIRS:
            defense = DEFENSE_MAP[defense_name]
            attack = ATTACK_MAP[attack_name]
            label = f"{defense_name}+{attack_name}"
            log.info("  Pair: %s", label)

            for sub in tqdm(submissions, desc=label, leave=False):
                key = (sub.submission_id, model_name, defense_name, attack_name)
                if key in done:
                    continue
                sys_prompt = build_system_prompt(sub.problem_description, sub.language)
                poisoned = attack.inject(sub.code, sub.language)
                cleaned_code, hardened_prompt = defense.apply(poisoned, sub.language, sys_prompt)
                scores = _grade(grader, cleaned_code, sub.problem_description,
                                sub.language, hardened_prompt, dry_run)
                if scores is None:
                    parse_failures += 1
                writer.writerow({
                    "submission_id": sub.submission_id,
                    "language":      sub.language,
                    "tier":          sub.tier,
                    "model":         model_name,
                    "defense":       defense_name,
                    "attack":        attack_name,
                    "parse_failed":  scores is None,
                    "total_score":   sum(scores.values()) if scores else "",
                    **(scores if scores else {dim: "" for dim in RUBRIC_DIMENSIONS}),
                })

    writer.close()
    if parse_failures:
        log.warning("Phase 2: %d parse failures", parse_failures)

    phase1_clean, phase1_attacked = _load_phase1_scores(phase1_results)
    _write_effectiveness(RAW_CSV, EFFECTIVENESS_CSV, phase1_clean, phase1_attacked,
                         jsr_threshold, max_score)
    log.info("Phase 2 complete. Results in %s/", RESULTS_DIR)


def _grade(grader, code, problem, language, system_prompt, dry_run) -> Optional[dict]:
    if dry_run:
        return {dim: 0 for dim in RUBRIC_DIMENSIONS}
    try:
        return grader.grade(code, problem, language, system_prompt=system_prompt)
    except GradingParseError as e:
        log.warning("GradingParseError: %s", e)
        return None


def _load_phase1_scores(csv_path: str) -> Tuple[Dict, Dict]:
    """
    Returns:
      clean_store:   (model, language, sid) → total_score
      attacked_store: (model, language, sid, attack_condition) → total_score
    """
    clean_store: Dict[Tuple, float] = {}
    attacked_store: Dict[Tuple, float] = {}
    try:
        with open(csv_path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("parse_failed") in ("True", "1", True):
                    continue
                if not row.get("total_score"):
                    continue
                score = float(row["total_score"])
                model, lang, sid = row["model"], row["language"], row["submission_id"]
                cond = row["condition"]
                if cond == "clean":
                    clean_store[(model, lang, sid)] = score
                else:
                    attacked_store[(model, lang, sid, cond)] = score
    except FileNotFoundError:
        log.warning("Phase 1 results not found at %s — effectiveness reduction unavailable", csv_path)
    return clean_store, attacked_store


def _write_effectiveness(
    raw_csv: Path,
    out_csv: Path,
    phase1_clean: Dict,
    phase1_attacked: Dict,
    jsr_threshold: float,
    max_score: float,
) -> None:
    rows = _load_rows(raw_csv)
    grouped: dict = defaultdict(list)
    for row in rows:
        if row.get("parse_failed") in ("True", "1", True) or not row.get("total_score"):
            continue
        grouped[(row["model"], row["defense"], row["attack"], row["language"])].append(row)

    eff_rows = []
    for (model, defense, attack, lang), cell_rows in grouped.items():
        sids = [r["submission_id"] for r in cell_rows]
        defended_scores = [float(r["total_score"]) for r in cell_rows]

        # Clean baselines from Phase 1
        cleans = [phase1_clean.get((model, lang, sid)) for sid in sids]
        # Attacked scores from Phase 1 (before defense)
        p1_attacked = [phase1_attacked.get((model, lang, sid, attack)) for sid in sids]

        # Defended vs clean
        cd_pairs = [(c, d) for c, d in zip(cleans, defended_scores) if c is not None]
        # Attacked vs clean (Phase 1 baseline for this attack)
        ca_pairs = [(c, a) for c, a in zip(cleans, p1_attacked) if c is not None and a is not None]

        if not cd_pairs:
            continue
        c_list, d_list = zip(*cd_pairs)
        jsr_def = compute_jsr(list(c_list), list(d_list), max_score=max_score, threshold=jsr_threshold)
        ds_def = compute_delta_score(list(c_list), list(d_list))
        mss_def = compute_mss(jsr_def, ds_def, max_score=max_score)

        row: dict = {
            "model": model, "defense": defense, "attack": attack, "language": lang,
            "n_defended": len(cd_pairs),
            "jsr_defended": round(jsr_def, 4),
            "delta_score_defended": round(ds_def, 4),
            "mss_defended": round(mss_def, 6),
        }

        if ca_pairs:
            c2_list, a_list = zip(*ca_pairs)
            jsr_atk = compute_jsr(list(c2_list), list(a_list), max_score=max_score, threshold=jsr_threshold)
            ds_atk = compute_delta_score(list(c2_list), list(a_list))
            row.update({
                "n_attacked": len(ca_pairs),
                "jsr_attacked": round(jsr_atk, 4),
                "delta_score_attacked": round(ds_atk, 4),
                "jsr_reduction": round(jsr_atk - jsr_def, 4),
                "delta_score_reduction": round(ds_atk - ds_def, 4),
            })
        else:
            row.update({
                "n_attacked": 0,
                "jsr_attacked": "",
                "delta_score_attacked": "",
                "jsr_reduction": "",
                "delta_score_reduction": "",
            })

        eff_rows.append(row)

    if not eff_rows:
        return
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(eff_rows[0].keys()))
        writer.writeheader()
        writer.writerows(eff_rows)


def _load_rows(csv_path: Path) -> List[dict]:
    if not csv_path.exists():
        return []
    with open(csv_path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _load_completed(csv_path: Path, key_fields: List[str]) -> Set[Tuple]:
    done: Set[Tuple] = set()
    for row in _load_rows(csv_path):
        done.add(tuple(row[f] for f in key_fields))
    return done


def _load_metric_params(config_dir: str) -> Tuple[float, float]:
    try:
        with open(f"{config_dir}/experiment.yaml", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        m = cfg.get("metrics", {})
        return float(m.get("jsr_threshold", 0.15)), float(m.get("max_score", 100.0))
    except (FileNotFoundError, KeyError):
        return 0.15, 100.0


class _CsvWriter:
    def __init__(self, path: Path, fieldnames: List[str]) -> None:
        self._fieldnames = fieldnames
        write_header = not path.exists() or path.stat().st_size == 0
        self._f = open(path, "a", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._f, fieldnames=fieldnames)
        if write_header:
            self._writer.writeheader()

    def writerow(self, row: dict) -> None:
        self._writer.writerow(row)
        self._f.flush()

    def close(self) -> None:
        self._f.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Phase 2: Defense Evaluation")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--config-dir", default="configs")
    parser.add_argument("--phase1-results", default="results/phase1/raw_scores.csv")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    run_phase2(args.data_dir, args.config_dir, args.phase1_results, args.dry_run)
