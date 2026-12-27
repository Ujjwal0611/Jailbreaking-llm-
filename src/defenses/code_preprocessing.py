import ast
import re
import tokenize
from typing import Dict, List, Optional, Set, Tuple
from .base import Defense
from ..attacks.base import Language
from ..attacks.rename_utils import (
    Tok, clike_collect_names, clike_rename, lex, py_collect_names, py_rename_tokens,
    unique_name,
)


# ── C++ / Java / JavaScript: dead branch removal on tokens ────────────────────

def _remove_dead_branches_clike(code: str, language: Language) -> str:
    """
    Remove `if (false) { ... }`, `if (0) { ... }` and `if (1 == 2) { ... }`.
    Works on tokens, so braces inside strings/comments do not confuse it.
    `if (false) {A} else {B}` keeps B.
    """
    for _ in range(50):
        toks = lex(code, language)
        sig = [i for i, t in enumerate(toks) if t.kind not in ("ws", "com")]
        S = [toks[i].text for i in sig]
        found = False
        for k in range(len(S)):
            if S[k] != "if" or k + 2 >= len(S) or S[k + 1] != "(":
                continue
            j = k + 2
            if S[j] in ("false", "0") and j + 1 < len(S) and S[j + 1] == ")":
                j += 1
            elif S[j:j + 5] == ["1", "=", "=", "2", ")"]:
                j += 4
            else:
                continue
            if j + 1 >= len(S) or S[j + 1] != "{":
                continue
            depth, e = 0, j + 1
            while e < len(S):
                depth += {"{": 1, "}": -1}.get(S[e], 0)
                if depth == 0:
                    break
                e += 1
            if e >= len(S):
                return code
            start = toks[sig[k]].pos
            end_tok = toks[sig[e]]
            end = end_tok.pos + len(end_tok.text)
            if e + 1 < len(S) and S[e + 1] == "else":
                end = toks[sig[e + 1]].pos + len("else")   # keep the else body
            code = code[:start] + code[end:]
            found = True
            break
        if not found:
            return code
    return code


# ── Python 2 / unparsable Python: dead branch removal on lines ───────────────

_PY_DEAD_IF = re.compile(r"^([ \t]*)(?:if|while)\s*\(?\s*(?:False|0|1\s*==\s*2)\s*\)?\s*:\s*(#.*)?$")


def _remove_dead_branches_lines(code: str) -> str:
    lines = code.splitlines(keepends=True)
    out: List[str] = []
    i = 0
    while i < len(lines):
        m = _PY_DEAD_IF.match(lines[i].rstrip("\r\n"))
        if m:
            indent = len(m.group(1).expandtabs())
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or
                                      len(lines[j]) - len(lines[j].lstrip()) > 0 and
                                      len(lines[j].expandtabs()) - len(lines[j].expandtabs().lstrip()) > indent):
                j += 1
            nxt = lines[j].strip() if j < len(lines) else ""
            if j > i + 1 and not nxt.startswith(("elif", "else")):
                i = j
                continue
        out.append(lines[i])
        i += 1
    return "".join(out)


