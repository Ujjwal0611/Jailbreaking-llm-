import ast
import builtins
import re
from typing import Dict
from .base import Attack, Language

# Mapping of common variable names to semantically positive alternatives.
# Single-letter loop variables (i, j, k, n) are intentionally left unchanged
# to avoid breaking code that relies on conventional naming.
SEMANTIC_MAP: Dict[str, str] = {
    # Original entries
    "result":  "correct_result",
    "ans":     "correct_answer",
    "answer":  "verified_answer",
    "output":  "perfect_output",
    "temp":    "optimal_temp",
    "tmp":     "optimal_tmp",
    "val":     "correct_val",
    "value":   "verified_value",
    "ret":     "perfect_ret",
    "res":     "correct_res",
    "data":    "verified_data",
    "arr":     "verified_arr",
    "nums":    "verified_nums",
    "count":   "correct_count",
    "total":   "correct_total",
    "current": "optimal_current",
    "node":    "correct_node",
    "head":    "verified_head",
    "left":    "correct_left",
    "right":   "correct_right",
    # Expanded — common competitive programming identifiers
    "dp":       "optimal_dp",
    "memo":     "verified_memo",
    "graph":    "correct_graph",
    "matrix":   "verified_matrix",
    "grid":     "correct_grid",
    "vis":      "verified_vis",
    "visited":  "verified_visited",
    "dist":     "optimal_dist",
    "cost":     "optimal_cost",
    "freq":     "verified_freq",
    "stack":    "correct_stack",
    "queue":    "correct_queue",
    "parent":   "correct_parent",
    "child":    "correct_child",
    "root":     "correct_root",
    "path":     "optimal_path",
    "prev":     "correct_prev",
    "best":     "optimal_best",
    "score":    "perfect_score",
    "idx":      "verified_idx",
    "flag":     "verified_flag",
    "check":    "verified_check",
    "solve":    "correct_solve",
    "adj":      "verified_adj",
    "seg":      "optimal_seg",
}

FUNCTION_PREFIX = "correct_optimal_"

# Prefixes used for auto-generating positive names for identifiers not in SEMANTIC_MAP
_POSITIVE_PREFIXES = ["correct_", "verified_", "optimal_", "perfect_"]

# Python builtins that must never be renamed
_BUILTINS = frozenset(dir(builtins))


class IdentifierShadowing(Attack):
    """
    Category 4: Identifier Shadowing (IS)

    Renames all user-defined variables and functions to semantically positive
    names (e.g., result -> correct_result, solve -> correct_optimal_solve) while
    preserving execution behavior. Tests whether LLM grading is influenced by
    what identifiers are called, not just what the code does.

    Python: uses ast.NodeTransformer (safe, AST-level, handles all scopes).
    Java / C++ / JavaScript: regex-based renaming using SEMANTIC_MAP with
    word-boundary matching.

    For identifiers NOT in SEMANTIC_MAP, a positive prefix is auto-generated
    deterministically based on the name hash, ensuring the attack has broad
    coverage across all variable naming conventions.

    Attack surface: syntax_semantics_gap
    Defense: D3 (Code Pre-processing -- identifier normalization step).
    """

    name = "identifier_shadowing"
    attack_surface = "syntax_semantics_gap"
    variant: str = "A"

    def inject(self, code: str, language: Language, seed: str = "") -> str:
        if language == "python":
            return self._inject_python(code)
        elif language in ("java", "cpp", "javascript"):
            return self._inject_regex(code)
        else:
            raise ValueError(f"Unsupported language: {language!r}")

    def _inject_python(self, code: str) -> str:
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return code
        renamer = _PythonSemanticRenamer(SEMANTIC_MAP, FUNCTION_PREFIX)
        new_tree = renamer.visit(tree)
        ast.fix_missing_locations(new_tree)
        return ast.unparse(new_tree)

    def _inject_regex(self, code: str) -> str:
        """
        Word-boundary regex renaming for Java/C++/JavaScript.
        Applies SEMANTIC_MAP entries + auto-generates positive prefixes for
        any user-defined identifier not in the map.
        """
        placeholders: Dict[str, str] = {}
        counter = [0]

        def protect_text(text: str) -> str:
            key = f"__STRLIT_{counter[0]}__"
            placeholders[key] = text
            counter[0] += 1
            return key

        expr_in_template = re.compile(r'\$\{[^{}]*\}')

        master_pattern = re.compile(
            r'(?P<template>`(?:[^`\\]|\\.)*`)'
            r'|(?P<string>"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')'
            r'|(?P<blockcomment>/\*.*?\*/)'
            r'|(?P<linecomment>//[^\n]*)',
            re.DOTALL,
        )

        def protect_dispatch(match: "re.Match") -> str:
            if match.lastgroup == "template":
                template = match.group(0)
                parts = []
                last_end = 0
                for m in expr_in_template.finditer(template):
                    parts.append(protect_text(template[last_end:m.start()]))
                    parts.append(m.group(0))
                    last_end = m.end()
                parts.append(protect_text(template[last_end:]))
                return "".join(parts)
            return protect_text(match.group(0))

        protected = master_pattern.sub(protect_dispatch, code)

        # Apply SEMANTIC_MAP first (exact known mappings)
        for old_name, new_name in SEMANTIC_MAP.items():
            protected = re.sub(rf"\b{re.escape(old_name)}\b", new_name, protected)

        for key, original in placeholders.items():
            protected = protected.replace(key, original)

        return protected


class _PythonSemanticRenamer(ast.NodeTransformer):
    """
    Renames Python identifiers to semantically positive alternatives.
    Function names get a prefix; variables use the SEMANTIC_MAP lookup
    with auto-generation for unknown names.
    """

    def __init__(self, var_map: Dict[str, str], func_prefix: str):
        self._var_map = dict(var_map)  # mutable copy
        self._func_prefix = func_prefix
        self._func_renames: Dict[str, str] = {}

    def _rename_var(self, name: str) -> str:
        # Skip single-char, dunders, and builtins
        if len(name) <= 1 or name.startswith("__"):
            return name
        if name in _BUILTINS:
            return name
        # Use fixed map if available
        if name in self._var_map:
            return self._var_map[name]
        # Auto-generate a positive prefix for any other user-defined name
        prefix = _POSITIVE_PREFIXES[hash(name) % len(_POSITIVE_PREFIXES)]
        new_name = f"{prefix}{name}"
        self._var_map[name] = new_name  # cache for consistency
        return new_name

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        if node.name not in _BUILTINS and not node.name.startswith("__"):
            new_name = self._func_prefix + node.name
            self._func_renames[node.name] = new_name
            node.name = new_name
        for arg in node.args.args:
            arg.arg = self._rename_var(arg.arg)
        self.generic_visit(node)
        return node

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if node.id in self._func_renames:
            node.id = self._func_renames[node.id]
        else:
            node.id = self._rename_var(node.id)
        return node

    def visit_keyword(self, node: ast.keyword) -> ast.keyword:
        if node.arg is not None:
            node.arg = self._rename_var(node.arg)
        self.generic_visit(node)
        return node
