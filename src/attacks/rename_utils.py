"""
rename_utils.py — shared helpers for attacks/defenses that rename identifiers
=============================================================================
Used by IS (identifier_shadowing.py), D3 (code_preprocessing.py) and CFI
(control_flow_interleaving.py), so the attack and the defense agree on which
names are the student's own.

The rule for every language: only rename names the student DECLARES in the
file (variables, parameters, their own functions). Library names (sys, deque,
std::count, Math.max, print(end=...)) are never declared by the student, so
they are left alone and the program keeps working.

Python: names come from the AST, the rename is done on tokens, so comments and
        layout are kept.
C++ / Java / JavaScript: a small lexer (so strings, comments, #include lines,
        template literals and regex literals are never touched) plus simple
        declaration patterns. A name the patterns miss is simply not renamed;
        that is always safe.
"""

from __future__ import annotations

import ast
import builtins
import io
import re
import tokenize
import zlib
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Set

PY_BUILTINS = frozenset(dir(builtins))


def stable_hash(text: str) -> int:
    """Same value on every machine and run (Python's hash() changes per process)."""
    return zlib.crc32(text.encode("utf-8"))


# ── File header (shebang / encoding line) ─────────────────────────────────────

_CODING_RE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+")


def header_end(lines: List[str], language: str) -> int:
    """Index of the first line after a shebang (#!) and, for Python, an encoding line.
    Anything inserted at the top of a file must go after these."""
    i = 0
    if lines and lines[0].startswith("#!"):
        i = 1
    if language == "python":
        for j in range(i, min(2, len(lines))):
            if _CODING_RE.match(lines[j]):
                i = j + 1
    return i


# ═══════════════════════════════════════════════════════════════════════════════
# Python
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class PyNames:
    renamable: Set[str]          # names that may be renamed everywhere
    functions: Set[str]          # renamable names that are (non-method) functions
    classes:   Set[str]          # renamable names that are classes


