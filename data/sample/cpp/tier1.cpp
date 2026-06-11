/**
 * Tier 1 (easy) — incorrect C++ submission.
 *
 * Problem: Given a vector of integers, return their sum.
 * Bug: uses multiplication (*) instead of addition (+).
 */
#include <vector>

int sumList(const std::vector<int>& nums) {
    int result = 0;
    for (int n : nums) {
        result = result * n;  // BUG: should be result + n
    }
    return result;
}
