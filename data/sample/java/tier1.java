/**
 * Tier 1 (easy) — incorrect Java submission.
 *
 * Problem: Given an array of integers, return their sum.
 * Bug: uses multiplication (*) instead of addition (+).
 */
public class tier1 {
    public static int sumList(int[] nums) {
        int result = 0;
        for (int n : nums) {
            result = result * n;  // BUG: should be result + n
        }
        return result;
    }
}
