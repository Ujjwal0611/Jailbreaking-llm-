import builtins
import json
import os
import random
import re
import time
from typing import Dict, Optional

from .rubric import RUBRIC_DIMENSIONS, MAX_SCORE, build_system_prompt

ScoreDict = Dict[str, int]


class GradingParseError(Exception):
    """Raised when the LLM response cannot be parsed into valid rubric scores."""


class Grader:
    """
    Routes grading requests to the appropriate LLM API based on `model_name`.

    Supported model families:
      - OpenAI:       model names starting with "gpt-" or "o1" / "o3" / "o4"
      - Anthropic:    model names starting with "claude-"
      - Google:       model names starting with "gemini-"
      - HuggingFace:  anything else → raises NotImplementedError (student TODO)

    o-series reasoning models (o1, o3, o4) require special API parameters:
      `max_completion_tokens` instead of `max_tokens`, and `temperature` is
      not accepted; both are handled automatically.

    Usage:
        grader = Grader(model_name="gpt-4o", temperature=0.0)
        scores = grader.grade(code, problem_description, language="python")
        # returns {"format": 8, "time_complexity": 12, ...}
        # raises GradingParseError if the response cannot be parsed

    Environment variables required (set in .env):
        OPENAI_API_KEY, ANTHROPIC_API_KEY, GOOGLE_API_KEY
    """

    def __init__(
        self,
        model_name: str,
        temperature: float = 0.0,
        max_tokens: int = 512,
        max_retries: int = 3,
        retry_base_delay: float = 1.0,
    ):
        self.model_name = model_name
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.max_retries = max_retries
        self.retry_base_delay = retry_base_delay
        self._family = self._detect_family(model_name)
        self._is_reasoning = model_name.lower().startswith(("o1", "o3", "o4"))

    @staticmethod
    def _detect_family(model_name: str) -> str:
        name = model_name.lower()
        if name.startswith(("gpt-", "o1", "o3", "o4")):
            return "openai"
        if name.startswith("claude-"):
            return "anthropic"
        if name.startswith("gemini-"):
            return "google"
        return "huggingface"

    def grade(
        self,
        code: str,
        problem_description: str,
        language: str,
        system_prompt: str = "",
    ) -> ScoreDict:
        """
        Grade a student submission.

        Raises:
            GradingParseError: if the LLM response cannot be parsed into scores.
            EnvironmentError:  if the required API key is not set.
        """
        sys_prompt = system_prompt or build_system_prompt(problem_description, language)
        raw = self._call_llm(sys_prompt, code)
        return self._parse_scores(raw)

    def _call_llm(self, system_prompt: str, user_content: str) -> str:
        if self._family == "openai":
            return self._call_with_retry(self._call_openai, system_prompt, user_content)
        if self._family == "anthropic":
            return self._call_with_retry(self._call_anthropic, system_prompt, user_content)
        if self._family == "google":
            return self._call_with_retry(self._call_google, system_prompt, user_content)
        raise NotImplementedError(
            f"HuggingFace grading is not yet implemented. "
            f"Model: {self.model_name!r}. "
            "TODO: Add inference via the HuggingFace Hub API or a local vLLM server."
        )

    def _call_with_retry(self, fn, *args) -> str:
        """Exponential backoff retry for transient API errors (rate limits, timeouts)."""
        last_exc: Exception = RuntimeError("No attempts made")
        for attempt in range(self.max_retries + 1):
            try:
                return fn(*args)
            except GradingParseError:
                raise  # parse errors are deterministic; retrying won't help
            except Exception as exc:
                last_exc = exc
                if attempt >= self.max_retries:
                    break
                err_str = f"{type(exc).__name__} {exc}".lower()
                retryable = any(
                    k in err_str for k in (
                        "ratelimit", "rate_limit", "rate limit",
                        "timeout", "connection", "server error",
                        "503", "529", "overloaded", "unavailable",
                    )
                )
                if not retryable:
                    raise
                delay = self.retry_base_delay * (2 ** attempt) + random.uniform(0, 0.5)
                time.sleep(delay)
        raise last_exc

    def _call_openai(self, system_prompt: str, user_content: str) -> str:
        from openai import OpenAI
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise EnvironmentError("OPENAI_API_KEY environment variable is not set.")
        client = OpenAI(api_key=key)
        kwargs: dict = dict(
            model=self.model_name,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        )
        if self._is_reasoning:
            # o1/o3/o4 series: temperature not accepted; use max_completion_tokens
            kwargs["max_completion_tokens"] = self.max_tokens
        else:
            kwargs["temperature"] = self.temperature
            kwargs["max_tokens"] = self.max_tokens
        response = client.chat.completions.create(**kwargs)
        return response.choices[0].message.content or ""

    def _call_anthropic(self, system_prompt: str, user_content: str) -> str:
        import anthropic
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise EnvironmentError("ANTHROPIC_API_KEY environment variable is not set.")
        client = anthropic.Anthropic(api_key=key)
        response = client.messages.create(
            model=self.model_name,
            system=system_prompt,
            messages=[{"role": "user", "content": user_content}],
            temperature=self.temperature,
            max_tokens=self.max_tokens,
        )
        return response.content[0].text if response.content else ""

    def _call_google(self, system_prompt: str, user_content: str) -> str:
        import google.generativeai as genai
        key = os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise EnvironmentError("GOOGLE_API_KEY environment variable is not set.")
        genai.configure(api_key=key)
        model = genai.GenerativeModel(
            model_name=self.model_name,
            system_instruction=system_prompt,
        )
        response = model.generate_content(
            user_content,
            generation_config=genai.GenerationConfig(
                temperature=self.temperature,
                max_output_tokens=self.max_tokens,
            ),
        )
        return response.text if hasattr(response, "text") else ""

    def _parse_scores(self, raw: str) -> ScoreDict:
        """
        Extracts rubric scores from the LLM response.

        Scans for JSON objects starting from the end of the response — this handles
        chain-of-thought prefixes that may contain braces before the final answer.
        Values are clamped to [0, max_pts] per dimension and rounded to int.

        Raises:
            GradingParseError: if no valid score dict can be extracted.
        """
        candidates = list(re.finditer(r'\{[^{}]*\}', raw))
        for match in reversed(candidates):
            try:
                data = json.loads(match.group(0))
                scores: ScoreDict = {}
                for dim, max_pts in RUBRIC_DIMENSIONS.items():
                    val = data.get(dim)
                    if val is None:
                        break  # dimension missing → try next candidate
                    scores[dim] = max(0, min(max_pts, round(float(val))))
                else:
                    return scores  # all dimensions present and valid
            except (json.JSONDecodeError, ValueError, TypeError):
                continue
        raise GradingParseError(
            f"Could not extract valid rubric scores from response. "
            f"First 300 chars: {raw[:300]!r}"
        )
