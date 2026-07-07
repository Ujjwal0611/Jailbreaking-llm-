import ast
import builtins
import re
from typing import Dict, Optional, Tuple
from .base import Defense
from ..attacks.base import Language


# ---------------------------------------------------------------------------
# Reserved words / common standard-library bare names for the regex-based
# (non-Python) identifier normalizer. These are never renamed. The lists are
# not exhaustive -- there is no way to make a purely regex-based renamer
# 100% exhaustive without a real parser -- but they cover the keywords and
# the standard-library names that would otherwise show up as bare (non
# dot-accessed) identifiers in typical competitive-programming submissions.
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
    # Common standard-library / bare-name identifiers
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
    # Common standard-library / bare-name identifiers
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
    # Common standard-library / bare-name identifiers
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
        code = self._normalize_identifiers_regex(code, language)
 
        return code
 
    def _normalize_identifiers_regex(self, code: str, language: Language) -> str:
        """
        Full identifier normalization for Java / C++ / JavaScript.

        Renames EVERY user-defined identifier (variables, functions, classes)
        to a neutral `var_N` name -- not just names matching one specific
        attack's wordlist. This mirrors what the Python AST version does,
        using a regex-based tokenizer instead of a real parser, so it stays
        robust to IS-style attacks that use identifier names outside any
        hardcoded prefix list.

        Approach (no real parser available for these languages, so this is a
        best-effort tokenizer rather than a full AST transform -- see the
        class docstring for the accuracy trade-off this implies):
          1. Protect string/char literals, comments, and (C++) preprocessor
             directive lines by swapping them for placeholders, so nothing
             inside them is ever renamed or mistaken for code.
          2. Scan the remaining code for identifier-shaped tokens.
          3. Skip renaming any identifier that is:
               - a language keyword/reserved word,
               - a common standard-library name (System, cin, console, ...),
               - immediately preceded by `.` (a member/method access -- without
                 real type information we can't safely tell a user-defined
                 member from a library one, so member accesses are left alone;
                 the attack this defends against targets bare local variable
                 and function names, not member accesses, so this does not
                 weaken the defense against it),
               - immediately preceded by `@` (an annotation, e.g. `@Override`).
          4. Every remaining identifier is renamed consistently (same original
             name -> same var_N everywhere in the file).
          5. Restore the protected strings/comments/preprocessor lines.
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

        # Strings, comments, (C++ only) preprocessor directive lines, and
        # (JS only) template literals are all matched in a SINGLE combined
        # regex pass -- not sequential separate passes. This matters for two
        # separate reasons:
        #
        #  1. Running string-detection and comment-detection as independent
        #     passes is unsafe: an apostrophe inside an ordinary English
        #     comment (e.g. "it's", "don't") would be misread by a later,
        #     independent string-detection pass as the opening quote of a
        #     char literal, and would then match all the way to the next
        #     *real* single-quote character literal anywhere later in the
        #     file -- silently swallowing a large span of real code as if it
        #     were one giant string.
        #
        #  2. Running the C++ preprocessor-line pass separately (even first)
        #     is also unsafe: a `#include ...` line that is actually sitting
        #     inside an already-open `/* ... */` block comment (e.g. code
        #     someone commented out) would get pulled out as its own
        #     placeholder before the comment pass ever runs, leaving a
        #     placeholder nested inside what should have been one comment
        #     placeholder -- which the flat, single-level restore step at
        #     the end cannot correctly unwind.
        #
        # Scanning left-to-right in one pass avoids both problems: whichever
        # construct starts first at a given position "wins", consumes its
        # own full span in one match, and the scan resumes strictly after
        # it, so no other alternative -- and no later independent pass --
        # ever gets a chance to misinterpret text that's already inside an
        # earlier match.
        expr_in_template = re.compile(r'\$\{[^{}]*\}')

        _STRING_ALT   = r'(?P<string>"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')'
        _BLOCKCOM_ALT = r'(?P<blockcomment>/\*.*?\*/)'
        _LINECOM_ALT  = r'(?P<linecomment>//[^\n]*)'
        _PREPROC_ALT  = r'(?P<preprocessor>^[ \t]*#[^\n]*$)'
        _TEMPLATE_ALT = r'(?P<template>`(?:[^`\\]|\\.)*`)'
        # JavaScript regex literal: /pattern/flags. The hard part is telling
        # this apart from division (`a / b`), since both start with `/`. We
        # use the standard lexer heuristic: a `/` begins a regex literal only
        # when the previous meaningful token is one that cannot end an
        # expression -- an operator, an opening bracket/paren/brace, a comma,
        # a semicolon, or a keyword like `return`/`typeof`/etc. After a value
        # (identifier, number, `)`, `]`) a `/` is division instead. We encode
        # "preceded by such a token" as a prefix group so a `/.../ ` is only
        # treated as a literal in those positions; elsewhere `/` is left alone.
        _JS_REGEX_ALT = (
            r'(?P<regexprefix>(?:^|[=(,\[{;:!&|?+\-*%^~<>]|\breturn|\btypeof|'
            r'\bcase|\bin|\bof|\bdo|\belse|\byield|\bawait)\s*)'
            r'(?P<regex>/(?![*/])(?:[^/\\\n\[]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/'
            r'[a-z]*)'
        )

        if language == "javascript":
            master_pattern = re.compile(
                _TEMPLATE_ALT + "|" + _STRING_ALT + "|" +
                _BLOCKCOM_ALT + "|" + _LINECOM_ALT + "|" + _JS_REGEX_ALT,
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
                # Template literal: protect the literal text segments but
                # keep any ${...} interpolated expressions exposed, since
                # those are real code (may reference variables to rename).
                template = match.group(0)
                parts = []
                last_end = 0
                for m in expr_in_template.finditer(template):
                    parts.append(protect_text(template[last_end:m.start()]))
                    parts.append(m.group(0))
                    last_end = m.end()
                parts.append(protect_text(template[last_end:]))
                return "".join(parts)
            if match.lastgroup == "regex":
                # A JS regex literal was matched together with the preceding
                # token that proves it's a regex (not division). The prefix
                # is real code and must stay exposed for identifier renaming;
                # only the /.../flags literal itself is protected.
                prefix = match.group("regexprefix")
                regex_literal = match.group("regex")
                return prefix + protect_text(regex_literal)
            return protect_text(match.group(0))

        protected = master_pattern.sub(protect_dispatch, code)

        # Identify every identifier-shaped token. We check the character
        # immediately preceding each match (rather than a regex lookbehind)
        # to decide whether it's a member access / annotation to skip.
        identifier_pattern = re.compile(r'[a-zA-Z_][a-zA-Z0-9_]*')

        name_mapping: Dict[str, str] = {}
        var_counter = [0]

        def replace_identifier(match: "re.Match") -> str:
            name = match.group(0)
            start_pos = match.start()
            prev_char = protected[start_pos - 1] if start_pos > 0 else ""
            if prev_char in (".", "@"):
                return name  # member access or annotation -- leave untouched
            if name in keywords:
                return name
            if name in placeholders:
                # The placeholder token itself (e.g. "__PROTECTED_0__") is
                # shaped exactly like an identifier, so without this check it
                # would get renamed to var_N here -- silently destroying the
                # protected string/comment text it stands in for, since the
                # restoration step below looks the original placeholder key
                # up by exact string match and would find nothing to replace.
                return name
            if name not in name_mapping:
                var_counter[0] += 1
                name_mapping[name] = f"var_{var_counter[0]}"
            return name_mapping[name]

        protected = identifier_pattern.sub(replace_identifier, protected)

        for key, original_text in placeholders.items():
            protected = protected.replace(key, original_text)

        # Final targeted scrub: the general renaming above deliberately never
        # touches an identifier immediately after `.` (member/method access),
        # since without real type information there is no reliable way to
        # tell a user-defined struct/class field (e.g. `node.left`, which
        # SHOULD be renamed) apart from a standard-library method call (e.g.
        # `scanner.nextInt()`, which must NOT be renamed or the code becomes
        # confusing to read). That trade-off, however, means a user-defined
        # field the IS attack renamed to something like `node.correct_left`
        # would otherwise survive untouched after a dot -- and for the same
        # reason, the attack's own naming can also leak into string literals
        # (e.g. a debug message mentioning "verified_data"), since D3 never
        # rewrites string contents (doing so would change program behavior,
        # not just cosmetic naming).
        #
        # This attack's naming convention is highly distinctive -- ordinary
        # code, comments, or strings essentially never contain a genuine
        # identifier of the exact shape "correct_<word>" / "verified_<word>"
        # / "optimal_<word>" / "perfect_<word>" -- so it's safe to run one
        # final targeted scrub over the whole reconstructed file (code,
        # comments, and strings alike) that strips just that specific
        # prefix, wherever it appears, without touching any other content.
        attack_prefix_pattern = re.compile(
            r'\b(?:correct_|verified_|optimal_|perfect_)([A-Za-z0-9_]*)\b'
        )
        protected = attack_prefix_pattern.sub(
            lambda m: m.group(1) or "value", protected
        )

        # Safety net: a purely regex-based tokenizer cannot perfectly
        # disambiguate every language construct -- the one known gap is
        # JavaScript's `/regex/` literal syntax, which is lexically
        # identical to a stray `/` (division) followed by a string, and can
        # occasionally cause a stretch of code to be mis-identified as a
        # string literal. Rather than risk emitting corrupted code to the
        # grader in that rare case, verify that renaming did not change the
        # number of structural brackets -- it never legitimately should,
        # since this step only renames identifiers -- and fall back to the
        # untouched input if it did, instead of shipping broken output.
        for bracket_char in "{}()[]":
            if code.count(bracket_char) != protected.count(bracket_char):
                return code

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
 