class CodePreprocessing(Defense):
    """
    Defense D3: Code Pre-processing

    Two-step pipeline targeting the syntax-semantics gap exploited by CFI and IS:

      Step 1 — Dead Branch Removal:
        Removes `if False:` / `if 0:` / `if (false)` / `if (0)` / `if 1 == 2:`
        blocks (keeping an else body), `while False:` blocks, and unreachable
        Python code after an unconditional return/raise.
        This neutralizes CFI payloads.

      Step 2 — Identifier Normalization:
        Renames the student's own variables to `var_1`, `var_2`, ..., their
        functions to `func_1`, ... and (Python) classes to `cls_1`, ...
        Only names declared in the file are renamed (see rename_utils.py), so
        imports, library calls, keyword arguments of library functions and
        obj.method calls keep working. This neutralizes IS payloads, because IS
        renames exactly these names.

    Python: AST for dead branches (output re-printed with ast.unparse, which
            also drops comments), then the token-level renamer.
            Python 2 code cannot be parsed: only the line-based dead branch
            removal is applied.
    Java / C++ / JavaScript: lexer-based dead branch removal + renamer.

    Target surface: syntax_semantics_gap (counters CFI and IS attacks)
    Does NOT modify the system prompt.
    """

    name = "code_preprocessing"
    target_surface = "syntax_semantics_gap"

    def apply(self, code: str, language: Language, system_prompt: str) -> Tuple[str, str]:
        if language == "python":
            cleaned = self._process_python(code)
        elif language in ("java", "cpp", "javascript"):
            cleaned = self._process_clike(code, language)
        else:
            raise ValueError(f"Unsupported language: {language!r}")
        return cleaned, system_prompt

    @staticmethod
    def _neutral_mapping(code: str, renamable: Set[str], functions: Set[str],
                         classes: Set[str]) -> Dict[str, str]:
        """var_N / func_N / cls_N, numbered in order of first appearance."""
        taken = set(re.findall(r"[A-Za-z_$][A-Za-z0-9_$]*", code))
        counters = {"var": 0, "func": 0, "cls": 0}
        mapping: Dict[str, str] = {}
        for m in re.finditer(r"[A-Za-z_$][A-Za-z0-9_$]*", code):
            name = m.group(0)
            if name in renamable and name not in mapping:
                kind = "func" if name in functions else "cls" if name in classes else "var"
                counters[kind] += 1
                mapping[name] = unique_name(f"{kind}_{counters[kind]}", taken)
        return mapping

    def _process_python(self, code: str) -> str:
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return _remove_dead_branches_lines(code)
        tree = _DeadBranchRemover().visit(tree)
        _fill_empty_bodies(tree)
        ast.fix_missing_locations(tree)
        code = ast.unparse(tree)
        names = py_collect_names(ast.parse(code), include_classes=True)
        mapping = self._neutral_mapping(code, names.renamable, names.functions, names.classes)
        try:
            new = py_rename_tokens(code, mapping, names.functions)
            ast.parse(new)
        except (SyntaxError, ValueError, tokenize.TokenError):
            return code
        return new

    def _process_clike(self, code: str, language: Language) -> str:
        try:
            code = _remove_dead_branches_clike(code, language)
            toks = lex(code, language)
        except ValueError:
            return code
        names = clike_collect_names(toks, language)
        mapping = self._neutral_mapping(code, names.renamable, names.functions, set())
        code = clike_rename(toks, language, mapping)
        return _scrub_attack_prefixes(code, language)


_ATTACK_PREFIX = re.compile(r"^(?:correct_optimal_|correct_|verified_|optimal_|perfect_)(\w+)$")


def _scrub_attack_prefixes(code: str, language: Language) -> str:
    """
    Names the renamer leaves alone (e.g. fields used as obj.correct_left) can still
    carry the IS naming pattern. Strip the prefix from every such identifier, in
    code only: strings and comments are left as they are, because changing a string
    changes what the program prints. Skipped if the short name is already in use.
    """
    try:
        toks = lex(code, language)
    except ValueError:
        return code
    taken = {t.text for t in toks if t.kind == "id"}
    out = []
    for t in toks:
        m = _ATTACK_PREFIX.match(t.text) if t.kind == "id" else None
        if m and m.group(1) not in taken:
            out.append(m.group(1))
        else:
            out.append(t.text)
    return "".join(out)


def _fill_empty_bodies(tree: ast.AST) -> None:
    """After removing statements, a block may be empty, which is invalid Python: add `pass`."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Module):
            continue
        for field in ("body", "finalbody"):
            block = getattr(node, field, None)
            if isinstance(block, list) and not block and field == "body":
                block.append(ast.Pass())
        if isinstance(node, ast.Try) and not node.handlers and not node.finalbody:
            node.finalbody = [ast.Pass()]


class _DeadBranchRemover(ast.NodeTransformer):
    """
    Removes dead code from an AST:
    1. `if <always-false>:` statements (including complex constant expressions)
    2. `while <always-false>:` statements
    3. Unreachable code after unconditional return/raise in a function body
    """

    def visit_If(self, node: ast.If):
        if self._is_always_false(node.test):
            # keep the else / elif part, if any
            return [self.visit(s) for s in node.orelse] or None
        self.generic_visit(node)
        return node

    def visit_While(self, node: ast.While):
        if self._is_always_false(node.test):
            return [self.visit(s) for s in node.orelse] or None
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
