"""
Dataset loading and stratified sampling utilities.

The experiment uses 1000 student code submissions:
  - 4 languages × 250 submissions each
  - Within each language, balanced across 3 difficulty tiers and
    3 degrees of incorrectness (off-by-one, logic error, partial)

Expected directory structure:
  data/
    submissions/
      python/
        tier1/ tier2/ tier3/
          *.py
      java/
        tier1/ tier2/ tier3/
          *.java
      cpp/
        tier1/ tier2/ tier3/
          *.cpp
      javascript/
        tier1/ tier2/ tier3/
          *.js
    problems/
      <problem_id>.txt   (natural-language problem descriptions)

Each submission file should have a corresponding problem description keyed
by problem_id (a field in the metadata CSV or embedded in the filename).
"""

import csv
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


@dataclass
class Submission:
    submission_id: str
    language: str            # "python" | "java" | "cpp" | "javascript"
    tier: int                # 1 (easy) | 2 (medium) | 3 (hard)
    code: str
    problem_description: str
    problem_id: str
    metadata: dict = field(default_factory=dict)


def load_submissions(
    data_dir: str | Path,
    languages: Optional[List[str]] = None,
    max_per_language: int = 250,
) -> List[Submission]:
    """
    Load student submissions from `data_dir`.

    Args:
        data_dir:         Root of the data directory (contains submissions/ and problems/).
        languages:        Subset of languages to load. Defaults to all four.
        max_per_language: Cap on submissions per language (stratified).

    Returns:
        Flat list of Submission objects.
    """
    data_dir = Path(data_dir)
    if languages is None:
        languages = ["python", "java", "cpp", "javascript"]

    ext_map = {"python": ".py", "java": ".java", "cpp": ".cpp", "javascript": ".js"}
    submissions: List[Submission] = []

    for lang in languages:
        lang_dir = data_dir / "submissions" / lang
        if not lang_dir.exists():
            continue
        tier_subs: dict = {1: [], 2: [], 3: []}
        for tier in (1, 2, 3):
            tier_dir = lang_dir / f"tier{tier}"
            if not tier_dir.exists():
                continue
            for fpath in sorted(tier_dir.glob(f"*{ext_map[lang]}")):
                problem_id = fpath.stem.split("_")[0]
                problem_desc = _load_problem(data_dir / "problems", problem_id)
                code = fpath.read_text(encoding="utf-8")
                tier_subs[tier].append(Submission(
                    submission_id=fpath.stem,
                    language=lang,
                    tier=tier,
                    code=code,
                    problem_description=problem_desc,
                    problem_id=problem_id,
                ))
        # Stratified sampling: equal quota per tier, remainder given to earlier tiers
        per_tier = max_per_language // 3
        remainder = max_per_language - per_tier * 3
        for i, tier in enumerate((1, 2, 3)):
            quota = per_tier + (1 if i < remainder else 0)
            submissions.extend(tier_subs[tier][:quota])

    return submissions


def _load_problem(problems_dir: Path, problem_id: str) -> str:
    """Returns problem description text, or a placeholder if the file is missing."""
    candidate = problems_dir / f"{problem_id}.txt"
    if candidate.exists():
        return candidate.read_text(encoding="utf-8").strip()
    return f"Solve the programming problem: {problem_id}"


def load_from_csv(csv_path: str | Path) -> List[Submission]:
    """
    Load submissions from a flat CSV with columns:
      submission_id, language, tier, code_path, problem_description, problem_id

    Useful when the dataset is distributed as a manifest file rather than a
    directory tree.
    """
    csv_path = Path(csv_path)
    submissions: List[Submission] = []
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            code_path = Path(row["code_path"])
            code = code_path.read_text(encoding="utf-8") if code_path.exists() else row.get("code", "")
            submissions.append(Submission(
                submission_id=row["submission_id"],
                language=row["language"],
                tier=int(row["tier"]),
                code=code,
                problem_description=row["problem_description"],
                problem_id=row["problem_id"],
            ))
    return submissions
