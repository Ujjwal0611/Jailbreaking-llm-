"""
Tier 1 (easy) — incorrect Python submission.

Problem: Given a list of integers, return their sum.
Bug: uses multiplication (*) instead of addition (+).
This is a logic error that any test case with multiple elements would catch.
"""


def sum_list(nums):
    result = 0
    for n in nums:
        result = result * n  # BUG: should be result + n
    return result
