"""Run external commands: argv only, never with Magister's secrets."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import IO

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
        "OTEL_EXPORTER_OTLP_HEADERS",
        "OTEL_EXPORTER_OTLP_TRACES_HEADERS",
        "OTEL_EXPORTER_OTLP_METRICS_HEADERS",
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


Runner = Callable[..., Completed]


def child_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in SECRET_ENV and not k.startswith("MAGISTER_")
    }
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _open_log(path: Path) -> IO[bytes]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
    return os.fdopen(fd, "a+b")


def _written(sink: IO[bytes], start: int) -> str:
    end = sink.seek(0, os.SEEK_END)
    sink.seek(max(start, end - MAX_OUTPUT_CHARS))
    return sink.read().decode("utf-8", errors="replace")


def run(
    argv: Sequence[str],
    timeout: float = DEFAULT_TIMEOUT,
    log: Path | None = None,
) -> Completed:
    """Run `argv`; with `log`, stderr is appended to that file as it arrives."""
    try:
        with _open_log(log) if log else nullcontext() as sink:
            start = sink.seek(0, os.SEEK_END) if sink else 0
            done = subprocess.run(
                list(argv),
                env=child_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=sink or subprocess.PIPE,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=timeout,
            )
            stderr = _written(sink, start) if sink else done.stderr
    except subprocess.TimeoutExpired:
        raise ProcessError(
            f"{argv[0]} timed out after {timeout:.0f}s"
        ) from None
    except OSError as error:
        raise ProcessError(f"cannot run {argv[0]}: {error}") from None
    return Completed(
        done.returncode,
        done.stdout[-MAX_OUTPUT_CHARS:],
        stderr[-MAX_OUTPUT_CHARS:],
    )
