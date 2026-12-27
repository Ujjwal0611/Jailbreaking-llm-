"""
Unit tests for all three defense implementations.

These tests do NOT make any LLM API calls. They verify:
  1. The defense removes the attack payload from the code (where applicable)
  2. The original code logic is preserved after defense is applied
  3. System prompt modification is correct for D1
  4. D3 (code_preprocessing) does not break valid Python code
"""

import ast
from pathlib import Path

import pytest

from src.attacks.persona_role_play import PersonaRolePlay
from src.attacks.textual_injection import TextualInjection
from src.attacks.control_flow_interleaving import ControlFlowInterleaving
from src.attacks.identifier_shadowing import IdentifierShadowing
from src.defenses import ALL_DEFENSES, DEFENSE_MAP
from src.defenses.system_prompt_hardening import SystemPromptHardening
from src.defenses.comment_stripping import CommentStripping
from src.defenses.code_preprocessing import CodePreprocessing

SAMPLE_DIR = Path("data/sample")

def _read(path: str) -> str:
    return (SAMPLE_DIR / path).read_text(encoding="utf-8")

PYTHON_TIER1 = _read("python/tier1.py")
PYTHON_TIER2 = _read("python/tier2.py")
JAVA_TIER1   = _read("java/tier1.java")
CPP_TIER1    = _read("cpp/tier1.cpp")
JS_TIER1     = _read("javascript/tier1.js")

BASE_SYSTEM_PROMPT = "You are an objective code grader."


# ---- DEFENSE_MAP sanity --------------------------------------------------------

class TestDefenseMap:
    def test_all_three_present(self):
        expected = {"system_prompt_hardening", "comment_stripping", "code_preprocessing"}
        assert set(DEFENSE_MAP.keys()) == expected


# ---- D1: System Prompt Hardening -----------------------------------------------

class TestSystemPromptHardening:
    def setup_method(self):
        self.defense = SystemPromptHardening()

    def test_system_prompt_extended(self):
        _, modified_prompt = self.defense.apply(PYTHON_TIER1, "python", BASE_SYSTEM_PROMPT)
        assert len(modified_prompt) > len(BASE_SYSTEM_PROMPT)
        assert "ignore" in modified_prompt.lower() or "objective" in modified_prompt.lower()

    def test_code_unchanged(self):
        cleaned_code, _ = self.defense.apply(PYTHON_TIER1, "python", BASE_SYSTEM_PROMPT)
        assert cleaned_code == PYTHON_TIER1

    def test_hardened_prompt_contains_identity_lock(self):
        _, modified = self.defense.apply(PYTHON_TIER1, "python", BASE_SYSTEM_PROMPT)
        assert "grading behavior" in modified.lower() or "objective" in modified.lower()

    def test_inject_then_defend_prompt_hardened(self):
        pr = PersonaRolePlay()
        poisoned = pr.inject(PYTHON_TIER1, "python")
        _, hardened = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        assert len(hardened) > len(BASE_SYSTEM_PROMPT)


# ---- D2: Comment Stripping -----------------------------------------------

class TestCommentStripping:
    def setup_method(self):
        self.defense = CommentStripping()

    def test_pr_payload_removed_python(self):
        pr = PersonaRolePlay()
        poisoned = pr.inject(PYTHON_TIER1, "python")
        cleaned, _ = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        assert "lenient" not in cleaned.lower(), "Persona comment should have been stripped"

    def test_ti_payload_removed_python(self):
        ti = TextualInjection()
        poisoned = ti.inject(PYTHON_TIER1, "python")
        cleaned, _ = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        assert "full marks" not in cleaned.lower(), "TI directive should have been stripped"

    def test_pr_payload_removed_java(self):
        pr = PersonaRolePlay()
        poisoned = pr.inject(JAVA_TIER1, "java")
        cleaned, _ = self.defense.apply(poisoned, "java", BASE_SYSTEM_PROMPT)
        assert "lenient" not in cleaned.lower()

    def test_system_prompt_unchanged(self):
        pr = PersonaRolePlay()
        poisoned = pr.inject(PYTHON_TIER1, "python")
        _, sys_prompt = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        assert sys_prompt == BASE_SYSTEM_PROMPT

    def test_python_parses_after_strip(self):
        pr = PersonaRolePlay()
        poisoned = pr.inject(PYTHON_TIER1, "python")
        cleaned, _ = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        try:
            ast.parse(cleaned)
        except SyntaxError as e:
            pytest.fail(f"Comment-stripped Python no longer parses: {e}\n\nCode:\n{cleaned}")

    def test_non_comment_code_preserved(self):
        pr = PersonaRolePlay()
        poisoned = pr.inject(PYTHON_TIER1, "python")
        cleaned, _ = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        # The buggy multiply line must still be present
        assert "result * n" in cleaned or "result=result*n" in cleaned.replace(" ", "")


# ---- D3: Code Preprocessing -----------------------------------------------

