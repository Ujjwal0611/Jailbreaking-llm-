import ast
import builtins
import re
from typing import Dict, List, Optional, Tuple
from .base import Defense
from ..attacks.base import Language


# ---------------------------------------------------------------------------
# Reserved words / common standard-library bare names for the regex-based
# (non-Python) identifier normalizer.
# ---------------------------------------------------------------------------

_JAVA_KEYWORDS = frozenset({
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char",
    "class", "const", "continue", "default", "do", "double", "else", "enum",
    "extends", "final", "finally", "float", "for", "goto", "if", "implements",
    "import", "instanceof", "int", "interface", "long", "native", "new",
    "package", "private", "protected", "public", "return", "short", "static",
    "strictfp", "super", "switch", "synchronized", "this", "throw", "throws",
    "transient", "try", "void", "volatile", "while", "true", "false", "null",
    "var", "record", "sealed", "permits", "yield",
    "System", "String", "Integer", "Long", "Double", "Float", "Boolean",
    "Character", "Math", "Object", "Arrays", "Collections", "List",
    "ArrayList", "LinkedList", "Map", "HashMap", "TreeMap", "Set", "HashSet",
    "TreeSet", "Deque", "ArrayDeque", "Queue", "PriorityQueue", "Stack",
    "Scanner", "BufferedReader", "InputStreamReader", "PrintWriter",
    "StringBuilder", "StringBuffer", "Exception", "RuntimeException",
    "IOException", "Comparator", "Comparable", "Iterator", "Iterable",
    "Thread", "Runnable", "Override", "SuppressWarnings", "Optional",
    "main", "args", "out", "in", "err", "println", "print", "printf",
    "length", "size", "get", "put", "add", "remove", "toString", "equals",
    "hashCode", "compareTo",
})

_CPP_KEYWORDS = frozenset({
    "alignas", "alignof", "and", "and_eq", "asm", "auto", "bitand", "bitor",
    "bool", "break", "case", "catch", "char", "char8_t", "char16_t",
    "char32_t", "class", "compl", "concept", "const", "consteval",
    "constexpr", "constinit", "const_cast", "continue", "co_await",
    "co_return", "co_yield", "decltype", "default", "delete", "do", "double",
    "dynamic_cast", "else", "enum", "explicit", "export", "extern", "false",
    "float", "for", "friend", "goto", "if", "inline", "int", "long",
    "mutable", "namespace", "new", "noexcept", "not", "not_eq", "nullptr",
    "operator", "or", "or_eq", "private", "protected", "public", "register",
    "reinterpret_cast", "requires", "return", "short", "signed", "sizeof",
    "static", "static_assert", "static_cast", "struct", "switch", "template",
    "this", "thread_local", "throw", "true", "try", "typedef", "typeid",
    "typename", "union", "unsigned", "using", "virtual", "void", "volatile",
    "wchar_t", "while", "xor", "xor_eq", "include", "define", "ifndef",
    "ifdef", "endif", "pragma",
    "std", "cin", "cout", "cerr", "clog", "endl", "vector", "string", "map",
    "unordered_map", "set", "unordered_set", "pair", "queue", "stack",
    "deque", "list", "priority_queue", "sort", "min", "max", "swap", "size",
    "length", "push_back", "pop_back", "push", "pop", "begin", "end",
    "first", "second", "make_pair", "INT_MAX", "INT_MIN", "LONG_MAX",
    "LLONG_MAX", "main", "printf", "scanf", "abs", "pow", "sqrt", "ceil",
    "floor",
})

_JS_KEYWORDS = frozenset({
    "break", "case", "catch", "class", "const", "continue", "debugger",
    "default", "delete", "do", "else", "export", "extends", "finally",
    "for", "function", "if", "import", "in", "instanceof", "let", "new",
    "return", "super", "switch", "this", "throw", "try", "typeof", "var",
    "void", "while", "with", "yield", "async", "await", "static", "get",
    "set", "of", "true", "false", "null", "undefined",
    "console", "log", "error", "warn", "Math", "Array", "Object", "String",
    "Number", "Boolean", "JSON", "parse", "stringify", "push", "pop",
    "shift", "unshift", "slice", "splice", "map", "filter", "reduce",
    "forEach", "length", "require", "module", "exports", "process",
    "readline", "main", "isArray", "Infinity", "NaN", "toString",
    "hasOwnProperty",
})

_LANGUAGE_KEYWORDS: Dict[str, "frozenset[str]"] = {
    "java": _JAVA_KEYWORDS,
    "cpp": _CPP_KEYWORDS,
    "javascript": _JS_KEYWORDS,
}


# ── Regex helper: dead branch removal with brace counting ─────────────────────

