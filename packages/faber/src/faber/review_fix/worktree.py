"""The PR branch checked out in a throwaway worktree.

The worktree lives under `.faber/review-fix/worktrees/`, which Faber's tools
refuse to touch, so it is never part of any agent's write set.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from faber.git import NO_HOOKS, GitError, run_git
from faber.paths import ProjectPaths
from faber.review_fix.errors import ReviewFixError
from faber.worktree import WorktreeManager


def branch_slug(branch: str) -> str:
    return branch.replace("/", "__")


def worktree_path(paths: ProjectPaths, branch: str) -> Path:
    return paths.review_fix_worktrees_dir / branch_slug(branch)


def branch_head(root: Path, branch: str) -> str | None:
    out = run_git(
        root,
        "rev-parse",
        "--verify",
        "-q",
        f"refs/heads/{branch}^{{commit}}",
        check=False,
    ).strip()
    return out or None


def _exclude_review_fix_dir(paths: ProjectPaths) -> None:
    """Keep review-fix state out of `git status` without touching tracked
    files, also in projects whose `.gitignore` predates it."""
    root = paths.root
    exclude = (
        root / run_git(root, "rev-parse", "--git-path", "info/exclude").strip()
    )
    entry = "/" + paths.review_fix_dir.relative_to(root).as_posix() + "/"
    existing = (
        exclude.read_text(encoding="utf-8").splitlines()
        if exclude.is_file()
        else []
    )
    if entry not in existing:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("\n".join([*existing, entry]) + "\n", "utf-8")


@contextmanager
def checked_out(
    paths: ProjectPaths, branch: str, base_commit: str
) -> Iterator[Path]:
    """Check out `branch` (which must be at `base_commit`) and clean up.

    Commits made in the worktree advance `refs/heads/<branch>`.
    """
    root = paths.root
    head = branch_head(root, branch)
    if head is None:
        raise ReviewFixError(f"branch {branch!r} does not exist")
    if head != base_commit:
        raise ReviewFixError(
            f"branch moved: {branch!r} is at {head[:12]}, "
            f"comments were read at {base_commit[:12]}"
        )
    _exclude_review_fix_dir(paths)
    manager = WorktreeManager(paths, base=paths.review_fix_worktrees_dir)
    path = worktree_path(paths, branch)
    manager.remove(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        try:
            run_git(root, *NO_HOOKS, "worktree", "add", "-q", str(path), branch)
        except GitError as exc:
            raise ReviewFixError(
                f"cannot check out {branch!r}: {exc.stderr.strip()[:300]}"
            ) from exc
        yield path
    finally:
        manager.remove(path)
