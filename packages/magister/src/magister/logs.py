"""Per-session logs of the sandbox runs, kept in the private state dir."""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

RETENTION_DAYS = 30
POLL_SECONDS = 1.0
# The log is sandbox output: keep it from driving the operator's terminal.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def log_path(directory: Path, session_id: str) -> Path:
    return directory / f"{session_id}.log"


def prune(directory: Path, days: int = RETENTION_DAYS) -> None:
    cutoff = time.time() - days * 86400
    if not directory.is_dir():
        return
    for path in directory.iterdir():
        if path.is_file() and path.stat().st_mtime < cutoff:
            path.unlink(missing_ok=True)


def header(path: Path, command: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    path.touch(mode=0o600)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"== {now} {command}\n")


def clean(text: str) -> str:
    return _CONTROL.sub("", text)


def read(path: Path, follow: bool = False) -> Iterator[str]:
    """The log in chunks; with `follow`, keep waiting for more."""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        while True:
            chunk = handle.read(65536)
            if chunk:
                yield clean(chunk)
            elif follow:
                time.sleep(POLL_SECONDS)
            else:
                return