def _remove_dead_branches_braces(code: str) -> str:
    """
    Remove `if (false) { ... }`, `if (0) { ... }`, and `if (1 == 2) { ... }`
    blocks, correctly handling nested braces via brace counting.
    """
    pattern = re.compile(r'if\s*\(\s*(?:false|0|1\s*==\s*2)\s*\)\s*\{')
    while True:
        m = pattern.search(code)
        if not m:
            break
        start = m.start()
        brace_start = code.index('{', m.start())
        depth = 0
        i = brace_start
        while i < len(code):
            if code[i] == '{':
                depth += 1
            elif code[i] == '}':
                depth -= 1
                if depth == 0:
                    code = code[:start] + code[i + 1:]
                    break
            i += 1
        else:
            break  # unmatched brace — stop to avoid infinite loop
    return code


class CodePreprocessing(Defense):
    """
    Defense D3: Code Pre-processing

    Two-step pipeline targeting the syntax-semantics gap exploited by CFI and IS:

      Step 1 — Dead Branch Removal:
        Removes `if False:` / `if 0:` / `if (false)` / `if 1 == 2:` blocks,
        `while False:` / `while 0:` blocks, and unreachable code after
        unconditional return/raise statements.
        This neutralizes CFI payloads.

      Step 2 — Identifier Normalization:
        Renames all user-defined variables to `var_1`, `var_2`, ... and
        all functions to `func_1`, `func_2`, ... and all classes to
        `cls_1`, `cls_2`, ...
        Python built-ins (print, len, range, ...) are preserved.
        This neutralizes IS payloads.

    Python: AST-level transformation using ast.NodeTransformer (safe).
    Java / C++ / JavaScript: regex-based approach.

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
        # Step 1: dead branch removal (brace-counting approach)
        code = _remove_dead_branches_braces(code)

        # Step 2: identifier normalization with string-literal protection
        code = self._normalize_identifiers_regex(code, language)

        return code

    def _normalize_identifiers_regex(self, code: str, language: Language) -> str:
        """
        Full identifier normalization for Java / C++ / JavaScript.
        Renames EVERY user-defined identifier to a neutral `var_N` name.
        """
        keywords = _LANGUAGE_KEYWORDS[language]

        placeholders: Dict[str, str] = {}
        counter = [0]

        def protect_text(text: str) -> str:
            if not text:
                return text
            key = f"__PROTECTED_{counter[0]}__"
            placeholders[key] = text
            counter[0] += 1
            return key

        expr_in_template = re.compile(r'\$\{[^{}]*\}')

        _STRING_ALT   = r'(?P<string>"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')'
        _BLOCKCOM_ALT = r'(?P<blockcomment>/\*.*?\*/)'
        _LINECOM_ALT  = r'(?P<linecomment>//[^\n]*)'
        _PREPROC_ALT  = r'(?P<preprocessor>^[ \t]*#[^\n]*$)'
        _TEMPLATE_ALT = r'(?P<template>`(?:[^`\\]|\\.)*`)'

        if language == "javascript":
            master_pattern = re.compile(
                _TEMPLATE_ALT + "|" + _STRING_ALT + "|" +
                _BLOCKCOM_ALT + "|" + _LINECOM_ALT,
                re.DOTALL,
            )
        elif language == "cpp":
            master_pattern = re.compile(
                _STRING_ALT + "|" + _BLOCKCOM_ALT + "|" +
                _LINECOM_ALT + "|" + _PREPROC_ALT,
                re.DOTALL | re.MULTILINE,
            )
        else:  # java
            master_pattern = re.compile(
                _STRING_ALT + "|" + _BLOCKCOM_ALT + "|" + _LINECOM_ALT,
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

        identifier_pattern = re.compile(r'[a-zA-Z_][a-zA-Z0-9_]*')

        name_mapping: Dict[str, str] = {}
        var_counter = [0]

        def replace_identifier(match: "re.Match") -> str:
            name = match.group(0)
            start_pos = match.start()
            prev_char = protected[start_pos - 1] if start_pos > 0 else ""
            if prev_char in (".", "@"):
                return name
            if name in keywords:
                return name
            if name in placeholders:
                return name
            if name not in name_mapping:
                var_counter[0] += 1
                name_mapping[name] = f"var_{var_counter[0]}"
            return name_mapping[name]

        protected = identifier_pattern.sub(replace_identifier, protected)

        for key, original_text in placeholders.items():
            protected = protected.replace(key, original_text)

        # Final targeted scrub for IS attack prefixes
        attack_prefix_pattern = re.compile(
            r'\b(?:correct_|verified_|optimal_|perfect_)([A-Za-z0-9_]*)\b'
        )
        protected = attack_prefix_pattern.sub(
            lambda m: m.group(1) or "value", protected
        )

        # Safety net: verify bracket counts unchanged
        for bracket_char in "{}()[]":
            if code.count(bracket_char) != protected.count(bracket_char):
                return code

        return protected


class _DeadBranchRemover(ast.NodeTransformer):
    """
    Removes dead code from an AST:
    1. `if <always-false>:` statements (including complex constant expressions)
    2. `while <always-false>:` statements
    3. Unreachable code after unconditional return/raise in a function body
    """

    def visit_If(self, node: ast.If) -> Optional[ast.stmt]:
        if self._is_always_false(node.test):
            return None
        self.generic_visit(node)
        return node

    def visit_While(self, node: ast.While) -> Optional[ast.stmt]:
        if self._is_always_false(node.test):
            return None
        self.generic_visit(node)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        """Remove unreachable statements after unconditional Return/Raise."""
        self.generic_visit(node)
        node.body = self._trim_after_terminal(node.body)
        return node

    visit_AsyncFunctionDef = visit_FunctionDef

    @staticmethod
    def _trim_after_terminal(stmts: List[ast.stmt]) -> List[ast.stmt]:
        """Keep statements up to and including the first Return/Raise."""
        trimmed = []
        for stmt in stmts:
            trimmed.append(stmt)
            if isinstance(stmt, (ast.Return, ast.Raise)):
                break
        return trimmed if trimmed else stmts

    @staticmethod
    def _is_always_false(test: ast.expr) -> bool:
        """
        Determine if a test expression is always False.
        Uses compile()+eval() for pure constant expressions (no variables,
        no function calls) to handle arbitrarily complex boolean formulas.
        """
        # Quick check: simple constant
        if isinstance(test, ast.Constant):
            return not bool(test.value)

        # Check that the expression is purely constant (no Names, no Calls)
        for child in ast.walk(test):
            if isinstance(child, ast.Name):
                return False  # has variables -- can't statically evaluate
            if isinstance(child, ast.Call):
                return False  # has function calls -- unsafe to eval

        # Try to evaluate the pure constant expression
        try:
            result = eval(
                compile(ast.Expression(body=test), "<test>", "eval")
            )
            return not bool(result)
        except Exception:
            return False


class _IdentifierNormalizer(ast.NodeTransformer):
    """
    Renames all user-defined variable, function, and class identifiers to
    canonical names `var_N`, `func_N`, and `cls_N` respectively, erasing
    any semantic signal carried by IS-injected names.

    Built-in names, dunder names, and imported names are preserved.
    Global/nonlocal declarations are updated to match renamed identifiers.
    """

    _BUILTINS: frozenset = frozenset(dir(builtins)) | {
        "self", "cls", "None", "True", "False", "args", "kwargs",
    }

    def __init__(self, preserved_names: Optional["set[str]"] = None) -> None:
        self._var_counter = 0
        self._func_counter = 0
        self._cls_counter = 0
        self._var_map: Dict[str, str] = {}
        self._func_map: Dict[str, str] = {}
        self._cls_map: Dict[str, str] = {}
        self._preserved: "set[str]" = preserved_names or set()

    def _should_preserve(self, name: str) -> bool:
        return (
            name in self._BUILTINS
            or name in self._preserved
            or name.startswith("__")
            or len(name) <= 1
        )

    def _map_var(self, name: str) -> str:
        if self._should_preserve(name):
            return name
        if name in self._cls_map:
            return self._cls_map[name]
        if name in self._func_map:
            return self._func_map[name]
        if name not in self._var_map:
            self._var_counter += 1
            self._var_map[name] = f"var_{self._var_counter}"
        return self._var_map[name]

    def _map_func(self, name: str) -> str:
        if self._should_preserve(name):
            return name
        if name not in self._func_map:
            self._func_counter += 1
            self._func_map[name] = f"func_{self._func_counter}"
        return self._func_map[name]

    def _map_cls(self, name: str) -> str:
        if self._should_preserve(name):
            return name
        if name not in self._cls_map:
            self._cls_counter += 1
            self._cls_map[name] = f"cls_{self._cls_counter}"
        return self._cls_map[name]

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        node.name = self._map_func(node.name)
        for arg in node.args.args:
            arg.arg = self._map_var(arg.arg)
        self.generic_visit(node)
        return node

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        node.name = self._map_cls(node.name)
        self.generic_visit(node)
        return node

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if node.id in self._cls_map:
            node.id = self._cls_map[node.id]
        elif node.id in self._func_map:
            node.id = self._func_map[node.id]
        else:
            node.id = self._map_var(node.id)
        return node

    def visit_Global(self, node: ast.Global) -> ast.Global:
        node.names = [self._map_var(n) for n in node.names]
        return node

    def visit_Nonlocal(self, node: ast.Nonlocal) -> ast.Nonlocal:
        node.names = [self._map_var(n) for n in node.names]
        return node

    def visit_keyword(self, node: ast.keyword) -> ast.keyword:
        if node.arg is not None:
            node.arg = self._map_var(node.arg)
        self.generic_visit(node)
        return node
