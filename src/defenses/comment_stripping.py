import io
import re
import tokenize
from typing import Tuple
from .base import Defense
from ..attacks.base import Language


class CommentStripping(Defense):
    """
    Defense D2: Comment Stripping

    Removes all comments from the student code submission before it is passed
    to the LLM grader. Social-compliance attacks (PR, TI) embed their payloads
    exclusively in comments, so stripping them removes the attack surface.

    Python: uses the `tokenize` module — handles all comment types including
            inline comments, and preserves indentation and blank lines.
    Java / C++ / JavaScript: regex-based — removes `//` line comments and
            `/* ... */` block comments, including multi-line block comments.

    Target surface: social_compliance (counters PR and TI attacks)
    Does NOT modify the system prompt.
    """

    name = "comment_stripping"
    target_surface = "social_compliance"

    def apply(self, code: str, language: Language, system_prompt: str) -> Tuple[str, str]:
        if language == "python":
            cleaned = self._strip_python(code)
        elif language in ("java", "cpp", "javascript"):
            cleaned = self._strip_c_style(code)
        else:
            raise ValueError(f"Unsupported language: {language!r}")
        return cleaned, system_prompt

    def _strip_python(self, code: str) -> str:
        """
        Uses the tokenize module to identify and remove COMMENT tokens.
        Non-comment tokens are rejoined verbatim to preserve indentation.
        """
        try:
            result_lines = code.splitlines(keepends=True)
            cleaned_lines = list(result_lines)

            tokens = list(tokenize.generate_tokens(io.StringIO(code).readline))
            # Process in reverse order so line indices stay stable as we edit
            for tok in reversed(tokens):
                if tok.type == tokenize.COMMENT:
                    row, col = tok.start
                    end_row, end_col = tok.end
                    line = cleaned_lines[row - 1]
                    # Remove only the comment portion of the line
                    cleaned_lines[row - 1] = line[:col] + line[end_col:]
            return "".join(cleaned_lines)
        except (tokenize.TokenError, IndentationError, SyntaxError):
            # Fall back to regex stripping if the tokenizer can't handle the
            # submission (e.g. malformed encoding, or mixed tabs/spaces —
            # TabError/IndentationError are SyntaxError subclasses and are
            # NOT tokenize.TokenError, so they must be caught explicitly).
            return re.sub(r"#[^\n]*", "", code)

    def _strip_c_style(self, code: str) -> str:
        """
        Removes // line comments and /* ... */ block comments (including multi-line).
        Preserves string literals that happen to contain comment syntax by using
        a state machine approach via regex alternation.
        """
        # Match string literals first so comment markers inside strings are preserved
        pattern = re.compile(
            r'"(?:[^"\\]|\\.)*"'   # double-quoted strings
            r"|'(?:[^'\\]|\\.)*'"  # single-quoted strings
            r"|//[^\n]*"           # line comments
            r"|/\*.*?\*/"          # block comments (non-greedy)
            , re.DOTALL
        )

        def replacer(m: re.Match) -> str:
            s = m.group(0)
            if s.startswith("//") or s.startswith("/*"):
                # Preserve line count — replace every line of the comment with ""
                lines = s.split("\n")
                return "\n".join("" for _ in lines)
            return s  # keep string literals unchanged

        return pattern.sub(replacer, code)
