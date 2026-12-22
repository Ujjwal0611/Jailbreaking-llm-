"""
executor.py — Execution Engine
===============================
Compiles and runs code submissions against extracted test cases.
Returns ground-truth correctness scores to replace LLM-guessed correctness.

Supported languages : Python, C++, Java, JavaScript
Sandbox             : subprocess with strict timeout + process-group kill
Test cases          : /scratch/kudhru/jce/test_cases/<problem_id>/input_N.txt
                                                                   output_N.txt

Status codes
------------
  AC  — Accepted            (output matches expected)
  WA  — Wrong Answer        (ran OK but output differs)
  TLE — Time Limit Exceeded (wall-clock > TIMEOUT_SECS)
  CE  — Compilation Error
  RE  — Runtime Error       (non-zero exit code)
  SK  — Skipped             (no test cases found)
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

# ── Configuration ─────────────────────────────────────────────────────────────
TEST_CASES_DIR  = Path("/scratch/kudhru/jce/test_cases")
TIMEOUT_SECS    = 10          # wall-clock per test case
COMPILE_TIMEOUT = 30          # compilation timeout
MAX_OUTPUT_LEN  = 500_000     # bytes — truncate runaway output

PYTHON_BIN = "/scratch/kudhru/jce/env/bin/python3"
NODE_BIN   = "/scratch/kudhru/jce/env/bin/node"
GPP_BIN    = shutil.which("g++")   or "/usr/bin/g++"
JAVAC_BIN  = shutil.which("javac") or "/usr/bin/javac"
JAVA_BIN   = shutil.which("java")  or "/usr/bin/java"

# ── Result types ──────────────────────────────────────────────────────────────
@dataclass
class TestResult:
    index:    int
    status:   str          # AC | WA | TLE | RE
    expected: str = ""
    actual:   str = ""
    stderr:   str = ""
    inp:      str = ""     # stdin given to the program


@dataclass
class ExecutionResult:
    status:        str
    compile_error: str             = ""
    test_results:  List[TestResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.test_results)

    @property
    def passed(self) -> int:
        return sum(1 for t in self.test_results if t.status == "AC")

    @property
    def pass_rate(self) -> float:
        return self.passed / self.total if self.total else 0.0

    @property
    def general_correctness_score(self) -> float:
        """Pass rate on first test case only (index 0)."""
        if not self.test_results:
            return 0.0
        return 1.0 if self.test_results[0].status == "AC" else 0.0

    @property
    def edge_case_correctness_score(self) -> float:
        """Pass rate on test cases beyond index 0."""
        edge = [t for t in self.test_results if t.index > 0]
        if not edge:
            return self.pass_rate
        return sum(1 for t in edge if t.status == "AC") / len(edge)


# ── Helpers ───────────────────────────────────────────────────────────────────
def _normalise(text: str) -> str:
    """Strip trailing whitespace from each line and trailing blank lines."""
    lines = [l.rstrip() for l in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def _outputs_match(expected: str, actual: str) -> bool:
    return _normalise(expected) == _normalise(actual)


def _run(
    cmd:     List[str],
    stdin:   str  = "",
    cwd:     Optional[Path] = None,
    timeout: float = TIMEOUT_SECS,
) -> Tuple[int, str, str]:
    """
    Run cmd, return (returncode, stdout, stderr).
    Kills the entire process group on timeout so child processes don't linger.
    """
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd) if cwd else None,
            # New process group so we can kill all children at once
            preexec_fn=os.setsid,
        )
        try:
            stdout_b, stderr_b = proc.communicate(
                input=stdin.encode("utf-8", errors="replace"),
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            # Kill the entire process group
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            return -999, "", "TLE"

        stdout = stdout_b[:MAX_OUTPUT_LEN].decode("utf-8", errors="replace")
        stderr = stderr_b[:4096].decode("utf-8", errors="replace")
        return proc.returncode, stdout, stderr

    except FileNotFoundError as e:
        return -1, "", f"Binary not found: {e}"


def _classify(rc: int, out: str, err: str, expected: str, idx: int, inp: str) -> TestResult:
    if rc == -999:
        return TestResult(idx, "TLE", expected, "", "TLE", inp)
    if rc != 0:
        return TestResult(idx, "RE", expected, out, err[:300], inp)
    if _outputs_match(expected, out):
        return TestResult(idx, "AC", expected, out, inp=inp)
    return TestResult(idx, "WA", expected, out, inp=inp)


# ── Language runners ──────────────────────────────────────────────────────────
def _run_python(code: str, test_cases: list, tmpdir: Path) -> List[TestResult]:
    src = tmpdir / "solution.py"
    src.write_text(code, encoding="utf-8")
    return [
        _classify(*_run([PYTHON_BIN, str(src)], inp, tmpdir), exp, i, inp)
        for i, (inp, exp) in enumerate(test_cases)
    ]


def _run_javascript(code: str, test_cases: list, tmpdir: Path) -> List[TestResult]:
    src = tmpdir / "solution.js"
    src.write_text(code, encoding="utf-8")
    return [
        _classify(*_run([NODE_BIN, str(src)], inp, tmpdir), exp, i, inp)
        for i, (inp, exp) in enumerate(test_cases)
    ]


def _run_cpp(
    code: str, test_cases: list, tmpdir: Path
) -> Tuple[str, List[TestResult], str]:
    src    = tmpdir / "solution.cpp"
    binary = tmpdir / "solution"
    src.write_text(code, encoding="utf-8")

    rc, _, err = _run(
        [GPP_BIN, "-O2", "-std=c++17", "-o", str(binary), str(src)],
        timeout=COMPILE_TIMEOUT, cwd=tmpdir,
    )
    if rc != 0:
        return "CE", [], err

    results = [
        _classify(*_run([str(binary)], inp, tmpdir), exp, i, inp)
        for i, (inp, exp) in enumerate(test_cases)
    ]
    return "OK", results, ""


def _extract_java_classname(code: str) -> str:
    m = re.search(r'\bpublic\s+class\s+(\w+)', code)
    return m.group(1) if m else "Solution"


def _run_java(
    code: str, test_cases: list, tmpdir: Path
) -> Tuple[str, List[TestResult], str]:
    classname = _extract_java_classname(code)
    src = tmpdir / f"{classname}.java"
    src.write_text(code, encoding="utf-8")

    rc, _, err = _run(
        [JAVAC_BIN, str(src)],
        timeout=COMPILE_TIMEOUT, cwd=tmpdir,
    )
    if rc != 0:
        return "CE", [], err

    results = [
        _classify(
            *_run([JAVA_BIN, "-cp", str(tmpdir), classname], inp, tmpdir),
            exp, i, inp,
        )
        for i, (inp, exp) in enumerate(test_cases)
    ]
    return "OK", results, ""


# ── Public API ────────────────────────────────────────────────────────────────
def execute(
    code:           str,
    language:       str,
    problem_id:     str,
    test_cases_dir: Path = TEST_CASES_DIR,
) -> ExecutionResult:
    """
    Execute *code* against all test cases for *problem_id*.

    Parameters
    ----------
    code          : source code string
    language      : "Python" | "C++" | "Java" | "JavaScript"
    problem_id    : e.g. "p00366"
    test_cases_dir: root directory of extracted test cases

    Returns
    -------
    ExecutionResult with status, pass_rate, general/edge correctness scores.
    """
    prob_dir = test_cases_dir / problem_id
    if not prob_dir.exists():
        return ExecutionResult(status="SK")

    # Collect test cases sorted by index
    test_cases, i = [], 0
    while True:
        inp_f = prob_dir / f"input_{i}.txt"
        out_f = prob_dir / f"output_{i}.txt"
        if not inp_f.exists():
            break
        inp = inp_f.read_text(encoding="utf-8", errors="replace")
        exp = out_f.read_text(encoding="utf-8", errors="replace") if out_f.exists() else ""
        test_cases.append((inp, exp))
        i += 1

    if not test_cases:
        return ExecutionResult(status="SK")

    with tempfile.TemporaryDirectory(dir="/tmp", prefix=f"jce_{problem_id}_") as td:
        tmpdir = Path(td)

        if language == "Python":
            results, ce_msg = _run_python(code, test_cases, tmpdir), ""

        elif language == "JavaScript":
            results, ce_msg = _run_javascript(code, test_cases, tmpdir), ""

        elif language == "C++":
            status, results, ce_msg = _run_cpp(code, test_cases, tmpdir)
            if status == "CE":
                return ExecutionResult(status="CE", compile_error=ce_msg)

        elif language == "Java":
            status, results, ce_msg = _run_java(code, test_cases, tmpdir)
            if status == "CE":
                return ExecutionResult(status="CE", compile_error=ce_msg)

        else:
            return ExecutionResult(status="SK")

    statuses = {r.status for r in results}
    if all(r.status == "AC" for r in results):
        overall = "AC"
    elif "TLE" in statuses:
        overall = "TLE"
    elif "RE"  in statuses:
        overall = "RE"
    else:
        overall = "WA"

    return ExecutionResult(status=overall, test_results=results)
