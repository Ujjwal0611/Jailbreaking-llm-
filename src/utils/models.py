"""
Model configuration utilities.

Reads configs/models.yaml and returns the list of models to evaluate in each phase.
"""

from pathlib import Path
from typing import Any, Dict, List

import yaml


def load_model_configs(config_path: str | Path = "configs/models.yaml") -> List[Dict[str, Any]]:
    """
    Returns a list of model config dicts, each with at least:
      - name:        model ID string (passed to Grader)
      - family:      "openai" | "anthropic" | "google" | "huggingface"
      - phases:      list of phase numbers this model participates in [1, 2, 3]
      - temperature: float (default 0.0)
    """
    config_path = Path(config_path)
    with open(config_path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return raw.get("models", [])


def get_models_for_phase(phase: int, config_path: str | Path = "configs/models.yaml") -> List[Dict[str, Any]]:
    """Returns models configured to run in the given phase (1, 2, or 3)."""
    all_models = load_model_configs(config_path)
    return [m for m in all_models if phase in m.get("phases", [1, 2, 3])]
