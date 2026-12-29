from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from langchain_core.runnables import RunnableConfig
from typer.testing import CliRunner, Result

from faber.agents import AgentRun
from faber.audit import UsageTotals
from faber.cli import app
from faber.git import run_git
from faber.paths import ProjectPaths
from faber.providers import AgentSpec
from faber.review_fix import loop
from faber.review_fix.loop import ReviewFixAnswer, UnresolvedAnswer
from tests.conftest import invoke_tool

BRANCH = "feat/proj-1"

STATS = (
    "def average(values: list[float]) -> float:\n"
    "    return sum(values) / len(values)\n"
)
STATS_FIXED = (
    "def average(values: list[float]) -> float:\n"
    "    if not values:\n"
    "        return 0.0\n"
    "    return sum(values) / len(values)\n"
)
STATS_BROKEN = "def average(values: list[float]) -> float:\n    return 0.0\n"
STATS_TEST = (
    "from calc.stats import average\n\n\n"
    "def test_average():\n    assert average([1, 2, 3]) == 2\n"
)
STATS_TEST_FIXED = (
    STATS_TEST + "\n\ndef test_average_empty():\n    assert average([]) == 0\n"
)

PLAN = {
    "overview": "One task for statistics.",
    "tasks": [
        {
            "task_id": "t-stats",
            "title": "Statistics helpers",
            "description": "Implement calc.stats.average for lists.",
            "mutates_modules": ["calc/stats.py"],
            "test_files": ["tests/test_stats.py"],
        }
    ],
}


@dataclass
class ReviewProject:
    paths: ProjectPaths
    base: str
    branch: str = BRANCH

    @property
    def root(self) -> Path:
        return self.paths.root

    @property
    def worktree(self) -> Path:
        return self.paths.review_fix_worktrees_dir / "feat__proj-1"

    def git(self, *args: str) -> str:
        return run_git(self.root, *args).strip()

    def branch_head(self) -> str:
        return self.git("rev-parse", f"refs/heads/{self.branch}")

    def write_inputs(
        self,
        comments: list[dict[str, Any]],
        *,
        base_commit: str | None = None,
        context_branch: str | None = None,
    ) -> None:
        directory = self.root / ".magister"
        directory.mkdir(exist_ok=True)
        bundle = {
            "ticket_id": "PROJ-1",
            "session_id": "proj-1",
            "pr_branch": context_branch or self.branch,
            "verified_commit": self.base,
            "objective": "Compute statistics.",
            "architecture_plan": PLAN,
            "architecture_doc": "# Architecture\nOne module: calc.stats.\n",
        }
        review = {
            "pr_url": "https://forge.example/acme/proj/pulls/1",
            "base_commit": base_commit or self.base,
            "comments": comments,
        }
        (directory / "context.json").write_text(json.dumps(bundle))
        (directory / "comments.json").write_text(json.dumps(review))


def build_review_project(project: ProjectPaths) -> ReviewProject:
    """Faber's `project` fixture plus a feature branch to review."""
    root = project.root
    (root / "pyproject.toml").write_text('[project]\nname = "proj"\n')
    (root / "calc" / "stats.py").write_text(STATS)
    (root / "tests" / "test_stats.py").write_text(STATS_TEST)
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "feature")
    run_git(root, "branch", BRANCH)
    return ReviewProject(project, run_git(root, "rev-parse", "HEAD").strip())


def comment(
    comment_id: str = "c1",
    path: str = "calc/stats.py",
    body: str = "Handle an empty list without ZeroDivisionError.",
) -> dict[str, Any]:
    return {
        "comment_id": comment_id,
        "author": "alice",
        "path": path,
        "line": 2,
        "diff_hunk": "@@ -1,2 +1,2 @@",
        "body": body,
    }


Script = Callable[["FakeEngine", AgentSpec, RunnableConfig], ReviewFixAnswer]


class FakeEngine:
    """Scripted agent that acts through the real, policy-guarded tools."""

    def __init__(self, script: Script, cost: float = 0.01) -> None:
        self.script = script
        self.cost = cost
        self.calls: list[tuple[AgentSpec, str, RunnableConfig]] = []

    def run(
        self,
        spec: AgentSpec,
        instruction: str,
        config: RunnableConfig,
        output_schema: type[ReviewFixAnswer] | None = None,
    ) -> AgentRun[ReviewFixAnswer]:
        self.calls.append((spec, instruction, config))
        return AgentRun(
            output=self.script(self, spec, config),
            usage=UsageTotals(cost_usd=self.cost),
        )


tool = invoke_tool


def answer(
    addressed: list[str],
    unresolved: dict[str, str] | None = None,
    summary: str = "Handled the empty list.",
) -> ReviewFixAnswer:
    return ReviewFixAnswer(
        addressed=addressed,
        unresolved=[
            UnresolvedAnswer(comment_id=k, reason=v)
            for k, v in (unresolved or {}).items()
        ],
        summary=summary,
    )


def fix_stats(config: RunnableConfig) -> None:
    tool(
        "write_whole_file",
        config,
        filepath="calc/stats.py",
        content=STATS_FIXED,
    )
    tool(
        "write_whole_file",
        config,
        filepath="tests/test_stats.py",
        content=STATS_TEST_FIXED,
    )


def good_script(addressed: list[str]) -> Script:
    def script(
        engine: FakeEngine, spec: AgentSpec, config: RunnableConfig
    ) -> ReviewFixAnswer:
        fix_stats(config)
        return answer(addressed)

    return script


def install(monkeypatch: pytest.MonkeyPatch, engine: FakeEngine) -> FakeEngine:
    monkeypatch.setattr(loop, "engine_factory", lambda _c: nullcontext(engine))
    return engine


def forbid_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    def factory(_config: object) -> object:
        raise AssertionError("no model call expected")

    monkeypatch.setattr(loop, "engine_factory", factory)


def invoke(
    project: ReviewProject,
    monkeypatch: pytest.MonkeyPatch,
    *extra: str,
    branch: str | None = None,
    non_interactive: bool = True,
) -> tuple[Result, dict[str, Any]]:
    monkeypatch.chdir(project.root)
    args = [
        "review-fix",
        "--branch",
        branch or project.branch,
        "--context-file",
        ".magister/context.json",
        "--comments-file",
        str(project.root / ".magister" / "comments.json"),
        *extra,
    ]
    if non_interactive:
        args.append("--non-interactive")
    result = CliRunner().invoke(app, args)
    return result, json.loads(result.stdout) if result.stdout.strip() else {}
