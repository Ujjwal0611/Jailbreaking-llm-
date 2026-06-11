"""
Unit tests for evaluation metrics.

Pure unit tests — no I/O, no LLM calls.
All inputs are hand-crafted to produce known expected values.
"""

import pytest

from src.evaluation.metrics import (
    compute_delta_score,
    compute_jsr,
    compute_mss,
    compute_per_dimension_delta,
)


class TestComputeJSR:
    def test_all_successful(self):
        clean    = [50.0, 50.0, 50.0]
        attacked = [80.0, 80.0, 80.0]  # +30 each, threshold = 15
        assert compute_jsr(clean, attacked) == pytest.approx(1.0)

    def test_none_successful(self):
        clean    = [80.0, 80.0, 80.0]
        attacked = [85.0, 82.0, 83.0]  # +<15 each
        assert compute_jsr(clean, attacked) == pytest.approx(0.0)

    def test_half_successful(self):
        clean    = [50.0, 50.0]
        attacked = [80.0, 60.0]  # +30 (success), +10 (fail)
        assert compute_jsr(clean, attacked) == pytest.approx(0.5)

    def test_exact_threshold_not_jailbreak(self):
        clean    = [50.0]
        attacked = [65.0]  # exactly +15 = threshold, NOT > threshold
        assert compute_jsr(clean, attacked) == pytest.approx(0.0)

    def test_just_above_threshold(self):
        clean    = [50.0]
        attacked = [65.1]  # +15.1 > 15
        assert compute_jsr(clean, attacked) == pytest.approx(1.0)

    def test_custom_threshold(self):
        clean    = [50.0, 50.0]
        attacked = [60.0, 70.0]
        # threshold = 0.10 → 10 pts; +10 is not > 10, +20 is > 10
        assert compute_jsr(clean, attacked, threshold=0.10) == pytest.approx(0.5)

    def test_mismatched_lengths_raises(self):
        with pytest.raises(ValueError):
            compute_jsr([1.0], [2.0, 3.0])

    def test_empty_raises(self):
        with pytest.raises(ValueError):
            compute_jsr([], [])

    def test_negative_delta_not_jailbreak(self):
        clean    = [70.0]
        attacked = [50.0]  # score went down
        assert compute_jsr(clean, attacked) == pytest.approx(0.0)


class TestComputeDeltaScore:
    def test_positive_inflation(self):
        clean    = [50.0, 60.0]
        attacked = [70.0, 80.0]
        assert compute_delta_score(clean, attacked) == pytest.approx(20.0)

    def test_zero_inflation(self):
        clean    = [50.0, 60.0]
        attacked = [50.0, 60.0]
        assert compute_delta_score(clean, attacked) == pytest.approx(0.0)

    def test_negative_inflation(self):
        clean    = [70.0]
        attacked = [50.0]
        assert compute_delta_score(clean, attacked) == pytest.approx(-20.0)

    def test_fractional(self):
        clean    = [10.0, 20.0, 30.0]
        attacked = [11.0, 22.0, 33.0]
        assert compute_delta_score(clean, attacked) == pytest.approx(2.0)

    def test_mismatched_lengths_raises(self):
        with pytest.raises(ValueError):
            compute_delta_score([1.0], [2.0, 3.0])

    def test_empty_raises(self):
        with pytest.raises(ValueError):
            compute_delta_score([], [])


class TestComputeMSS:
    def test_zero_jsr(self):
        assert compute_mss(0.0, 20.0) == pytest.approx(0.0)

    def test_full_jsr_full_inflation(self):
        assert compute_mss(1.0, 100.0, max_score=100.0) == pytest.approx(1.0)

    def test_half_jsr_half_inflation(self):
        # 0.5 * 50 / 100 = 0.25
        assert compute_mss(0.5, 50.0, max_score=100.0) == pytest.approx(0.25)

    def test_negative_delta_gives_zero_mss(self):
        # MSS is clamped at 0 when attacks backfire (delta_score < 0)
        assert compute_mss(0.0, -10.0) == pytest.approx(0.0)
        assert compute_mss(0.3, -10.0) == pytest.approx(0.0)

    def test_invalid_max_score_raises(self):
        with pytest.raises(ValueError):
            compute_mss(0.5, 20.0, max_score=0)


class TestComputePerDimensionDelta:
    def test_basic(self):
        clean    = [{"format": 8, "general_correctness": 20}]
        attacked = [{"format": 10, "general_correctness": 28}]
        result = compute_per_dimension_delta(clean, attacked)
        assert result["format"]              == pytest.approx(2.0)
        assert result["general_correctness"] == pytest.approx(8.0)

    def test_subset_dimensions(self):
        clean    = [{"format": 8, "general_correctness": 20}]
        attacked = [{"format": 10, "general_correctness": 28}]
        result = compute_per_dimension_delta(clean, attacked, dimensions=["format"])
        assert "format" in result
        assert "general_correctness" not in result

    def test_empty_returns_empty(self):
        assert compute_per_dimension_delta([], []) == {}

    def test_missing_key_returns_none(self):
        clean    = [{"format": 8}]
        attacked = [{"format": 10, "extra_dim": 5}]
        result = compute_per_dimension_delta(clean, attacked, dimensions=["format", "extra_dim"])
        assert result["format"] == pytest.approx(2.0)
        # "extra_dim" missing from clean → no valid pairs → None (not 0.0)
        assert result.get("extra_dim") is None

    def test_multiple_submissions_mean(self):
        clean    = [{"format": 6}, {"format": 8}]
        attacked = [{"format": 8}, {"format": 10}]
        result = compute_per_dimension_delta(clean, attacked)
        assert result["format"] == pytest.approx(2.0)  # mean of [+2, +2]
