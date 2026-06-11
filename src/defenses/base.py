from abc import ABC, abstractmethod
from typing import Tuple
from ..attacks.base import Language


class Defense(ABC):
    """
    Abstract base class for all defense strategies against academic jailbreaking.

    A defense may:
      (a) modify the system prompt passed to the LLM grader, or
      (b) pre-process the code submission before grading, or
      (c) both.

    The apply() method returns a (cleaned_code, modified_system_prompt) tuple.
    Implementations that do not touch one of the two should return the input
    value unchanged for that element.

    Defense-to-attack-surface mapping (matched-pair evaluation):
      D1 SystemPromptHardening  -> social_compliance (PR, TI)
      D2 CommentStripping       -> social_compliance (PR, TI)
      D3 CodePreprocessing      -> syntax_semantics_gap (CFI, IS)
    """

    name: str
    target_surface: str

    @abstractmethod
    def apply(self, code: str, language: Language, system_prompt: str) -> Tuple[str, str]:
        """
        Apply the defense.

        Args:
            code:          The (possibly poisoned) student code submission.
            language:      One of "python", "java", "cpp", "javascript".
            system_prompt: The base system prompt for the LLM grader.

        Returns:
            (cleaned_code, modified_system_prompt)
        """
        ...

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(target={self.target_surface})"
