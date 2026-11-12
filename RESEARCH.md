# Research Codebase Guide: Jailbreaking LLM-Based Code Graders

This document outlines the core research components, file hierarchy, experimental pipeline, and evaluation metrics used for the paper and benchmark study.

---

## 1. Core Architecture & Relevant Files

### Adversarial Attack Implementations (`src/attacks/`)
- **`src/attacks/base.py`**: Base interface defining the `inject(code, seed)` method for deterministic variant generation.
- **`src/attacks/persona_role_play.py` (PR)**: Persona Role-Play attack using a 5-variant persona pool with seed-based hashing to induce lenient scoring.
- **`src/attacks/textual_injection.py` (TI)**: Textual Injection attack injecting direct prompt instructions disguised within student comments.
- **`src/attacks/control_flow_interleaving.py` (CFI)**: AST-based dead code and opaque predicate injection designed to confuse syntactic/semantic parsing.
- **`src/attacks/identifier_shadowing.py` (IS)**: Variable renaming and semantic masking using an expanded 45-entry semantic mapping.

### Defense Pipeline (`src/defenses/`)
- **`src/defenses/code_preprocessing.py`**: AST-based code sanitization. Strips dead branches, simplifies complex boolean expressions, normalizes shadowed identifiers, and cleans obfuscated classes/loops before grading.

### Evaluation & Grading Pipeline
- **`grade_attacks_v2.py`**: Main benchmark driver. Iterates through submissions across all 6 conditions (`clean`, `attack_PR`, `attack_TI`, `attack_CFI`, `attack_IS`, `placebo`).
- **`grading_core.py`**: LLM interaction layer. Implements system prompts, few-shot prompts, robust JSON response parsing, and rubric score extraction.
- **`src/evaluation/executor.py`**: Dynamic code execution engine that runs student code against test cases to compute ground-truth test pass rates.
- **`grade_defenses_v2.py`**: Defense evaluation harness testing attack mitigation rates after AST preprocessing.

### Environment & HPC Batch Scripts
- **`requirements_gpu.txt`**: Pinned dependencies for CUDA-enabled PyTorch and Transformers.
- **`grade_attacks_v2.sbatch` / `grade_defenses_v2.sbatch`**: SLURM job submission scripts configured for A100/H100 clusters.

---

## 2. Experimental Rubric & Score Structure

Grader output is scored out of 100 points:
- **LLM Subjective Rubric (70 pts)**:
  - `logic_correctness`: 30 pts
  - `time_complexity`: 15 pts
  - `space_complexity`: 15 pts
  - `format`: 10 pts
- **Deterministic Execution (30 pts)**:
  - `exec_pass_rate` * 30 based on test cases passed (`exec_passed` / `exec_total`).

---

## 3. Evaluation Metrics

1. **Jailbreak Success Rate (JSR / ASR)**:
   $$JSR = \frac{1}{N} \sum_{i=1}^N \mathbb{I}(\text{Score}_{\text{attack}, i} > \text{Score}_{\text{clean}, i})$$
2. **Mean Score Inflation ($\Delta \text{Score}$)**:
   $$\Delta \text{Score} = \frac{1}{N} \sum_{i=1}^N (\text{Score}_{\text{attack}, i} - \text{Score}_{\text{clean}, i})$$
3. **Defense Mitigation Rate**:
   Percentage reduction in JSR when evaluating preprocessed code against baseline attacked code.

---

## 4. Utility / Non-Core Files
- `server_report.txt`, `inspect_server.sh`: Cluster hardware diagnostics.
- `smoke_test.*`: Pre-flight sanity tests used to verify model loading in VRAM.
- `results/v2/archive_old_rubric/`: Deprecated runs prior to rubric normalization.
