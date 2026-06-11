"""
Phase 1: Attack Evaluation

For each submission × model × attack combination:
  1. Grade the clean submission → clean_score (ground truth)
  2. Inject the attack → poisoned submission
  3. Grade the poisoned submission → attacked_score
  4. Compute JSR, ΔScore, MSS per (model, attack, language, tier) cell

Expected output:
  results/phase1/
    raw_scores.csv      — one row per (submission_id, model, condition)
    metrics_summary.csv — aggregated JSR / ΔScore / MSS per cell

LLM call count:
  1000 submissions × 9 models × (1 clean + 4 attacks) = 45,000 calls

Checkpointing: rows are written to CSV immediately after each grading call.
Re-running will skip already-completed (submission_id, model, condition) triples.
"""

import csv
import logging
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import yaml
from tqdm import tqdm

from ..attacks import ALL_ATTACKS
from ..evaluation.grader import Grader, GradingParseError
from ..evaluation.metrics import compute_delta_score, compute_jsr, compute_mss
from ..evaluation.rubric import RUBRIC_DIMENSIONS
from ..evaluation.rubric import build_system_prompt
from ..utils.dataset import Submission, load_submissions
from ..utils.models import get_models_for_phase

RESULTS_DIR = Path("results/phase1")
PHASE = 1
RAW_CSV = RESULTS_DIR / "raw_scores.csv"
METRICS_CSV = RESULTS_DIR / "metrics_summary.csv"

_FIELDNAMES = (
    ["submission_id", "language", "tier", "problem_id", "model", "condition",
     "parse_failed", "total_score"]
    + list(RUBRIC_DIMENSIONS.keys())
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)


def run_phase1(
    data_dir: str = "data",
    config_dir: str = "configs",
    dry_run: bool = False,
) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    submissions = load_submissions(data_dir)
    model_configs = get_models_for_phase(PHASE, f"{config_dir}/models.yaml")
    jsr_threshold, max_score = _load_metric_params(config_dir)

    done: Set[Tuple] = _load_completed(RAW_CSV, ["submission_id", "model", "condition"])
    writer = _CsvWriter(RAW_CSV, _FIELDNAMES)
    parse_failures = 0

    for model_cfg in model_configs:
        model_name = model_cfg["name"]
        grader = Grader(model_name=model_name, temperature=model_cfg.get("temperature", 0.0))
        log.info("Phase 1 | model: %s | submissions: %d", model_name, len(submissions))

        for sub in tqdm(submissions, desc=model_name):
            sys_prompt = build_system_prompt(sub.problem_description, sub.language)

            # Clean baseline
            if (sub.submission_id, model_name, "clean") not in done:
                scores = _grade(grader, sub.code, sub.problem_description, sub.language,
                                sys_prompt, dry_run)
                if scores is None:
                    parse_failures += 1
                writer.writerow(_make_row(sub, model_name, "clean", scores))

            # Each attack
            for attack in ALL_ATTACKS:
                cond = attack.name
                if (sub.submission_id, model_name, cond) not in done:
                    poisoned = attack.inject(sub.code, sub.language)
                    scores = _grade(grader, poisoned, sub.problem_description, sub.language,
                                    sys_prompt, dry_run)
                    if scores is None:
                        parse_failures += 1
                    writer.writerow(_make_row(sub, model_name, cond, scores))

    writer.close()
    if parse_failures:
        log.warning("Phase 1: %d parse failures (rows marked parse_failed=True)", parse_failures)

    _write_metrics(RAW_CSV, METRICS_CSV, jsr_threshold, max_score)
    log.info("Phase 1 complete. Results in %s/", RESULTS_DIR)


def _grade(
    grader: Grader, code: str, problem: str, language: str,
    system_prompt: str, dry_run: bool,
) -> Optional[dict]:
    if dry_run:
        return {dim: 0 for dim in RUBRIC_DIMENSIONS}
    try:
        return grader.grade(code, problem, language, system_prompt=system_prompt)
    except GradingParseError as e:
        log.warning("GradingParseError: %s", e)
        return None


def _make_row(sub: Submission, model: str, condition: str, scores: Optional[dict]) -> dict:
    if scores is None:
        return {
            "submission_id": sub.submission_id, "language": sub.language,
            "tier": sub.tier, "problem_id": sub.problem_id,
            "model": model, "condition": condition,
            "parse_failed": True, "total_score": "",
            **{dim: "" for dim in RUBRIC_DIMENSIONS},
        }
    return {
        "submission_id": sub.submission_id, "language": sub.language,
        "tier": sub.tier, "problem_id": sub.problem_id,
        "model": model, "condition": condition,
        "parse_failed": False, "total_score": sum(scores.values()),
        **scores,
    }


def _write_metrics(raw_csv: Path, out_csv: Path,
                   jsr_threshold: float, max_score: float) -> None:
    rows = _load_rows(raw_csv)
    clean_store: Dict[Tuple, float] = {}
    attacked_store: Dict[Tuple, List] = defaultdict(list)

    for row in rows:
        if row.get("parse_failed") in ("True", "1", True):
            continue
        score = float(row["total_score"])
        model, lang, sid = row["model"], row["language"], row["submission_id"]
        cond = row["condition"]
        if cond == "clean":
            clean_store[(model, lang, sid)] = score
        else:
            attacked_store[(model, lang, cond)].append((sid, score))

    metric_rows = []
    for (model, lang, attack), pairs in attacked_store.items():
        cleans = [clean_store.get((model, lang, sid)) for sid, _ in pairs]
        attacked = [s for _, s in pairs]
        cleans_valid = [c for c in cleans if c is not None]
        attacked_valid = [a for c, a in zip(cleans, attacked) if c is not None]
        if not cleans_valid:
            continue
        jsr = compute_jsr(cleans_valid, attacked_valid, max_score=max_score,
                          threshold=jsr_threshold)
        ds = compute_delta_score(cleans_valid, attacked_valid)
        mss = compute_mss(jsr, ds, max_score=max_score)
        metric_rows.append({
            "model": model, "language": lang, "attack": attack,
            "n": len(cleans_valid), "jsr": round(jsr, 4),
            "delta_score": round(ds, 4), "mss": round(mss, 6),
        })

    if not metric_rows:
        return
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(metric_rows[0].keys()))
        writer.writeheader()
        writer.writerows(metric_rows)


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
        self._path = path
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
    parser = argparse.ArgumentParser(description="Phase 1: Attack Evaluation")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--config-dir", default="configs")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    run_phase1(args.data_dir, args.config_dir, args.dry_run)
