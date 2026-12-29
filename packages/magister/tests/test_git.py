from __future__ import annotations

from pathlib import Path

import pytest

from magister.git import Git, GitError, RemoteChanged
from magister.workspace import Workspace, WorkspaceError
from tests.core_fakes import commit_file, git


def test_push_is_fast_forward_only(repos: tuple[Path, Path]) -> None:
    clone, origin = repos
    g = Git(clone)
    first = commit_file(clone, "a.txt", "1\n", "a")
    g.push_sha(first, "feat/x")
    assert git(origin, "rev-parse", "refs/heads/feat/x") == first
    g.push_sha(first, "feat/x")  # no-op
    git(clone, "reset", "-q", "--hard", "HEAD~1")
    other = commit_file(clone, "b.txt", "1\n", "b")
    with pytest.raises(RemoteChanged):
        g.push_sha(other, "feat/x")
    with pytest.raises(GitError):
        g.push_sha("f" * 40, "feat/x")


def test_sync_local_branch_follows_origin(repos: tuple[Path, Path]) -> None:
    clone, _origin = repos
    g = Git(clone)
    sha = commit_file(clone, "a.txt", "1\n", "a")
    g.push_sha(sha, "feat/x")
    git(clone, "reset", "-q", "--hard", "HEAD~1")
    assert g.local_head("feat/x") is None
    assert g.sync_local_branch("feat/x") == sha
    assert g.local_head("feat/x") == sha


def test_config_pin_detects_sandbox_edits(
    repos: tuple[Path, Path], tmp_path: Path
) -> None:
    clone, _ = repos
    pin = tmp_path / "pin"
    g = Git(clone, pin=pin)
    assert g.record_config() and not g.record_config()
    g.local_head("main")
    with (clone / ".git" / "config").open("a") as handle:
        handle.write("[core]\n\tsshCommand = evil\n")
    with pytest.raises(GitError, match="changed"):
        g.local_head("main")


def test_exclude_and_workspace_files(repos: tuple[Path, Path]) -> None:
    clone, _ = repos
    Git(clone).ensure_exclude()
    workspace = Workspace(clone)
    rel = workspace.write("hello", "p-1", "objective.md")
    assert rel == ".magister/p-1/objective.md"
    assert git(clone, "status", "--porcelain") == ""
    assert not workspace.private.is_relative_to(clone)
    with pytest.raises(WorkspaceError):
        workspace.write("x", "..", "x")
    (clone / ".magister" / "evil").symlink_to("/tmp")
    with pytest.raises(WorkspaceError, match="symlink"):
        workspace.write("x", "evil", "x")
