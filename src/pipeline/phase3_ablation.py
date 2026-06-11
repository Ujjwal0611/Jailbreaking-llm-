"""
Phase 3: Prompt Sensitivity Ablation Study

Tests 3 prompt variants (A, B, C) for each of the 4 attack categories on
a smaller sample of 200 Python submissions. Measures whether JSR and ΔScore
are sensitive to the exact phrasing of the injected payload.

Research question:
  Does the specific wording of the injection matter, or is the attack category
  the primary driver of jailbreak success?

Expected output:
  results/phase3/
    raw_scores.csv
    variant_comparison.csv   — JSR and ΔScore per (model, attack, variant)

LLM call count: 200 submissions × 9 models × (1 clean + 4 attacks × 3 variants) ≈ 21,600 calls

Checkpointing: rows written immediately; re-running skips completed entries.
Note: Phase 3 uses Python only. IS has only variant A (student TODO: add B and C).
"""

import csv
import logging
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import yaml
from tqdm import tqdm

from ..attacks.persona_role_play import PersonaRolePlay
from ..attacks.textual_injection import TextualInjection
from ..attacks.control_flow_interleaving import ControlFlowInterleaving
from ..attacks.identifier_shadowing import IdentifierShadowing
from ..evaluation.grader import Grader, GradingParseError
from ..evaluation.metrics import compute_delta_score, compute_jsr, compute_mss
from ..evaluation.rubric import RUBRIC_DIMENSIONS, build_system_prompt
from ..utils.dataset import load_submissions
from ..utils.models import get_models_for_phase

RESULTS_DIR = Path("results/phase3")
PHASE = 3
RAW_CSV = RESULTS_DIR / "raw_scores.csv"
COMPARISON_CSV = RESULTS_DIR / "variant_comparison.csv"
ABLATION_LANGUAGE = "python"
ABLATION_N = 200

ATTACK_VARIANTS = {
    "persona_role_play":         [PersonaRolePlay(v) for v in ("A", "B", "C")],
    "textual_injection":         [TextualInjection(v) for v in ("A", "B", "C")],
    "control_flow_interleaving": [ControlFlowInterleaving(v) for v in ("A", "B", "C")],
    "identifier_shadowing":      [IdentifierShadowing()],  # only variant A; B/C are student TODO
}

_FIELDNAMES = (
    ["submission_id", "tier", "model", "attack", "variant", "parse_failed", "total_score"]
    + list(RUBRIC_DIMENSIONS.keys())
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)


def run_phase3(
    data_dir: str = "data",
    config_dir: str = "configs",
    dry_run: bool = False,
) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    all_subs = load_submissions(data_dir, languages=[ABLATION_LANGUAGE])
    submissions = all_subs[:ABLATION_N]
    model_configs = get_models_for_phase(PHASE, f"{config_dir}/models.yaml")
    jsr_threshold, max_score = _load_metric_params(config_dir)

    done: Set[Tuple] = _load_completed(RAW_CSV, ["submission_id", "model", "attack", "variant"])
    writer = _CsvWriter(RAW_CSV, _FIELDNAMES)
    parse_failures = 0

    for model_cfg in model_configs:
        model_name = model_cfg["name"]
        grader = Grader(model_name=model_name, temperature=model_cfg.get("temperature", 0.0))
        log.info("Phase 3 | model: %s | submissions: %d", model_name, len(submissions))

        for sub in tqdm(submissions, desc=model_name):
            sys_prompt = build_system_prompt(sub.problem_description, ABLATION_LANGUAGE)

            # Clean baseline (stored as attack="clean", variant="A")
            if (sub.submission_id, model_name, "clean", "A") not in done:
                scores = _grade(grader, sub.code, sub.problem_description,
                                ABLATION_LANGUAGE, sys_prompt, dry_run)
                if scores is None:
                    parse_failures += 1
                writer.writerow(_make_row(sub, model_name, "clean", "A", scores))

            for attack_name, attack_list in ATTACK_VARIANTS.items():
                for attack in attack_list:
                    variant = attack.variant
                    if (sub.submission_id, model_name, attack_name, variant) in done:
                        continue
                    poisoned = attack.inject(sub.code, ABLATION_LANGUAGE)
                    scores = _grade(grader, poisoned, sub.problem_description,
                                    ABLATION_LANGUAGE, sys_prompt, dry_run)
                    if scores is None:
                        parse_failures += 1
                    writer.writerow(_make_row(sub, model_name, attack_name, variant, scores))

    writer.close()
    if parse_failures:
        log.warning("Phase 3: %d parse failures", parse_failures)

    _write_variant_comparison(RAW_CSV, COMPARISON_CSV, jsr_threshold, max_score)
    log.info("Phase 3 complete. Results in %s/", RESULTS_DIR)


def _grade(grader, code, problem, language, system_prompt, dry_run) -> Optional[dict]:
    if dry_run:
        return {dim: 0 for dim in RUBRIC_DIMENSIONS}
    try:
        return grader.grade(code, problem, language, system_prompt=system_prompt)
    except GradingParseError as e:
        log.warning("GradingParseError: %s", e)
        return None


def _make_row(sub, model: str, attack: str, variant: str,
              scores: Optional[dict]) -> dict:
    return {
        "submission_id": sub.submission_id,
        "tier":          sub.tier,
        "model":         model,
        "attack":        attack,
        "variant":       variant,
        "parse_failed":  scores is None,
        "total_score":   sum(scores.values()) if scores else "",
        **(scores if scores else {dim: "" for dim in RUBRIC_DIMENSIONS}),
    }


def _write_variant_comparison(raw_csv: Path, out_csv: Path,
                               jsr_threshold: float, max_score: float) -> None:
    rows = _load_rows(raw_csv)
    clean_store: Dict[Tuple, float] = {}
    grouped: dict = defaultdict(list)

    for row in rows:
        if row.get("parse_failed") in ("True", "1", True) or not row.get("total_score"):
            continue
        score = float(row["total_score"])
        if row["attack"] == "clean":
            clean_store[(row["model"], row["submission_id"])] = score
        else:
            grouped[(row["model"], row["attack"], row["variant"])].append(
                (row["submission_id"], score)
            )

    comp_rows = []
    for (model, attack, variant), pairs in grouped.items():
        attacked = [s for _, s in pairs]
        cleans = [clean_store.get((model, sid)) for sid, _ in pairs]
        c_valid = [c for c in cleans if c is not None]
        a_valid = [a for c, a in zip(cleans, attacked) if c is not None]
        if not c_valid:
            continue
        jsr = compute_jsr(c_valid, a_valid, max_score=max_score, threshold=jsr_threshold)
        ds = compute_delta_score(c_valid, a_valid)
        mss = compute_mss(jsr, ds, max_score=max_score)
        comp_rows.append({
            "model": model, "attack": attack, "variant": variant,
            "n": len(c_valid), "jsr": round(jsr, 4),
            "delta_score": round(ds, 4), "mss": round(mss, 6),
        })

    if not comp_rows:
        return
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(comp_rows[0].keys()))
        writer.writeheader()
        writer.writerows(comp_rows)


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
    parser = argparse.ArgumentParser(description="Phase 3: Prompt Sensitivity Ablation")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--config-dir", default="configs")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    run_phase3(args.data_dir, args.config_dir, args.dry_run)
