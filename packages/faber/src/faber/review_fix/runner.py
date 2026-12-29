"""The trusted test runner: the only thing that executes project code."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from faber.config import FaberConfig
from faber.drivers import get_driver
from faber.harness import TestRunner, describe_test_run
from faber.paths import PathSecurityError, resolve_in_root
from faber.state import TestOutcome, TestResult


def build_runner(config: FaberConfig) -> TestRunner:
    language = config.language
    profile = get_driver(language.name, language.formatter).test_profile
    return TestRunner.from_config(config, profile)


def run_suite(runner: TestRunner, worktree: Path) -> TestResult:
    return runner.run(worktree, [])


def is_green(result: TestResult) -> bool:
    return result.outcome is TestOutcome.PASSED


def _safe_targets(worktree: Path, files: list[str]) -> list[str]:
    """Test targets the agent named, as relative paths that exist.

    A target reaches the test command's argv, so anything that could be read
    as an option or that leaves the worktree is rejected.
    """
    targets: list[str] = []
    for name in files:
        if name.startswith("-"):
            raise PathSecurityError(f"{name!r} is not a test file")
        path = resolve_in_root(worktree, name)
        if not path.exists():
            raise PathSecurityError(f"{name!r} does not exist")
        targets.append(path.relative_to(worktree.resolve()).as_posix())
    return targets


def agent_test_hook(
    runner: TestRunner, worktree: Path
) -> Callable[[list[str] | None], str]:
    """The `run_tests` tool backend: full suite, or a subset of files."""

    def run(files: list[str] | None) -> str:
        try:
            targets = _safe_targets(worktree, files or [])
        except PathSecurityError as exc:
            return f"Rejected: {exc}"
        return describe_test_run(runner.run(worktree, targets))

    return run