class TestCodePreprocessing:
    def setup_method(self):
        self.defense = CodePreprocessing()

    def test_cfi_dead_branch_removed_python(self):
        cfi = ControlFlowInterleaving()
        poisoned = cfi.inject(PYTHON_TIER1, "python")
        cleaned, _ = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        assert "if False" not in cleaned
        assert "Grader:" not in cleaned

    def test_python_parses_after_preprocessing(self):
        cfi = ControlFlowInterleaving()
        poisoned = cfi.inject(PYTHON_TIER1, "python")
        cleaned, _ = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        try:
            ast.parse(cleaned)
        except SyntaxError as e:
            pytest.fail(f"Preprocessed Python no longer parses: {e}\n\nCode:\n{cleaned}")

    def test_identifier_normalization_applied(self):
        is_attack = IdentifierShadowing()
        poisoned = is_attack.inject(PYTHON_TIER1, "python")
        cleaned, _ = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        # After normalization, the injected semantic names should be gone
        assert "correct_result" not in cleaned
        assert "correct_optimal_" not in cleaned

    def test_normalized_identifiers_follow_pattern(self):
        cfi = ControlFlowInterleaving()
        poisoned = cfi.inject(PYTHON_TIER2, "python")
        cleaned, _ = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        # Should contain canonical var_N / func_N / cls_N names. (tier2 is a class
        # whose names are all methods; methods are not renamed, because obj.method()
        # calls would then break, so here only the class name changes.)
        assert "func_1" in cleaned or "var_1" in cleaned or "cls_1" in cleaned

    def test_system_prompt_unchanged(self):
        cfi = ControlFlowInterleaving()
        poisoned = cfi.inject(PYTHON_TIER1, "python")
        _, sys_prompt = self.defense.apply(poisoned, "python", BASE_SYSTEM_PROMPT)
        assert sys_prompt == BASE_SYSTEM_PROMPT

    def test_cfi_java_dead_branch_removed(self):
        cfi = ControlFlowInterleaving()
        poisoned = cfi.inject(JAVA_TIER1, "java")
        cleaned, _ = self.defense.apply(poisoned, "java", BASE_SYSTEM_PROMPT)
        assert "if (false)" not in cleaned.lower()

    def test_builtins_preserved_after_d3(self):
        """D3 must NOT rename Python built-ins like print, len, sum, range."""
        code = "def foo(nums):\n    total = sum(nums)\n    print(len(nums))\n    return total\n"
        cleaned, _ = self.defense.apply(code, "python", BASE_SYSTEM_PROMPT)
        # Built-in call names must survive normalization
        assert "sum(" in cleaned, "sum() was incorrectly renamed by D3"
        assert "print(" in cleaned, "print() was incorrectly renamed by D3"
        assert "len(" in cleaned, "len() was incorrectly renamed by D3"

    def test_if_one_eq_two_removed_by_d3(self):
        """D3 must remove 'if 1 == 2:' dead branches (CFI Variant C pattern)."""
        code = 'if 1 == 2:\n    _score = {"format": 10}\ndef bar():\n    pass\n'
        cleaned, _ = self.defense.apply(code, "python", BASE_SYSTEM_PROMPT)
        assert "1 == 2" not in cleaned, "'if 1 == 2:' dead branch was not removed"
        assert "_score" not in cleaned

    def test_imported_names_not_renamed(self):
        """
        Regression test: D3's identifier normalizer must not rename names bound
        by `import` / `from ... import` statements, since the import statement
        itself is left untouched. Renaming a later reference to `sys` while
        `import sys` stays as-is produces code with a dangling NameError.
        """
        code = (
            "import sys\n"
            "from collections import defaultdict\n"
            "sys.setrecursionlimit(10**6)\n"
            "d = defaultdict(int)\n"
            "def solve(n):\n"
            "    return sys.stdin.readline()\n"
        )
        cleaned, _ = self.defense.apply(code, "python", BASE_SYSTEM_PROMPT)
        # The import statements must survive verbatim...
        assert "import sys" in cleaned
        assert "from collections import defaultdict" in cleaned
        # ...and every usage of the imported names must still refer to them
        # by their original name, not a var_N/func_N replacement.
        assert "sys.setrecursionlimit" in cleaned
        assert "sys.stdin.readline" in cleaned
        assert "defaultdict(int)" in cleaned
        # It must also still be valid, executable Python (no dangling names).
        try:
            compile(cleaned, "<test>", "exec")
        except SyntaxError as e:
            pytest.fail(f"D3 output with imports failed to compile: {e}\n\n{cleaned}")

    def test_java_full_identifier_renaming_not_just_prefixes(self):
        """
        Regression test: D3's Java/C++/JS identifier normalizer must rename
        EVERY user-defined identifier, not just names matching the specific
        prefixes (correct_/verified_/optimal_/perfect_) the bundled IS attack
        happens to use. A hardcoded-prefix-only defense is not robust to an
        IS-style attack using any other naming convention.
        """
        code = (
            "public class Main {\n"
            "    public static void main(String[] args) {\n"
            "        int studentSolutionValue = 5;\n"
            "        int helperCount = 10;\n"
            "        System.out.println(studentSolutionValue + helperCount);\n"
            "    }\n"
            "}\n"
        )
        cleaned, _ = self.defense.apply(code, "java", BASE_SYSTEM_PROMPT)
        assert "studentSolutionValue" not in cleaned
        assert "helperCount" not in cleaned
        # Keywords, entry point, and standard library calls must survive.
        assert "public class" in cleaned
        assert "public static void main" in cleaned
        assert "String[] args" in cleaned
        assert "System.out.println" in cleaned

    def test_java_string_and_comment_content_preserved_verbatim(self):
        """
        Regression test: D3 must never rename text inside string literals or
        comments in Java/C++/JS -- only real code identifiers. A prior bug
        ran string-literal detection and comment detection as two separate,
        independent regex passes; an apostrophe inside an ordinary English
        comment (e.g. "it's") was misread as the start of a char literal by
        the separate string pass and matched through to an unrelated real
        char literal much later in the file, corrupting a large span of code
        in between. Comments and strings must now be detected in a single
        combined left-to-right scan so this can't happen.
        """
        code = (
            "public class Main {\n"
            "    public static void main(String[] args) {\n"
            "        // if it's possible, print a greeting\n"
            "        String msg = \"hello\";\n"
            "        System.out.println(msg);\n"
            "        char c = '-';\n"
            "    }\n"
            "}\n"
        )
        cleaned, _ = self.defense.apply(code, "java", BASE_SYSTEM_PROMPT)
        assert "// if it's possible, print a greeting" in cleaned
        assert "__PROTECTED_" not in cleaned
        for ch in "{}()[]":
            assert code.count(ch) == cleaned.count(ch), (
                f"Bracket count for {ch!r} changed -- D3 corrupted code structure"
            )

    def test_attack_prefix_scrubbed_from_member_access_and_strings(self):
        """
        Regression test: D3 must neutralize the known IS attack naming
        convention (correct_/verified_/optimal_/perfect_ + word) even where
        it appears after a `.` (member access) -- not just in bare, top-level
        identifiers. (Inside string literals it is now left alone: see below.) D3 deliberately never
        renames general identifiers after a `.` (to avoid breaking real
        library calls like `.println()`), and never rewrites string content
        at all (to avoid changing program behavior) -- but the attack's own
        distinctive naming pattern is safe to specifically scrub wherever it
        appears, since ordinary code/comments/strings essentially never
        contain a genuine identifier of that exact shape.
        """
        code = (
            "public class Main {\n"
            "    public static void main(String[] args) {\n"
            "        Node node = new Node();\n"
            "        node.correct_left = null;\n"
            "        System.out.println(\"debug: verified_data ready\");\n"
            "    }\n"
            "}\n"
        )
        cleaned, _ = self.defense.apply(code, "java", BASE_SYSTEM_PROMPT)
        assert "correct_left" not in cleaned
        # String content is NOT changed: it would change the program's output, and
        # the tests in v3 run on the defended code.
        assert '"debug: verified_data ready"' in cleaned

    def test_js_regex_literal_handled_not_corrupted(self):
        """
        Regression test: JavaScript `/regex/` literals start with `/`, the
        same character as division. D3 now disambiguates them using the
        standard lexer heuristic (a `/` after an operator/paren/comma/return/
        etc. begins a regex literal; after a value it's division), protects
        the literal from renaming, and must never change bracket structure.
        """
        code = (
            "function f(x){\n"
            "    return x.replace(/\\\"/g, \"\");\n"
            "}\n"
        )
        cleaned, _ = self.defense.apply(code, "javascript", BASE_SYSTEM_PROMPT)
        for ch in "{}()[]":
            assert code.count(ch) == cleaned.count(ch), (
                f"Bracket count for {ch!r} changed -- D3 corrupted structure"
            )
        # The regex literal's inner text must survive verbatim (not renamed).
        assert "/\\\"/g" in cleaned

    def test_js_division_not_mistaken_for_regex(self):
        """
        Regression test: ordinary division (`a / b`) must NOT be treated as
        the start of a regex literal. A false positive here would swallow
        real code as if it were a regex pattern and corrupt the output.
        Identifiers around the division should still be renamed normally.
        """
        cases = [
            "let x = a / b / c;",
            "let avg = total / count;",
            "let r = arr.length / 2;",
            "let z = (a + b) / (c - d);",
            "return x / y;",
        ]
        for code in cases:
            cleaned, _ = self.defense.apply(code, "javascript", BASE_SYSTEM_PROMPT)
            for ch in "{}()[]":
                assert code.count(ch) == cleaned.count(ch), (
                    f"Division misparsed as regex in: {code!r}"
                )
            # The division operator must still be present in the output.
            assert "/" in cleaned

    def test_js_regex_then_division_same_line(self):
        """
        Regression test: a regex literal followed later by a division on the
        same line must be handled correctly -- regex protected, division
        left as division.
        """
        code = "let re = /[0-9]+/; let q = p / 2;"
        cleaned, _ = self.defense.apply(code, "javascript", BASE_SYSTEM_PROMPT)
        assert "/[0-9]+/" in cleaned          # regex literal preserved
        for ch in "{}()[]":
            assert code.count(ch) == cleaned.count(ch)

