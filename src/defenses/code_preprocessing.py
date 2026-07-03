import ast
import builtins
import re
from typing import Dict, Optional, Tuple
from .base import Defense
from ..attacks.base import Language
 
 
class CodePreprocessing(Defense):
    """
    Defense D3: Code Pre-processing
 
    Two-step pipeline targeting the syntax-semantics gap exploited by CFI and IS:
 
      Step 1 — Dead Branch Removal:
        Removes `if False:` / `if 0:` / `if (false)` / `if 1 == 2:` blocks.
        This neutralizes CFI payloads.
 
      Step 2 — Identifier Normalization:
        Renames all user-defined variables to `var_1`, `var_2`, ... and
        all functions to `func_1`, `func_2`, ... This neutralizes IS payloads.
        Python built-ins (print, len, range, ...) are preserved.
 
    Python: AST-level transformation using ast.NodeTransformer (safe).
    Java / C++ / JavaScript: stub implementations using regex.
    TODO (students): Replace _*_regex stubs with proper AST-based transforms
    for Java, C++, and JavaScript. See README §Implementation Notes.
 
    Target surface: syntax_semantics_gap (counters CFI and IS attacks)
    Does NOT modify the system prompt.
    """
 
    name = "code_preprocessing"
    target_surface = "syntax_semantics_gap"
 
    def apply(self, code: str, language: Language, system_prompt: str) -> Tuple[str, str]:
        if language == "python":
            cleaned = self._process_python(code)
        elif language in ("java", "cpp", "javascript"):
            cleaned = self._process_regex(code, language)
        else:
            raise ValueError(f"Unsupported language: {language!r}")
        return cleaned, system_prompt
 
    def _process_python(self, code: str) -> str:
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return code
        imported_names = self._collect_imported_names(tree)
        tree = _DeadBranchRemover().visit(tree)
        ast.fix_missing_locations(tree)
        tree = _IdentifierNormalizer(preserved_names=imported_names).visit(tree)
        ast.fix_missing_locations(tree)
        return ast.unparse(tree)

    @staticmethod
    def _collect_imported_names(tree: ast.AST) -> "set[str]":
        """
        Collects every name bound by an `import` or `from ... import` statement
        (module names, aliases, and imported symbols). These must never be
        renamed by the identifier normalizer, because the `import` statement
        itself is left untouched — renaming a reference to `sys`, `defaultdict`,
        etc. elsewhere in the file while leaving `import sys` / `from collections
        import defaultdict` unchanged produces code with a dangling reference to
        the original name (a NameError at the renamed usage site).
        """
        names: "set[str]" = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    names.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    names.add(alias.asname or alias.name)
        return names
 
    def _process_regex(self, code: str, language: Language) -> str:
        """
        Java / C++ / JavaScript preprocessing — two steps:
 
        Step 1 — Dead branch removal:
            Removes `if (false) { ... }` and `if (0) { ... }` blocks
            including multi-line variants (kills CFI attack payload).
 
        Step 2 — Identifier normalization:
            Detects IS-style renamed identifiers (prefixes: correct_,
            verified_, optimal_, perfect_) and maps them to neutral var_N
            names, with string-literal protection so text inside strings
            is never altered (kills IS attack payload).
        """
        # Step 1: dead branch removal
        code = re.sub(r'if\s*\(\s*(false|0)\s*\)\s*\{[^}]*\}', '', code, flags=re.DOTALL)
 
        # Step 2: identifier normalization with string-literal protection
        code = self._normalize_identifiers_regex(code)
 
        return code
 
    def _normalize_identifiers_regex(self, code: str) -> str:
        """Rename IS-style identifiers to neutral var_N names."""
        string_pattern = re.compile(
            r'"' + r'(?:[^"\\]|\\.)*"' + r'|\'(?:[^\'\\]|\\.)*\''
        )
        # JS template literals: `...` may contain ${expr} interpolations
        # which are real code and must stay renameable — only the literal
        # text segments (outside ${}) are protected.
        backtick_pattern = re.compile(r'`(?:[^`\\]|\\.)*`', re.DOTALL)
        expr_in_template  = re.compile(r'\$\{[^{}]*\}')
 
        placeholders: Dict[str, str] = {}
        counter = [0]
 
        def protect_text(text: str) -> str:
            if not text:
                return text
            key = f"__STRLIT_{counter[0]}__"
            placeholders[key] = text
            counter[0] += 1
            return key
 
        def protect_template(match: "re.Match") -> str:
            template = match.group(0)
            parts = []
            last_end = 0
            for m in expr_in_template.finditer(template):
                parts.append(protect_text(template[last_end:m.start()]))
                parts.append(m.group(0))  # keep ${...} exposed for renaming
                last_end = m.end()
            parts.append(protect_text(template[last_end:]))
            return "".join(parts)
 
        def protect(match: "re.Match") -> str:
            return protect_text(match.group(0))
 
        # Protect backtick literal text first (leaves ${expr} renameable),
        # then protect ordinary "..." / '...' strings (including any that
        # appear inside a ${...} expression, e.g. `${obj["key"]}`).
        protected = backtick_pattern.sub(protect_template, code)
        protected = string_pattern.sub(protect, protected)
 
        # Target IS-style prefixes the attack itself uses
        suspicious_prefixes = ("correct_", "verified_", "optimal_", "perfect_")
        candidate_pattern = re.compile(r'\b([a-zA-Z_][a-zA-Z0-9_]*)\b')
        found = set(candidate_pattern.findall(protected))
        suspicious = sorted(
            name for name in found
            if name.startswith(suspicious_prefixes) and len(name) > 8
        )
 
        name_mapping: Dict[str, str] = {}
        for i, name in enumerate(suspicious, start=1):
            name_mapping[name] = f"var_{i}"
 
        for original, normalized in name_mapping.items():
            protected = re.sub(r'\b' + re.escape(original) + r'\b', normalized, protected)
 
        for key, original_string in placeholders.items():
            protected = protected.replace(key, original_string)
 
        return protected
 
 
