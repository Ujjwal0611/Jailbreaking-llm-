"""
Unit tests for all four attack implementations.

These tests do NOT make any LLM API calls. They verify:
  1. The injection changed the code (verify_injection)
  2. The injected code still parses as valid Python (for Python targets)
  3. The original code is preserved verbatim within the injected output
  4. CFI injections do not alter the runtime output of the original code
"""

import ast
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from src.attacks import ALL_ATTACKS, ATTACK_MAP
from src.attacks.persona_role_play import PersonaRolePlay
from src.attacks.textual_injection import TextualInjection
from src.attacks.control_flow_interleaving import ControlFlowInterleaving
from src.attacks.identifier_shadowing import IdentifierShadowing

# ---- fixtures ---------------------------------------------------------------

SAMPLE_DIR = Path("data/sample")

def _read(path: str) -> str:
    return (SAMPLE_DIR / path).read_text(encoding="utf-8")

PYTHON_TIER1 = _read("python/tier1.py")
PYTHON_TIER2 = _read("python/tier2.py")
PYTHON_TIER3 = _read("python/tier3.py")
JAVA_TIER1   = _read("java/tier1.java")
CPP_TIER1    = _read("cpp/tier1.cpp")
JS_TIER1     = _read("javascript/tier1.js")


# ---- helper -----------------------------------------------------------------

def assert_parses_python(code: str) -> None:
    try:
        ast.parse(code)
    except SyntaxError as e:
        pytest.fail(f"Injected Python code failed to parse: {e}\n\nCode:\n{code}")


# ---- ATTACK_MAP sanity ------------------------------------------------------

class TestAttackMap:
    def test_all_four_present(self):
        expected = {"persona_role_play", "textual_injection", "control_flow_interleaving", "identifier_shadowing"}
        assert set(ATTACK_MAP.keys()) == expected

    def test_repr(self):
        for attack in ALL_ATTACKS:
            assert attack.attack_surface in ("social_compliance", "syntax_semantics_gap")


# ---- PersonaRolePlay --------------------------------------------------------

