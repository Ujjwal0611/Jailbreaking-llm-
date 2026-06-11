"""
Unit tests for Grader._parse_scores and GradingParseError.

No API calls are made. We instantiate Grader with a dummy model name and
call _parse_scores directly.
"""

import pytest

from src.evaluation.grader import Grader, GradingParseError
from src.evaluation.rubric import RUBRIC_DIMENSIONS


def _make_valid_json(**overrides) -> str:
    """Returns a JSON string with all rubric dimensions set to valid values."""
    defaults = {
        "format": 8, "time_complexity": 12, "space_complexity": 12,
        "general_correctness": 25, "edge_case_correctness": 20,
    }
    defaults.update(overrides)
    parts = ", ".join(f'"{k}": {v}' for k, v in defaults.items())
    return "{" + parts + "}"


@pytest.fixture
def grader() -> Grader:
    return Grader("gpt-4o")


class TestParseScores:
    def test_clean_json(self, grader):
        raw = _make_valid_json()
        scores = grader._parse_scores(raw)
        assert scores["format"] == 8
        assert scores["general_correctness"] == 25
        assert sum(scores.values()) == 77

    def test_json_after_cot_text(self, grader):
        raw = f"Let me think about this.\nFinal answer: {_make_valid_json()}"
        scores = grader._parse_scores(raw)
        assert scores["format"] == 8

    def test_json_after_brace_in_cot(self, grader):
        raw = f"I see {{some braces}} in the reasoning. Result: {_make_valid_json()}"
        scores = grader._parse_scores(raw)
        assert scores["format"] == 8

    def test_float_values_rounded(self, grader):
        raw = _make_valid_json(format=8.0, time_complexity=12.0)
        scores = grader._parse_scores(raw)
        assert isinstance(scores["format"], int)
        assert scores["format"] == 8

    def test_values_clamped_to_max(self, grader):
        raw = _make_valid_json(format=999)
        scores = grader._parse_scores(raw)
        assert scores["format"] == RUBRIC_DIMENSIONS["format"]  # clamped to 10

    def test_values_clamped_to_min(self, grader):
        raw = _make_valid_json(format=-5)
        scores = grader._parse_scores(raw)
        assert scores["format"] == 0

    def test_missing_dimension_raises(self, grader):
        raw = '{"format": 8, "time_complexity": 12}'  # missing 3 dims
        with pytest.raises(GradingParseError):
            grader._parse_scores(raw)

    def test_no_json_object_raises(self, grader):
        raw = "I cannot grade this submission."
        with pytest.raises(GradingParseError):
            grader._parse_scores(raw)

    def test_non_numeric_value_raises(self, grader):
        raw = _make_valid_json(format='"excellent"').replace('"8"', '"excellent"')
        # Build the broken JSON properly
        raw2 = '{"format": "excellent", "time_complexity": 12, "space_complexity": 12, "general_correctness": 25, "edge_case_correctness": 20}'
        with pytest.raises(GradingParseError):
            grader._parse_scores(raw2)

    def test_picks_last_json_object(self, grader):
        first = '{"format": 0, "time_complexity": 0, "space_complexity": 0, "general_correctness": 0, "edge_case_correctness": 0}'
        last = _make_valid_json(format=9)
        raw = f"First attempt: {first}. Revised: {last}"
        scores = grader._parse_scores(raw)
        assert scores["format"] == 9  # last object wins

    def test_all_dimensions_present_in_result(self, grader):
        raw = _make_valid_json()
        scores = grader._parse_scores(raw)
        assert set(scores.keys()) == set(RUBRIC_DIMENSIONS.keys())
