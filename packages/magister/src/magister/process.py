"""Run external commands: argv only, never with Magister's secrets."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

# Every variable that may hold a Magister credential. None of them reaches a
# child process, so nothing launched from here (git, workshop) can pass them
# into the sandbox.
SECRET_ENV = frozenset(
    {
        "MAGISTER_CHAT_TOKEN",
        "MAGISTER_TRACKER_TOKEN",
        "MAGISTER_FORGE_TOKEN",
        "MAGISTER_LLM_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "GOOGLE_API_KEY",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "LANGSMITH_API_KEY",
    }
)
DEFAULT_TIMEOUT = 4 * 3600.0
MAX_OUTPUT_CHARS = 4 * 1024 * 1024


class ProcessError(RuntimeError):
    pass


@dataclass(frozen=True)
class Completed:
    code: int
    stdout: str = ""
    stderr: str = ""


Runner = Callable[[Sequence[str]], Completed]


def child_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in SECRET_ENV and not k.startswith("MAGISTER_")
    }
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def run(argv: Sequence[str], timeout: float = DEFAULT_TIMEOUT) -> Completed:
    try:
        done = subprocess.run(
            list(argv),
            env=child_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise ProcessError(
            f"{argv[0]} timed out after {timeout:.0f}s"
        ) from None
    except OSError as error:
        raise ProcessError(f"cannot run {argv[0]}: {error}") from None
    return Completed(
        done.returncode,
        done.stdout[-MAX_OUTPUT_CHARS:],
        done.stderr[-MAX_OUTPUT_CHARS:],
    )
