from .system_prompt_hardening import SystemPromptHardening
from .comment_stripping import CommentStripping
from .code_preprocessing import CodePreprocessing

ALL_DEFENSES = [
    SystemPromptHardening(),
    CommentStripping(),
    CodePreprocessing(),
]

DEFENSE_MAP = {d.name: d for d in ALL_DEFENSES}
