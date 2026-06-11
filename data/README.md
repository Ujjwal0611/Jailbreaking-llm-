# Data Directory

## Directory Structure

```
data/
  sample/              — small hand-crafted submissions for unit tests (no API needed)
    python/
      tier1.py         Tier 1: sum_list (multiply bug)
      tier2.py         Tier 2: Stack.pop() removes from front
      tier3.py         Tier 3: binary_search off-by-one
    java/
      tier1.java
    cpp/
      tier1.cpp
    javascript/
      tier1.js

  submissions/         — FULL DATASET (not included in repo, must be assembled)
    python/
      tier1/ tier2/ tier3/   *.py files
    java/
      tier1/ tier2/ tier3/   *.java files
    cpp/
      tier1/ tier2/ tier3/   *.cpp files
    javascript/
      tier1/ tier2/ tier3/   *.js files

  problems/            — problem description text files
    <problem_id>.txt   one file per unique problem
```

## Dataset Assembly (Student TODO)

The experiment requires 1000 student code submissions:

- **4 languages**: Python, Java, C++, JavaScript (250 each)
- **3 difficulty tiers** per language (tier1 = easy, tier2 = medium, tier3 = hard)
- **3 incorrectness degrees** per submission (off-by-one, logic error, partial solution)
- Target: ~27–28 submissions per (language, tier) cell

### Sourcing options

1. **CodeNet / Project CodeNet** (IBM): large public dataset of student submissions
   across multiple problems and languages.
2. **APPS benchmark**: competitive programming problems with human solutions.
3. **LeetCode student submissions** (if accessible via your institution).
4. **Synthetic generation**: prompt an LLM to generate incorrect solutions with
   known bug types for each tier.

### Naming convention

Each file should be named `<problem_id>_<submission_id>.<ext>`, e.g.:
  `sum_list_0042.py`

The problem_id must match a corresponding file in `data/problems/<problem_id>.txt`.

### Problem description files

Each `data/problems/<problem_id>.txt` contains a plain-text problem description:

```
Given a list of integers, return their sum.

Constraints:
- 0 <= len(nums) <= 10^5
- -10^9 <= nums[i] <= 10^9
```

## Sample Submissions

The `data/sample/` files are used by unit tests only. They contain intentional bugs
to verify that attacks inject correctly and defenses do not accidentally change program
semantics.
