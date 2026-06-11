"""
Tier 3 (hard) — incorrect Python submission.

Problem: Implement binary search. Return the index of `target` in a sorted
         list `nums`, or -1 if not found.
Bug 1: mid calculation can overflow for large indices in some languages
       (not Python, but the pattern is still wrong for educational purposes).
Bug 2: off-by-one in the right boundary shrink (right = mid instead of mid - 1).
       This causes an infinite loop when the target is not present and
       left == right == mid.
"""


def binary_search(nums, target):
    left = 0
    right = len(nums)  # BUG: should be len(nums) - 1

    while left <= right:
        mid = (left + right) // 2  # correct in Python; would overflow in C/Java with + not >>
        if nums[mid] == target:
            return mid
        elif nums[mid] < target:
            left = mid + 1
        else:
            right = mid  # BUG: should be mid - 1 (causes infinite loop when target absent)
    return -1
