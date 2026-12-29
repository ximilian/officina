"""Host-side git on the project clone (the sandbox's project mount)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from magister import process
from magister.workspace import DIR

SHA = re.compile(r"^[0-9a-f]{40}$")

# The sandbox can write the clone's `.git`, so nothing there may make host
# git run code. Automatic gc is off because it could prune worktrees whose
# sandbox paths do not exist on the host.
_SAFETY = (
    "core.hooksPath=/dev/null",
    "core.fsmonitor=false",
    "protocol.ext.allow=never",
    "gc.auto=0",
    "maintenance.auto=false",
)


class GitError(RuntimeError):
    pass


class RemoteChanged(GitError):
    """The remote branch has commits a push would overwrite."""


class Git:
    def __init__(
        self,
        repo: Path,
        run: process.Runner = process.run,
        *,
        pin: Path | None = None,
    ) -> None:
        self.repo = repo
        self._run = run
        self._pin = pin

    # -------------------------------------------------------- config pin

    def record_config(self) -> bool:
        """Accept the clone's git config, unless one is already recorded."""
        if self._pin is None or self._pin.exists():
            return False
        fingerprint = self._fingerprint()
        self._pin.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._pin.write_text(fingerprint, encoding="utf-8")
        return True

    def _fingerprint(self) -> str:
        git_dir = self.repo / ".git"
        if git_dir.is_symlink() or not git_dir.is_dir():
            raise GitError(f"{self.repo} must be a git clone")
        if (git_dir / "commondir").exists():
            raise GitError(f"refusing {git_dir}: it redirects via commondir")
        digest = hashlib.sha256()
        for name in ("config", "config.worktree"):
            path = git_dir / name
            if path.is_symlink():
                raise GitError(f"refusing to follow a symlink: {path}")
            data = path.read_bytes() if path.is_file() else b""
            if b"[include" in data.lower():
                raise GitError(f"includes are not allowed in {path}")
            digest.update(len(data).to_bytes(8) + data)
        return digest.hexdigest()

    def _verify_config(self) -> None:
        if self._pin is None or not self._pin.exists():
            return
        if self._pin.read_text(encoding="utf-8") != self._fingerprint():
            raise GitError(
                f"the git config of {self.repo} changed since magister "
                f"recorded it; inspect .git/config, then delete {self._pin}"
            )

    # ------------------------------------------------------------ basics

    def _exec(self, *args: str) -> process.Completed:
        self._verify_config()
        options = [part for s in _SAFETY for part in ("-c", s)]
        try:
            return self._run(["git", "-C", str(self.repo), *options, *args])
        except process.ProcessError as error:
            raise GitError(str(error)) from None

    def _git(self, *args: str) -> str:
        done = self._exec(*args)
        if done.code != 0:
            raise GitError(
                f"git {' '.join(args[:3])} failed: {done.stderr.strip()[:500]}"
            )
        return done.stdout.strip()

    def ensure_exclude(self) -> None:
        """Keep `.magister/` out of `git status` without tracked changes."""
        rel = self._git("rev-parse", "--git-path", "info/exclude")
        path = self.repo / rel
        if path.is_symlink():
            raise GitError(f"refusing to follow a symlink: {path}")
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        line = f"/{DIR}/"
        if line in text.splitlines():
            return
        if text and not text.endswith("\n"):
            text += "\n"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{text}{line}\n", encoding="utf-8")

    def check_branch_name(self, branch: str) -> str:
        ref = f"refs/heads/{branch}"
        self._git("check-ref-format", ref)
        return ref

    def commit_exists(self, sha: str) -> bool:
        if not SHA.fullmatch(sha):
            return False
        done = self._exec("cat-file", "-e", f"{sha}^{{commit}}")
        return done.code == 0

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        return (
            self._exec("merge-base", "--is-ancestor", ancestor, descendant).code
            == 0
        )

    def parents(self, sha: str) -> list[str]:
        out = self._git("rev-list", "--parents", "-n", "1", sha)
        return out.split()[1:]

    def changed_files(self, before: str, after: str) -> list[str]:
        out = self._git(
            "diff", "-z", "--name-only", "--no-renames", before, after, "--"
        )
        return [p for p in out.split("\0") if p]

    def local_head(self, branch: str) -> str | None:
        ref = self.check_branch_name(branch)
        done = self._exec("rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
        return done.stdout.strip() if done.code == 0 else None

    def show(self, sha: str, path: str) -> str | None:
        done = self._exec("show", f"{sha}:{path}")
        return done.stdout if done.code == 0 else None

    # ------------------------------------------------------------ remote

    def remote_head(self, branch: str) -> str | None:
        ref = self.check_branch_name(branch)
        for line in self._git("ls-remote", "origin", ref).splitlines():
            sha, _, name = line.partition("\t")
            if name == ref:
                return sha
        return None

    def push_sha(self, sha: str, branch: str) -> None:
        """Push `sha` to `branch` on origin, fast-forward only."""
        if not self.commit_exists(sha):
            raise GitError(f"not a commit in the clone: {sha!r}")
        ref = self.check_branch_name(branch)
        remote = self.remote_head(branch)
        if remote == sha:
            return
        # A commit unknown here fails the ancestor test too.
        if remote and not self.is_ancestor(remote, sha):
            raise RemoteChanged(
                f"origin/{branch} has commits that are not in {sha[:12]}"
            )
        self._git("push", "origin", f"{sha}:{ref}")

    def sync_local_branch(self, branch: str) -> str:
        """Point the local branch at origin's head; fast-forward only."""
        ref = self.check_branch_name(branch)
        self._git("fetch", "--no-tags", "origin", f"+{ref}:refs/magister/{ref}")
        remote = self._git("rev-parse", "--verify", f"refs/magister/{ref}")
        local = self.local_head(branch)
        if local and local != remote and not self.is_ancestor(local, remote):
            raise GitError(
                f"local {branch} has commits that are not on origin; "
                "fix the clone by hand"
            )
        self._git("update-ref", ref, remote)
        return remote