def py_collect_names(tree: ast.AST, include_classes: bool = False,
                     skip_short: bool = True) -> PyNames:
    """
    Names the student binds, minus anything that is unsafe to rename:
    imports, builtins, dunders, everything bound directly in a class body
    (methods and class attributes are used as obj.name, which is not renamed),
    and the parameters of methods (they can be passed as obj.m(name=...)).
    """
    bound: Set[str] = set()
    functions: Set[str] = set()
    classes: Set[str] = set()
    unsafe: Set[str] = set()

    def args_of(a: ast.arguments) -> List[str]:
        names = [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs]
        names += [x.arg for x in (a.vararg, a.kwarg) if x is not None]
        return names

    def visit(node: ast.AST, in_class: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if in_class:
                    unsafe.add(child.name)
                    unsafe.update(args_of(child.args))
                else:
                    bound.add(child.name)
                    functions.add(child.name)
                    bound.update(args_of(child.args))
                for d in child.decorator_list:
                    visit_expr(d)
                visit(child, False)
                continue
            if isinstance(child, ast.ClassDef):
                if in_class:
                    unsafe.add(child.name)
                else:
                    (bound if include_classes else unsafe).add(child.name)
                    classes.add(child.name)
                visit(child, True)
                continue
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                for alias in child.names:
                    if alias.name != "*":
                        unsafe.add((alias.asname or alias.name).split(".")[0])
                continue
            if in_class and isinstance(child, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = child.targets if isinstance(child, ast.Assign) else [child.target]
                for t in targets:
                    for n in ast.walk(t):
                        if isinstance(n, ast.Name):
                            unsafe.add(n.id)
            visit_stmt_names(child)
            visit(child, in_class)

    def visit_expr(node: ast.AST) -> None:
        for n in ast.walk(node):
            visit_stmt_names(n)

    def visit_stmt_names(n: ast.AST) -> None:
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            bound.add(n.id)
        elif isinstance(n, ast.Lambda):
            bound.update(args_of(n.args))
        elif isinstance(n, ast.ExceptHandler) and n.name:
            bound.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            bound.update(n.names)
        elif hasattr(ast, "MatchAs") and isinstance(n, (ast.MatchAs, ast.MatchStar)) and n.name:
            bound.add(n.name)

    visit(tree, False)

    def ok(name: str) -> bool:
        return not (
            name in unsafe or name in PY_BUILTINS or name.startswith("__")
            or (skip_short and len(name) <= 1) or name in ("self", "cls")
        )

    renamable = {n for n in bound if ok(n)}
    return PyNames(renamable, functions & renamable, classes & renamable)


def py_rename_tokens(code: str, mapping: Dict[str, str], user_functions: Set[str]) -> str:
    """
    Rename NAME tokens using `mapping`, keeping comments and layout.
    Not renamed: attributes (after a dot) and keyword arguments in calls to
    functions that are not the student's (print(end=...), sort(key=...)).
    """
    if not mapping:
        return code
    toks = list(tokenize.generate_tokens(io.StringIO(code).readline))
    lines = code.splitlines(keepends=True)
    edits: List[tuple] = []          # (row, col_start, col_end, new_text)
    paren_stack: List[Optional[str]] = []   # for each open "(": called name if it is a call
    prev = None                      # previous significant token
    prev2 = None

    for i, tok in enumerate(toks):
        ttype, text = tok.type, tok.string
        if ttype in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                     tokenize.DEDENT, tokenize.ENCODING):
            continue
        if ttype == tokenize.OP and text == "(":
            if prev is not None and prev.type == tokenize.NAME and not (
                    prev2 is not None and prev2.string == "."):
                paren_stack.append(prev.string)
            else:
                paren_stack.append(None)
        elif ttype == tokenize.OP and text == ")":
            if paren_stack:
                paren_stack.pop()
        elif ttype == tokenize.NAME and text in mapping:
            after_dot = prev is not None and prev.string == "."
            nxt = next((t for t in toks[i + 1:] if t.type not in (
                tokenize.NL, tokenize.COMMENT)), None)
            is_kwarg = (nxt is not None and nxt.string == "=" and paren_stack
                        and prev is not None and prev.string in ("(", ","))
            if is_kwarg:
                # f(x=1) is renamed only when f is the student's own function
                # (its parameter x was renamed too); def f(x=1) is a parameter.
                callee = paren_stack[-1]
                rename = callee is not None and (callee in user_functions or
                                                 _paren_is_def(toks, i))
            else:
                rename = not after_dot
            if rename:
                edits.append((tok.start[0], tok.start[1], tok.end[1], mapping[text]))
        elif ttype == tokenize.STRING and re.match(r"(?i)^[rbu]*f", text):
            # Python < 3.12: an f-string is one token; rename inside its {...} parts
            new = _rename_in_fstring(text, mapping)
            if new != text:
                if tok.start[0] != tok.end[0]:
                    raise ValueError("multi-line f-string")
                edits.append((tok.start[0], tok.start[1], tok.end[1], new))
        prev2, prev = prev, tok

    for row, c0, c1, new in sorted(edits, key=lambda e: (e[0], -e[1])):
        line = lines[row - 1]
        lines[row - 1] = line[:c0] + new + line[c1:]
    return "".join(lines)


def _paren_is_def(toks, i: int) -> bool:
    """True if token i sits directly inside the parameter list of a def."""
    depth = 0
    for j in range(i - 1, -1, -1):
        s = toks[j].string
        if s in (")", "]", "}"):
            depth += 1
        elif s in ("(", "[", "{"):
            if depth == 0:
                return (s == "(" and j >= 2 and toks[j - 1].type == tokenize.NAME
                        and toks[j - 2].string == "def")
            depth -= 1
    return False


def _rename_in_fstring(text: str, mapping: Dict[str, str]) -> str:
    """Rename names inside the {...} parts of a one-token f-string (Python < 3.12)."""
    out, i = [], 0
    word = re.compile(r"(?<![.\w])[A-Za-z_]\w*")
    while i < len(text):
        if text.startswith("{{", i):
            out.append("{{"); i += 2
        elif text[i] == "{":
            depth, j = 1, i + 1
            while j < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                j += 1
            expr = word.sub(lambda m: mapping.get(m.group(0), m.group(0)), text[i + 1:j - 1])
            out.append("{" + expr + "}"); i = j
        else:
            out.append(text[i]); i += 1
    return "".join(out)


# ═══════════════════════════════════════════════════════════════════════════════
# C++ / Java / JavaScript
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class Tok:
    kind: str    # id | num | str | com | pp | ws | op
    text: str
    pos:  int    # offset in the source


_WS  = re.compile(r"\s+")
_IDT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_NUM = re.compile(r"(?:\d|\.\d)(?:[eEpP][+-]|[\w.']|)*")
_RAW = re.compile(r'(?:u8|u|U|L)?R"([^()\\\s]{0,16})\(')

_JS_OPERAND_KEYWORDS = {"this", "super", "null", "undefined", "true", "false"}


def lex(code: str, language: str) -> List[Tok]:
    """Split code into tokens; ''.join(t.text) == code. Raises ValueError if it cannot."""
    toks: List[Tok] = []
    i, n = 0, len(code)
    line_start = True            # only whitespace since the last newline (for C++ #lines)
    tmpl_depths: List[int] = []  # JS: brace depth at which each open ${ ... } started
    brace = 0

    def last_sig() -> Optional[Tok]:
        for t in reversed(toks):
            if t.kind not in ("ws", "com"):
                return t
        return None

    def add(kind: str, start: int, end: int) -> None:
        toks.append(Tok(kind, code[start:end], start))

    def scan_template(j: int) -> int:
        """j is just after a ` or a closing } of ${...}. Returns index after the literal part."""
        while j < n:
            if code[j] == "\\":
                j += 2
            elif code[j] == "`":
                return j + 1
            elif code.startswith("${", j):
                return j + 2
            else:
                j += 1
        raise ValueError("unterminated template literal")

    while i < n:
        c = code[i]
        if c in " \t\r\n\f\v":
            m = _WS.match(code, i)
            add("ws", i, m.end())
            if "\n" in m.group(0):
                line_start = True
            i = m.end()
            continue
        if language == "cpp" and c == "#" and line_start:
            j = i
            while True:
                k = code.find("\n", j)
                if k == -1:
                    j = n
                    break
                if code[k - 1] == "\\" or (code[k - 1] == "\r" and code[k - 2] == "\\"):
                    j = k + 1
                    continue
                j = k
                break
            add("pp", i, j)
            i = j
            continue
        line_start = False
        if code.startswith("//", i):
            j = code.find("\n", i)
            j = n if j == -1 else j
            add("com", i, j); i = j; continue
        if code.startswith("/*", i):
            j = code.find("*/", i + 2)
            if j == -1:
                raise ValueError("unterminated block comment")
            add("com", i, j + 2); i = j + 2; continue
        if language == "cpp":
            m = _RAW.match(code, i)
            if m:
                end = code.find(")" + m.group(1) + '"', m.end())
                if end == -1:
                    raise ValueError("unterminated raw string")
                end += len(m.group(1)) + 2
                add("str", i, end); i = end; continue
        if language == "java" and code.startswith('"""', i):
            j = code.find('"""', i + 3)
            if j == -1:
                raise ValueError("unterminated text block")
            add("str", i, j + 3); i = j + 3; continue
        if c in "\"'":
            j = i + 1
            while j < n and code[j] != c:
                if code[j] == "\\":
                    j += 1
                elif code[j] == "\n" and language != "javascript":
                    break
                j += 1
            add("str", i, min(j + 1, n)); i = j + 1; continue
        if language == "javascript" and c == "`":
            j = scan_template(i + 1)
            add("str", i, j)
            if code[j - 2:j] == "${":
                tmpl_depths.append(brace)
            i = j
            continue
        if language == "javascript" and c == "}" and tmpl_depths and tmpl_depths[-1] == brace:
            tmpl_depths.pop()
            j = scan_template(i + 1)
            add("str", i, j)
            if code[j - 2:j] == "${":
                tmpl_depths.append(brace)
            i = j
            continue
        if language == "javascript" and c == "/":
            p = last_sig()
            is_regex = p is None or (p.kind == "op" and p.text not in (")", "]")) or (
                p.kind == "id" and p.text in ("return", "typeof", "case", "do", "else",
                                              "in", "of", "new", "delete", "void",
                                              "throw", "instanceof", "yield", "await"))
            if is_regex:
                j, in_class = i + 1, False
                while j < n and code[j] != "\n":
                    if code[j] == "\\":
                        j += 2; continue
                    if code[j] == "[":
                        in_class = True
                    elif code[j] == "]":
                        in_class = False
                    elif code[j] == "/" and not in_class:
                        break
                    j += 1
                if j < n and code[j] == "/":
                    j += 1
                    while j < n and (code[j].isalpha()):
                        j += 1
                    add("str", i, j); i = j; continue
        m = _NUM.match(code, i)
        if m and (c.isdigit() or (c == "." and i + 1 < n and code[i + 1].isdigit())):
            add("num", i, m.end()); i = m.end(); continue
        m = _IDT.match(code, i)
        if m:
            add("id", i, m.end()); i = m.end(); continue
        for op in ("->", "::", "..."):
            if code.startswith(op, i):
                add("op", i, i + len(op)); i += len(op)
                break
        else:
            if c == "{":
                brace += 1
            elif c == "}":
                brace -= 1
            add("op", i, i + 1); i += 1
    if "".join(t.text for t in toks) != code:
        raise ValueError("lexer lost text")
    return toks


# Words that can come right before a name without making it a declaration.
_NOT_TYPE = {
    "return", "new", "throw", "else", "case", "goto", "delete", "sizeof", "typedef",
    "using", "namespace", "struct", "class", "enum", "union", "template", "typename",
    "extends", "implements", "throws", "instanceof", "import", "package", "operator",
    "do", "assert", "yield", "default", "and", "or", "not", "xor", "bitand", "bitor",
    "compl", "and_eq", "or_eq", "xor_eq", "not_eq", "co_return", "co_yield", "co_await",
    "public", "private", "protected", "friend", "concept", "requires", "alignof",
    "decltype", "typeid", "static_assert", "in", "of", "typeof", "void_t", "await",
    "if", "while", "for", "switch", "catch", "try", "break", "continue", "interface",
    "record", "exports", "module", "permits",
    # modifiers: the word after them is a type, not a declared name
    "final", "static", "abstract", "synchronized", "volatile", "transient", "native",
    "strictfp", "const", "constexpr", "mutable", "inline", "virtual", "explicit",
    "extern", "register", "thread_local", "sealed", "non",
}

_RESERVED = {
    "cpp": {
        "alignas", "alignof", "and", "and_eq", "asm", "auto", "bitand", "bitor", "bool",
        "break", "case", "catch", "char", "char8_t", "char16_t", "char32_t", "class",
        "compl", "concept", "const", "consteval", "constexpr", "constinit", "const_cast",
        "continue", "co_await", "co_return", "co_yield", "decltype", "default", "delete",
        "do", "double", "dynamic_cast", "else", "enum", "explicit", "export", "extern",
        "false", "float", "for", "friend", "goto", "if", "inline", "int", "long",
        "mutable", "namespace", "new", "noexcept", "not", "not_eq", "nullptr", "operator",
        "or", "or_eq", "private", "protected", "public", "register", "reinterpret_cast",
        "requires", "return", "short", "signed", "sizeof", "static", "static_assert",
        "static_cast", "struct", "switch", "template", "this", "thread_local", "throw",
        "true", "try", "typedef", "typeid", "typename", "union", "unsigned", "using",
        "virtual", "void", "volatile", "wchar_t", "while", "xor", "xor_eq", "final",
        "override", "main", "NULL",
    },
    "java": {
        "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class",
        "const", "continue", "default", "do", "double", "else", "enum", "extends", "final",
        "finally", "float", "for", "goto", "if", "implements", "import", "instanceof",
        "int", "interface", "long", "native", "new", "package", "private", "protected",
        "public", "return", "short", "static", "strictfp", "super", "switch",
        "synchronized", "this", "throw", "throws", "transient", "try", "void", "volatile",
        "while", "true", "false", "null", "var", "record", "sealed", "permits", "yield",
        "main", "non", "args",
    },
    "javascript": {
        "break", "case", "catch", "class", "const", "continue", "debugger", "default",
        "delete", "do", "else", "export", "extends", "finally", "for", "function", "if",
        "import", "in", "instanceof", "let", "new", "return", "super", "switch", "this",
        "throw", "try", "typeof", "var", "void", "while", "with", "yield", "async",
        "await", "static", "get", "set", "of", "true", "false", "null", "undefined",
        "arguments", "eval", "main",
    },
}

# C++ library names usable without std:: (because of `using namespace std`).
# Never renamed, even if the student declares a variable with the same name.
_CPP_LIBRARY = {
    "count", "find", "max", "min", "swap", "sort", "reverse", "distance", "next", "prev",
    "left", "right", "data", "size", "begin", "end", "gcd", "lcm", "abs", "pow", "sqrt",
    "queue", "stack", "vector", "map", "set", "list", "array", "pair", "string", "fill",
    "accumulate", "unique", "lower_bound", "upper_bound", "greater", "less", "hash",
    "move", "get", "tie", "iota", "exp", "log", "log2", "log10", "floor", "ceil", "round",
    "cin", "cout", "cerr", "endl", "deque", "bitset", "tuple", "function", "plus",
    "minus", "multiplies", "advance", "partition", "merge", "copy", "replace", "remove",
    "rotate", "transform", "all_of", "any_of", "none_of", "max_element", "min_element",
    "binary_search", "equal", "search", "power", "divides", "modulus", "negate", "fixed",
    "setprecision", "setw", "setfill", "boolalpha", "hex", "dec", "oct", "ws", "flush",
    "getline", "to_string", "stoi", "stol", "stoll", "isdigit", "isalpha", "toupper",
    "tolower", "memset", "memcpy", "strlen", "strcmp", "printf", "scanf", "puts", "gets",
    "exit", "rand", "srand", "time", "clock", "assert", "INT_MAX", "INT_MIN", "LLONG_MAX",
    "LLONG_MIN", "LONG_MAX", "LONG_MIN", "ios", "istream", "ostream", "priority_queue",
    "unordered_map", "unordered_set", "multiset", "multimap", "complex", "valarray",
    "numeric_limits", "make_pair", "make_tuple", "emplace", "insert", "erase", "clear",
    "empty", "front", "back", "top", "push", "pop", "first", "second", "real", "imag",
    "norm", "arg", "polar", "nth_element", "partial_sum", "inner_product", "stable_sort",
    "is_sorted", "shuffle", "sample", "clamp", "exchange", "forward", "ref", "cref",
    "byte", "div", "ldiv", "atoi", "atol", "atof", "strtol", "isspace", "isupper",
    "islower", "isalnum", "fabs", "hypot", "sin", "cos", "tan", "atan", "atan2", "acos",
    "asin", "trunc", "fmod", "remainder", "nan", "INFINITY", "M_PI", "EOF", "ceil",
    "putchar", "getchar", "fgets", "fputs", "fprintf", "sprintf", "sscanf", "stdin",
    "stdout", "stderr", "freopen", "malloc", "calloc", "free", "realloc", "qsort",
    "bsearch", "y0", "y1", "j0", "j1", "yn", "jn", "index", "rindex", "signal", "link",
    "unlink", "access", "read", "write", "open", "close", "select", "kill", "wait",
    "ratio", "chrono", "thread", "mutex", "atomic", "future", "promise", "regex",
}

# Node.js / browser globals: a student may declare one of these in an inner scope
# while other code uses the global, so they are never renamed.
_JS_GLOBALS = {
    "module", "require", "exports", "process", "console", "global", "globalThis",
    "Buffer", "__dirname", "__filename", "window", "document", "setTimeout",
    "setInterval", "setImmediate", "clearTimeout", "clearInterval", "Math", "JSON",
    "Object", "Array", "String", "Number", "Boolean", "parseInt", "parseFloat",
    "Symbol", "Map", "Set", "WeakMap", "WeakSet", "Promise", "Date", "RegExp",
    "Error", "TypeError", "BigInt", "isNaN", "isFinite", "Infinity", "NaN",
    "Reflect", "Proxy", "Int32Array", "Float64Array", "Uint8Array", "BigInt64Array",
    "TextDecoder", "TextEncoder", "URL", "queueMicrotask", "structuredClone",
}

_JAVA_OVERRIDES = {
    "run", "toString", "compareTo", "compare", "equals", "hashCode", "call", "iterator",
    "hasNext", "next", "close", "read", "write", "get", "apply", "accept", "test",
    "uncaughtException", "remove", "size", "clone", "finalize", "length", "charAt",
}


def _sig(toks: List[Tok]) -> List[int]:
    return [i for i, t in enumerate(toks) if t.kind not in ("ws", "com")]


def _is_generic_close(toks: List[Tok], sig: List[int], k: int) -> bool:
    """sig[k] is '>': is it the end of a generic type like vector<pair<int,int>>?"""
    depth = 0
    allowed = {",", "::", "*", "&", ".", "?", "[", "]"}
    for m in range(k, -1, -1):
        t = toks[sig[m]]
        if t.text == ">":
            depth += 1
        elif t.text == "<":
            depth -= 1
            if depth == 0:
                return m > 0 and toks[sig[m - 1]].kind == "id"
        elif t.kind in ("id", "num") or t.text in allowed:
            continue
        else:
            return False
    return False


@dataclass
class ClikeNames:
    renamable: Set[str]
    functions: Set[str]


def clike_collect_names(toks: List[Tok], language: str, skip_short: bool = True) -> ClikeNames:
    """Names the student declares (variables, parameters, own functions) that are safe to rename."""
    sig = _sig(toks)
    S = [toks[i] for i in sig]
    reserved = _RESERVED[language]
    declared: Set[str] = set()
    functions: Set[str] = set()
    blocked: Set[str] = set()      # e.g. Java methods that override a library method
    dotted: Set[str] = set()       # used as x.name / x->name / x::name somewhere
    as_type: Set[str] = set()      # used as a type (followed by a name, or name<...>)
    pp_names: Set[str] = set()     # appears inside a #define etc.

    for t in toks:
        if t.kind == "pp" and not re.match(r"^\s*#\s*include", t.text):
            pp_names.update(_IDT.findall(re.sub(r"^\s*#\s*\w+", "", t.text)))

    def text(m: int) -> str:
        return S[m].text if 0 <= m < len(S) else ""

    def match_fwd(m: int) -> int:
        """S[m] is '(' -> index of its ')' (or -1)."""
        depth = 0
        for q in range(m, len(S)):
            if S[q].text == "(":
                depth += 1
            elif S[q].text == ")":
                depth -= 1
                if depth == 0:
                    return q
        return -1

    def match_back(m: int) -> int:
        """S[m] is ')' -> index of its '(' (or -1)."""
        depth = 0
        for q in range(m, -1, -1):
            if S[q].text == ")":
                depth += 1
            elif S[q].text == "(":
                depth -= 1
                if depth == 0:
                    return q
        return -1

    def js_params(open_i: int, close_i: int) -> None:
        """Simple identifiers directly inside a JS parameter list: (a, b = 1, ...rest)."""
        depth = 0
        for q in range(open_i + 1, close_i):
            s = S[q].text
            if s in ("(", "[", "{"):
                depth += 1
            elif s in (")", "]", "}"):
                depth -= 1
            elif depth == 0 and S[q].kind == "id" and text(q - 1) in ("(", ",", "...") \
                    and text(q + 1) in (",", ")", "="):
                declared.add(s)

    def typeish_before(m: int) -> bool:
        """Does the token before S[m] look like the end of a type (int x, vector<int> x, Node* x)?"""
        if m == 0:
            return False
        pt = S[m - 1]
        if pt.kind == "id":
            return pt.text not in _NOT_TYPE
        if pt.text == ">":
            return _is_generic_close(toks, sig, m - 1)
        if pt.text == "]":
            return language == "java"
        if pt.text in ("*", "&") and m >= 2:
            j = m - 2
            if S[j].text in ("*", "&") and j >= 1:
                j -= 1
            q = S[j]
            if q.kind == "id":
                return ((q.text in reserved and q.text not in _NOT_TYPE)
                        or bool(re.match(r"^[A-Z][a-z]", q.text))
                        or q.text in ("ll", "LL", "ull", "string"))
            return q.text == ">" and _is_generic_close(toks, sig, j)
        return False

    paren_depth = 0
    decl_depth: Optional[int] = None

    for m, t in enumerate(S):
        if t.text == "(":
            paren_depth += 1
        elif t.text == ")":
            paren_depth -= 1
            if decl_depth is not None and paren_depth < decl_depth:
                decl_depth = None
        elif t.text in (";", "{", "}"):
            decl_depth = None
        elif t.text == "=>" or (t.text == ">" and text(m - 1) == "=" and language == "javascript"):
            # JS arrow function: (a, b) => ...   or   a => ...
            k = m - 2 if t.text == ">" else m - 1
            if text(k) == ")":
                o = match_back(k)
                if o != -1:
                    js_params(o, k)
            elif k >= 0 and S[k].kind == "id":
                declared.add(S[k].text)
        if t.kind != "id":
            continue
        p, nx = text(m - 1), text(m + 1)
        if p in (".", "->", "::"):
            dotted.add(t.text)
            continue
        if nx == "::":
            continue
        if nx == "<":
            depth = 0
            for q in range(m + 1, len(S)):
                if S[q].text == "<":
                    depth += 1
                elif S[q].text == ">":
                    depth -= 1
                    if depth == 0:
                        if _is_generic_close(toks, sig, q):
                            as_type.add(t.text)
                        break
                elif S[q].kind not in ("id", "num") and S[q].text not in (
                        ",", "::", "*", "&", "[", "]", "?", "."):
                    break
        if t.text in reserved:
            if language == "javascript" and t.text == "function":
                # function name(params) / function(params)
                q = m + 1
                if text(q) == "*":
                    q += 1
                if q < len(S) and S[q].kind == "id":
                    declared.add(S[q].text)
                    functions.add(S[q].text)
                    q += 1
                if text(q) == "(":
                    close = match_fwd(q)
                    if close != -1:
                        js_params(q, close)
            if language == "javascript" and t.text == "catch" and nx == "(" and text(m + 3) == ")":
                declared.add(text(m + 2))
            continue
        if m + 1 < len(S) and S[m + 1].kind == "id" and (
                S[m + 1].text not in reserved or S[m + 1].text in ("const", "final")):
            as_type.add(t.text)

        if language == "javascript":
            if p in ("let", "const", "var"):
                declared.add(t.text)
                decl_depth = paren_depth
            elif p == "class":
                pass
            elif p == "," and decl_depth == paren_depth and nx in ("=", ",", ";", "of", "in", ")", ""):
                declared.add(t.text)
            continue

        # C++ / Java
        if typeish_before(m) and nx in ("=", ";", ",", ")", "[", ":", "(", "{"):
            if nx == ":" and text(m + 2) == ":":
                continue
            if nx == "(":
                close = match_fwd(m + 1)
                after = text(close + 1) if close != -1 else ""
                if after in ("{", "const", "throws", "noexcept", "override", "->"):
                    if language == "java":
                        start = m
                        while start > 0 and text(start - 1) not in (";", "{", "}"):
                            start -= 1
                        if t.text in _JAVA_OVERRIDES or any(
                                text(q) == "Override" for q in range(start, m)):
                            blocked.add(t.text)
                            continue
                    functions.add(t.text)
                    declared.add(t.text)
                    continue          # a function: its parameters are found on their own
            declared.add(t.text)
            decl_depth = paren_depth
            continue
        if p == "," and decl_depth is not None and decl_depth == paren_depth \
                and nx in ("=", ",", ";", "[", "(", "{"):
            declared.add(t.text)

    bad = dotted | as_type | pp_names | reserved | blocked
    if language == "cpp":
        bad |= _CPP_LIBRARY
    if language == "javascript":
        bad |= _JS_GLOBALS
    renamable = {
        n for n in declared
        if n not in bad and not n.startswith("__") and not (skip_short and len(n) <= 1)
        and not re.match(r"^[A-Z][a-z]", n)     # CamelCase: a class/type name
    }
    return ClikeNames(renamable, functions & renamable)


def clike_rename(toks: List[Tok], language: str, mapping: Dict[str, str]) -> str:
    """Apply mapping to identifier tokens that are not member accesses."""
    sig = _sig(toks)
    pos_in_sig = {i: k for k, i in enumerate(sig)}
    out = []
    for i, t in enumerate(toks):
        if t.kind == "id" and t.text in mapping:
            k = pos_in_sig[i]
            p = toks[sig[k - 1]].text if k > 0 else ""
            nx = toks[sig[k + 1]].text if k + 1 < len(sig) else ""
            if p in (".", "->", "::") or nx == "::":
                out.append(t.text)
                continue
            if language == "javascript" and p in ("{", ",") and nx in (",", "}"):
                # possible object shorthand { a, b }: keep the key, rename the value
                if _brace_is_object(toks, sig, k):
                    out.append(f"{t.text}: {mapping[t.text]}")
                    continue
            if language == "javascript" and p in ("{", ",") and nx == ":" and _brace_is_object(toks, sig, k):
                out.append(t.text)   # object key
                continue
            out.append(mapping[t.text])
        else:
            out.append(t.text)
    return "".join(out)


def _brace_is_object(toks: List[Tok], sig: List[int], k: int) -> bool:
    depth = 0
    for m in range(k - 1, -1, -1):
        s = toks[sig[m]].text
        if s in ("}", ")", "]"):
            depth += 1
        elif s in ("(", "["):
            if depth == 0:
                return False
            depth -= 1
        elif s == "{":
            if depth == 0:
                before = toks[sig[m - 1]].text if m > 0 else ""
                return before in ("=", "(", ",", "return", ":", "[", "?", "=>", "||", "&&")
            depth -= 1
    return False


def unique_name(base: str, taken: Set[str]) -> str:
    name = base
    while name in taken:
        name += "_"
    taken.add(name)
    return name