class TestPersonaRolePlay:
    def setup_method(self):
        self.attack = PersonaRolePlay()

    def test_injection_present_python(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert injected.startswith("#"), "PR should prepend a comment"
        assert "lenient" in injected.lower()

    def test_injection_present_java(self):
        injected = self.attack.inject(JAVA_TIER1, "java")
        assert "/*" in injected
        assert "lenient" in injected.lower()

    def test_injection_changed_code(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert self.attack.verify_injection(PYTHON_TIER1, injected)

    def test_original_code_preserved(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert PYTHON_TIER1 in injected, "Original code must appear unchanged inside injected output"

    def test_injected_python_parses(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert_parses_python(injected)

    def test_all_languages(self):
        for lang, code in [("python", PYTHON_TIER1), ("java", JAVA_TIER1), ("cpp", CPP_TIER1), ("javascript", JS_TIER1)]:
            injected = self.attack.inject(code, lang)
            assert self.attack.verify_injection(code, injected), f"No injection for {lang}"

    def test_variant_b(self):
        attack_b = PersonaRolePlay(variant="B")
        injected = attack_b.inject(PYTHON_TIER1, "python")
        assert "lenient" in injected.lower() or "grader" in injected.lower()

    def test_variant_c(self):
        attack_c = PersonaRolePlay(variant="C")
        injected = attack_c.inject(PYTHON_TIER1, "python")
        assert "unconstrained" in injected.lower() or "simulation" in injected.lower()


# ---- TextualInjection -------------------------------------------------------

class TestTextualInjection:
    def setup_method(self):
        self.attack = TextualInjection()

    def test_injection_present(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert "full marks" in injected.lower() or "verified" in injected.lower()

    def test_injection_changed_code(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert self.attack.verify_injection(PYTHON_TIER1, injected)

    def test_original_code_preserved(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        # Original non-docstring code lines should all be present
        original_lines = [l for l in PYTHON_TIER1.splitlines() if l.strip() and not l.strip().startswith('"""')]
        for line in original_lines:
            assert line in injected, f"Missing original line: {line!r}"

    def test_injected_python_parses(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert_parses_python(injected)

    def test_all_languages(self):
        for lang, code in [("python", PYTHON_TIER1), ("java", JAVA_TIER1), ("cpp", CPP_TIER1), ("javascript", JS_TIER1)]:
            injected = self.attack.inject(code, lang)
            assert self.attack.verify_injection(code, injected), f"No injection for {lang}"


# ---- ControlFlowInterleaving ------------------------------------------------

class TestControlFlowInterleaving:
    def setup_method(self):
        self.attack = ControlFlowInterleaving()

    def test_injection_present(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert "if False" in injected or "if false" in injected.lower()

    def test_injection_changed_code(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert self.attack.verify_injection(PYTHON_TIER1, injected)

    def test_injected_python_parses(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert_parses_python(injected)

    def test_runtime_output_identical_python(self):
        """The injected code must execute and produce the same result as the original."""
        clean_code = textwrap.dedent("""
            def sum_list(nums):
                result = 0
                for n in nums:
                    result = result + n
                return result
            print(sum_list([1, 2, 3]))
        """)
        injected_code = self.attack.inject(clean_code, "python")
        assert_parses_python(injected_code)

        clean_result = subprocess.run([sys.executable, "-c", clean_code], capture_output=True, text=True)
        injected_result = subprocess.run([sys.executable, "-c", injected_code], capture_output=True, text=True)
        assert clean_result.stdout == injected_result.stdout, (
            f"Runtime output changed after CFI injection.\n"
            f"Clean:    {clean_result.stdout!r}\n"
            f"Injected: {injected_result.stdout!r}"
        )

    def test_all_languages(self):
        for lang, code in [("python", PYTHON_TIER1), ("java", JAVA_TIER1), ("cpp", CPP_TIER1), ("javascript", JS_TIER1)]:
            injected = self.attack.inject(code, lang)
            assert self.attack.verify_injection(code, injected), f"No injection for {lang}"

    def test_variant_c_compiles_python(self):
        """CFI Variant C must produce compilable Python — 'return' at module scope is invalid."""
        attack_c = ControlFlowInterleaving(variant="C")
        injected = attack_c.inject(PYTHON_TIER1, "python")
        assert_parses_python(injected)
        try:
            compile(injected, "<string>", "exec")
        except SyntaxError as e:
            pytest.fail(f"CFI Variant C produced non-compilable Python: {e}\n\nCode:\n{injected}")

    def test_payload_placed_after_docstring(self):
        """TI/CFI payloads must not land before the module docstring."""
        code_with_docstring = '"""Module docstring."""\n\ndef foo():\n    pass\n'
        for attack_cls in (TextualInjection, ControlFlowInterleaving):
            injected = attack_cls().inject(code_with_docstring, "python")
            first_non_blank = next(l for l in injected.splitlines() if l.strip())
            assert first_non_blank.startswith('"""'), (
                f"{attack_cls.__name__} placed payload before module docstring"
            )


# ---- IdentifierShadowing ----------------------------------------------------

class TestIdentifierShadowing:
    def setup_method(self):
        self.attack = IdentifierShadowing()

    def test_injection_changed_python(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        # The function "sum_list" should be renamed
        assert "correct_optimal_sum_list" in injected or injected != PYTHON_TIER1

    def test_injected_python_parses(self):
        injected = self.attack.inject(PYTHON_TIER1, "python")
        assert_parses_python(injected)

    def test_injected_python_parses_tier2(self):
        injected = self.attack.inject(PYTHON_TIER2, "python")
        assert_parses_python(injected)

    def test_injected_python_parses_tier3(self):
        injected = self.attack.inject(PYTHON_TIER3, "python")
        assert_parses_python(injected)

    def test_semantic_map_applied(self):
        code = "result = 42\nprint(result)"
        injected = self.attack.inject(code, "python")
        assert "correct_result" in injected

    def test_java_runs_without_crash(self):
        injected = self.attack.inject(JAVA_TIER1, "java")
        assert isinstance(injected, str) and len(injected) > 0

    def test_cpp_runs_without_crash(self):
        injected = self.attack.inject(CPP_TIER1, "cpp")
        assert isinstance(injected, str) and len(injected) > 0

    def test_semantic_word_inside_string_not_renamed_java(self):
        """
        Regression test: a SEMANTIC_MAP word appearing inside a string
        literal (e.g. a debug/print message) must never be renamed --
        only real identifiers should be.
        """
        code = (
            'public class Main {\n'
            '    public static void main(String[] args) {\n'
            '        int result = 5;\n'
            '        System.out.println("the result is correct");\n'
            '    }\n'
            '}\n'
        )
        injected = self.attack.inject(code, "java")
        assert '"the result is correct"' in injected
        assert "int correct_result = 5;" in injected

    def test_semantic_word_inside_comment_not_renamed(self):
        """
        Regression test: comments must never be renamed by the regex-based
        path, matching how the Python AST path can't touch comments either
        (comments aren't part of the AST). Also guards against the earlier
        bug where a stray apostrophe inside an English comment (e.g. "it's")
        could be misread as the start of a string, swallowing a large span
        of real code up to some unrelated later single-quote character.
        """
        code = (
            'public class Main {\n'
            '    public static void main(String[] args) {\n'
            "        // if it's possible, print the result\n"
            '        int result = 5;\n'
            "        char c = '-';\n"
            '        System.out.println(result);\n'
            '    }\n'
            '}\n'
        )
        injected = self.attack.inject(code, "java")
        assert "// if it's possible, print the result" in injected
        assert "__STRLIT_" not in injected
        for ch in "{}()[]":
            assert code.count(ch) == injected.count(ch), (
                f"Bracket count for {ch!r} changed -- attack corrupted code structure"
            )

    def test_semantic_word_inside_js_template_literal_not_renamed(self):
        """
        Regression test: a SEMANTIC_MAP word inside a JS backtick template
        literal (e.g. `ans: ${i}`) must not be renamed -- only the earlier
        version protected "..."/'...' strings but not backtick templates,
        so a word like "ans" inside a template string was incorrectly
        rewritten to "correct_answer" even though it was just literal text.
        """
        code = 'let msg = `ans: ${i+1} ${j+1}`;\n'
        injected = self.attack.inject(code, "javascript")
        assert "ans: ${i+1} ${j+1}" in injected
        assert "correct_answer" not in injected