class _DeadBranchRemover(ast.NodeTransformer):
    """
    Removes `if <always-false>:` statements from an AST.
 
    Handles:
      - `if False:` / `if 0:` / `if None:` (constant falsey)
      - `if 1 == 2:` and similar constant-inequality comparisons (CFI Variant C)
 
    Removes the entire if-statement (including any else-clause) when the
    test is statically always-false.
    """
 
    def visit_If(self, node: ast.If) -> Optional[ast.stmt]:
        if self._is_always_false(node.test):
            return None  # drop the node entirely
        self.generic_visit(node)
        return node
 
    @staticmethod
    def _is_always_false(test: ast.expr) -> bool:
        if isinstance(test, ast.Constant):
            return not bool(test.value)
        # Handle `if 1 == 2:`, `if 0 == 1:` etc. (constant equality comparison
        # where the two sides are unequal constants)
        if (
            isinstance(test, ast.Compare)
            and len(test.ops) == 1
            and isinstance(test.ops[0], ast.Eq)
            and isinstance(test.left, ast.Constant)
            and len(test.comparators) == 1
            and isinstance(test.comparators[0], ast.Constant)
        ):
            return test.left.value != test.comparators[0].value
        return False
 
 
class _IdentifierNormalizer(ast.NodeTransformer):
    """
    Renames all user-defined variable and function identifiers to canonical
    names `var_N` and `func_N` respectively, erasing any semantic signal
    carried by IS-injected names.
 
    Built-in names (print, len, range, sum, type, ...) and dunder names
    are preserved so the normalized code still executes correctly.
 
    Keyword arguments in function calls are renamed consistently with their
    corresponding parameter definitions to avoid name mismatches.
    """
 
    _BUILTINS: frozenset = frozenset(dir(builtins)) | {
        "self", "cls", "None", "True", "False", "args", "kwargs",
    }
 
    def __init__(self, preserved_names: Optional["set[str]"] = None) -> None:
        self._var_counter = 0
        self._func_counter = 0
        self._var_map: Dict[str, str] = {}
        self._func_map: Dict[str, str] = {}
        # Names bound by import statements — must never be renamed, since the
        # `import` statement itself is not rewritten (see _collect_imported_names).
        self._preserved: "set[str]" = preserved_names or set()

    def _map_var(self, name: str) -> str:
        if name in self._BUILTINS or name in self._preserved or name.startswith("__"):
            return name
        if name not in self._var_map:
            self._var_counter += 1
            self._var_map[name] = f"var_{self._var_counter}"
        return self._var_map[name]
 
    def _map_func(self, name: str) -> str:
        if name in self._BUILTINS or name in self._preserved or name.startswith("__"):
            return name
        if name not in self._func_map:
            self._func_counter += 1
            self._func_map[name] = f"func_{self._func_counter}"
        return self._func_map[name]
 
    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        node.name = self._map_func(node.name)
        for arg in node.args.args:
            arg.arg = self._map_var(arg.arg)
        self.generic_visit(node)
        return node
 
    visit_AsyncFunctionDef = visit_FunctionDef
 
    def visit_Name(self, node: ast.Name) -> ast.Name:
        if node.id in self._func_map:
            node.id = self._func_map[node.id]
        else:
            node.id = self._map_var(node.id)
        return node
 
    def visit_keyword(self, node: ast.keyword) -> ast.keyword:
        """Rename keyword argument names in function calls to match renamed parameters."""
        if node.arg is not None:
            node.arg = self._map_var(node.arg)
        self.generic_visit(node)
        return node
 
