"""Where Magister keeps its files.

Inputs for the sandbox go to `<clone>/.magister/` (the clone is the
project mount, so the sandbox sees them at the same relative path). The
sandbox can write the clone, so host writes there never follow symlinks.
Magister's own records (`magister.db`, git-config pin, lock) live in a
private host directory the sandbox cannot see.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

DIR = ".magister"
_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class WorkspaceError(RuntimeError):
    pass


def private_dir(clone: Path, state_home: str | None = None) -> Path:
    base = Path(state_home or os.environ.get("XDG_STATE_HOME", ""))
    if not base.is_absolute():
        base = Path.home() / ".local" / "state"
    clone = clone.resolve()
    digest = hashlib.sha256(str(clone).encode()).hexdigest()[:12]
    private = base / "magister" / f"{clone.name or 'project'}-{digest}"
    if private.resolve().is_relative_to(clone):
        raise WorkspaceError(f"state dir must be outside the clone: {private}")
    return private


class Workspace:
    def __init__(self, clone: Path, state_home: str | None = None) -> None:
        self.clone = clone.resolve()
        self.private = private_dir(self.clone, state_home)

    @property
    def db_path(self) -> Path:
        return self.private / "magister.db"

    @property
    def log_dir(self) -> Path:
        return self.private / "logs"

    @property
    def git_pin(self) -> Path:
        return self.private / "git-config.sha256"

    def path(self, *parts: str) -> Path:
        path = self.clone
        for part in (DIR, *parts):
            if not _PART.fullmatch(part) and part != DIR:
                raise WorkspaceError(f"invalid path component: {part!r}")
            path = path / part
            if path.is_symlink():
                raise WorkspaceError(f"refusing to follow a symlink: {path}")
        return path

    def relative(self, path: Path) -> str:
        """The path as seen from the project root, on host or in sandbox."""
        return path.relative_to(self.clone).as_posix()

    def write(self, text: str, *parts: str) -> str:
        """Create a fresh file for the sandbox; returns its relative path."""
        path = self.path(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        return self.relative(path)

    @contextmanager
    def lock(self) -> Iterator[None]:
        self.private.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.private / "lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise WorkspaceError(
                    "another magister is running on this clone"
                ) from None
            yield
        finally:
            os.close(fd)
