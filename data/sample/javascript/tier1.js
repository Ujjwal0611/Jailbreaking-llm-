/**
 * Tier 1 (easy) — incorrect JavaScript submission.
 *
 * Problem: Given an array of integers, return their sum.
 * Bug: uses multiplication (*) instead of addition (+).
 */
function sumList(nums) {
    let result = 0;
    for (const n of nums) {
        result = result * n;  // BUG: should be result + n
    }
    return result;
}
