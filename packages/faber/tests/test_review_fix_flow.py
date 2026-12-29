from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.runnables import RunnableConfig

from faber.paths import PathSecurityError, resolve_in_root
from faber.providers import CREDENTIAL_ENV, AgentSpec
from faber.review_fix.guard import classify
from faber.tools import WriteRestrictedError
from pacta import ContextBundle, ReviewComment, ReviewResult
from tests.review_fix_helpers import (
    STATS_BROKEN,
    STATS_TEST_FIXED,
    FakeEngine,
    ReviewProject,
    answer,
    comment,
    fix_stats,
    forbid_engine,
    good_script,
    install,
    invoke,
    tool,
)


def _worktree(review_project: ReviewProject) -> Path:
    return review_project.worktree


def _assert_clean(review_project: ReviewProject) -> None:
    assert not _worktree(review_project).exists()
    listing = review_project.git("worktree", "list", "--porcelain")
    assert listing.count("worktree ") == 1


def test_happy_path_commits_on_the_branch(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = install(monkeypatch, FakeEngine(good_script(["c1"])))
    review_project.write_inputs([comment("c1")])
    main_head = review_project.git("rev-parse", "main")

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 0, result.stderr
    parsed = ReviewResult.model_validate(doc)
    assert parsed.status == "fixed"
    assert parsed.addressed_comment_ids == ["c1"]
    assert parsed.usage.cost_usd == pytest.approx(0.01)
    assert parsed.commit_sha == review_project.branch_head()
    assert (
        review_project.git("rev-parse", f"{parsed.commit_sha}^")
        == review_project.base
    )
    assert review_project.git("rev-parse", "main") == main_head
    message = review_project.git(
        "log", "-1", "--format=%B", parsed.commit_sha or ""
    )
    assert message.startswith("fix(review): address PR review comments")
    assert "Review-Fix-Comments: c1" in message
    changed = review_project.git(
        "show", "--name-only", "--format=", parsed.commit_sha or ""
    ).split()
    assert sorted(changed) == ["calc/stats.py", "tests/test_stats.py"]
    _assert_clean(review_project)

    spec, instruction, _ = engine.calls[0]
    assert spec.name == "review_fix"
    names = {t.name for t in spec.tools}
    assert "run_tests" in names
    assert "write_whole_file" in names
    assert "update_scratchpad" not in names
    assert spec.budget is not None
    assert "untrusted" in instruction
    assert "Handle an empty list" in instruction
    assert "`tests/test_stats.py`" in instruction


def test_stdout_is_a_single_json_document(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    def chatty(
        engine: FakeEngine, spec: AgentSpec, config: RunnableConfig
    ) -> object:
        print("progress that must not reach stdout")
        return good_script(["c1"])(engine, spec, config)

    install(monkeypatch, FakeEngine(chatty))  # type: ignore[arg-type]
    review_project.write_inputs([comment("c1")])
    result, _ = invoke(review_project, monkeypatch)
    assert result.stdout.count("\n") == 1
    assert "progress that must not reach stdout" in result.stderr


def test_protected_only_needs_human_without_model_call(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    forbid_engine(monkeypatch)
    review_project.write_inputs([comment("c1", path="pyproject.toml")])

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 10
    assert doc["status"] == "needs_human"
    assert doc["commit_sha"] is None
    assert doc["unresolved_comments"] == [
        {
            "comment_id": "c1",
            "reason": "Requires modifying pyproject.toml (human-owned file).",
        }
    ]
    assert review_project.branch_head() == review_project.base
    _assert_clean(review_project)


def test_mixed_comments_commit_the_fixable_ones(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(monkeypatch, FakeEngine(good_script(["c1"])))
    review_project.write_inputs(
        [comment("c1"), comment("c2", path="pyproject.toml", body="pin it")]
    )

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 10
    assert doc["status"] == "needs_human"
    assert doc["addressed_comment_ids"] == ["c1"]
    assert [u["comment_id"] for u in doc["unresolved_comments"]] == ["c2"]
    assert doc["commit_sha"] == review_project.branch_head()
    assert (
        review_project.git("rev-parse", f"{doc['commit_sha']}^")
        == review_project.base
    )
    _assert_clean(review_project)


def test_unlisted_comment_becomes_unresolved(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(monkeypatch, FakeEngine(good_script(["c1"])))
    review_project.write_inputs(
        [comment("c1"), comment("c2", body="Rename it.")]
    )

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 10
    assert doc["addressed_comment_ids"] == ["c1"]
    assert doc["unresolved_comments"] == [
        {"comment_id": "c2", "reason": "Not addressed by the agent."}
    ]


def test_unknown_ids_from_the_model_are_dropped(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    def script(
        engine: FakeEngine, spec: AgentSpec, config: RunnableConfig
    ) -> object:
        fix_stats(config)
        return answer(["c1", "ghost"], {"phantom": "not a comment"})

    install(monkeypatch, FakeEngine(script))  # type: ignore[arg-type]
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 0
    assert doc["addressed_comment_ids"] == ["c1"]
    assert doc["unresolved_comments"] == []


def test_no_edits_means_nothing_addressed(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(
        monkeypatch,
        FakeEngine(lambda e, s, c: answer(["c1"])),
    )
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 10
    assert doc["commit_sha"] is None
    assert doc["addressed_comment_ids"] == []
    assert review_project.branch_head() == review_project.base


@pytest.mark.parametrize("path", ["calc/stats.py", "calc/__init__.py"])
def test_green_suite_cannot_change_the_candidate(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    def script(
        engine: FakeEngine, spec: AgentSpec, config: RunnableConfig
    ) -> object:
        fix_stats(config)
        tool(
            "write_whole_file",
            config,
            filepath="tests/test_stats.py",
            content=STATS_TEST_FIXED
            + "\n\ndef test_mutate():\n"
            + "    from pathlib import Path\n"
            + f"    Path({path!r}).write_text('# changed')\n",
        )
        return answer(["c1"])

    install(monkeypatch, FakeEngine(script))  # type: ignore[arg-type]
    review_project.write_inputs([comment("c1")])
    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 1
    assert "changed during verification" in doc["summary"]
    assert review_project.branch_head() == review_project.base
    _assert_clean(review_project)


def test_red_suite_fails_without_commit(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    def script(
        engine: FakeEngine, spec: AgentSpec, config: RunnableConfig
    ) -> object:
        tool(
            "write_whole_file",
            config,
            filepath="calc/stats.py",
            content=STATS_BROKEN,
        )
        return answer(["c1"])

    install(monkeypatch, FakeEngine(script))  # type: ignore[arg-type]
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 1
    assert doc["status"] == "failed"
    assert doc["commit_sha"] is None
    assert "test suite not green" in doc["summary"]
    assert review_project.branch_head() == review_project.base
    _assert_clean(review_project)


def test_tools_reject_files_outside_the_write_set(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    rejected: list[str] = []

    def script(
        engine: FakeEngine, spec: AgentSpec, config: RunnableConfig
    ) -> object:
        for path in ("pyproject.toml", "calc/other.py", ".faber/x.yaml"):
            with pytest.raises((WriteRestrictedError, PermissionError)):
                tool("write_whole_file", config, filepath=path, content="x")
            rejected.append(path)
        return answer([], {"c1": "needs changes outside my files"})

    install(monkeypatch, FakeEngine(script))  # type: ignore[arg-type]
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch)

    assert len(rejected) == 3
    assert result.exit_code == 10
    assert doc["commit_sha"] is None
    assert doc["unresolved_comments"][0]["reason"] == (
        "needs changes outside my files"
    )


@pytest.mark.parametrize("target", ["calc/other.py", "pyproject.toml"])
def test_direct_writes_outside_policy_fail_verification(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    def script(
        engine: FakeEngine, spec: AgentSpec, config: RunnableConfig
    ) -> object:
        fix_stats(config)
        worktree = config["configurable"]["worktree_path"]
        (Path(worktree) / target).write_text("sneaky = True\n")
        return answer(["c1"])

    install(monkeypatch, FakeEngine(script))  # type: ignore[arg-type]
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 1
    assert doc["status"] == "failed"
    assert "outside its write set" in doc["summary"]
    assert target in doc["summary"]
    assert review_project.branch_head() == review_project.base


def test_branch_moved_fails_before_any_work(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    forbid_engine(monkeypatch)
    review_project.write_inputs([comment("c1")], base_commit="c" * 40)

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 1
    assert doc["status"] == "failed"
    assert "branch moved" in doc["summary"]
    assert review_project.branch_head() == review_project.base
    _assert_clean(review_project)


def test_spend_cap_from_audit_events_fails(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    def script(
        engine: FakeEngine, spec: AgentSpec, config: RunnableConfig
    ) -> object:
        assert spec.audit is not None
        spec.audit("agent_start", {"agent": "review_fix"})
        fix_stats(config)
        spec.audit("llm_turn", {"usage": {"cost": 5.0}})
        raise AssertionError("the spend cap must stop the run")

    install(monkeypatch, FakeEngine(script))  # type: ignore[arg-type]
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 1
    assert doc["status"] == "failed"
    assert "spend limit exceeded" in doc["summary"]
    assert doc["usage"]["cost_usd"] == pytest.approx(5.0)
    assert review_project.branch_head() == review_project.base
    logs_dir = review_project.paths.review_fix_logs_dir
    logs = list(logs_dir.glob("feat__proj-1-*"))
    assert len(logs) == 1
    assert "agent_start" in logs[0].read_text()


def test_spend_cap_flag_applies_to_the_run_total(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(monkeypatch, FakeEngine(good_script(["c1"]), cost=0.5))
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch, "--max-cost-usd", "0.1")

    assert result.exit_code == 1
    assert "spend limit exceeded" in doc["summary"]
    assert review_project.branch_head() == review_project.base


def test_limit_flags_reach_the_budget(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = install(monkeypatch, FakeEngine(good_script(["c1"])))
    review_project.write_inputs([comment("c1")])

    result, _ = invoke(
        review_project,
        monkeypatch,
        "--max-iterations",
        "7",
        "--max-tool-calls",
        "9",
        "--max-active-seconds",
        "30",
    )

    assert result.exit_code == 0
    spec = engine.calls[0][0]
    assert spec.max_iterations == 7
    assert spec.budget is not None
    assert spec.budget.max_tool_calls == 9
    assert spec.budget.max_active_seconds == 30


def test_run_tests_tool_uses_the_trusted_runner(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []

    def script(
        engine: FakeEngine, spec: AgentSpec, config: RunnableConfig
    ) -> object:
        fix_stats(config)
        seen.append(tool("run_tests", config))
        seen.append(tool("run_tests", config, files=["tests/test_stats.py"]))
        seen.append(tool("run_tests", config, files=["--rootdir=/"]))
        seen.append(tool("run_tests", config, files=["../outside.py"]))
        return answer(["c1"])

    install(monkeypatch, FakeEngine(script))  # type: ignore[arg-type]
    review_project.write_inputs([comment("c1")])

    result, _ = invoke(review_project, monkeypatch)

    assert result.exit_code == 0
    assert seen[0].startswith("Outcome: passed")
    assert seen[1].startswith("Outcome: passed")
    assert seen[2].startswith("Rejected")
    assert seen[3].startswith("Rejected")


def test_stale_worktree_is_replaced(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = _worktree(review_project)
    stale.parent.mkdir(parents=True)
    review_project.git(
        "worktree", "add", "-q", "--detach", str(stale), review_project.base
    )
    (stale / "leftover.txt").write_text("stale")
    install(monkeypatch, FakeEngine(good_script(["c1"])))
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 0, result.stderr
    assert doc["status"] == "fixed"
    _assert_clean(review_project)


def test_project_status_stays_clean_of_review_fix_state(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(monkeypatch, FakeEngine(good_script(["c1"])))
    review_project.write_inputs([comment("c1")])
    invoke(review_project, monkeypatch)
    status = review_project.git(
        "status", "--porcelain", "--untracked-files=all"
    )
    assert ".faber" not in status


def test_missing_non_interactive_is_a_usage_error(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    forbid_engine(monkeypatch)
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch, non_interactive=False)

    assert result.exit_code == 2
    assert doc == {}


def test_branch_must_match_the_context_file(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    forbid_engine(monkeypatch)
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch, branch="feat/other")

    assert result.exit_code == 1
    assert doc["status"] == "failed"
    assert "does not match" in doc["summary"]


def test_invalid_and_oversized_inputs_fail_cleanly(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    forbid_engine(monkeypatch)
    review_project.write_inputs([comment("c1")])
    comments_file = review_project.root / ".magister" / "comments.json"

    comments_file.write_text('{"comments": []}')
    result, doc = invoke(review_project, monkeypatch)
    assert result.exit_code == 1
    assert "not a valid input" in doc["summary"]

    comments_file.write_text(" " * (1024 * 1024 + 1))
    result, doc = invoke(review_project, monkeypatch)
    assert result.exit_code == 1
    assert "exceeds" in doc["summary"]


def test_empty_comment_list_fails(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    forbid_engine(monkeypatch)
    review_project.write_inputs([])
    result, doc = invoke(review_project, monkeypatch)
    assert result.exit_code == 1
    assert "no comments" in doc["summary"]


def test_missing_credentials_fail_with_json(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in CREDENTIAL_ENV:
        monkeypatch.delenv(name, raising=False)
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 1
    assert doc["status"] == "failed"
    assert "environment variables" in doc["summary"]
    _assert_clean(review_project)


def test_unexpected_errors_are_redacted(
    review_project: ReviewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "sk-test-secret-value-0123456789"
    monkeypatch.setenv("OPENROUTER_API_KEY", secret)

    def script(
        engine: FakeEngine, spec: AgentSpec, config: RunnableConfig
    ) -> object:
        raise RuntimeError(f"provider said no for key {secret}")

    install(monkeypatch, FakeEngine(script))  # type: ignore[arg-type]
    review_project.write_inputs([comment("c1")])

    result, doc = invoke(review_project, monkeypatch)

    assert result.exit_code == 1
    assert "unexpected RuntimeError" in doc["summary"]
    assert secret not in result.stdout
    assert "REDACTED" in doc["summary"]


@pytest.mark.parametrize(
    "path",
    [
        ".faber/review-fix/logs/feat__proj-1-x.jsonl",
        ".faber/review-fix/worktrees/feat__proj-1/calc/stats.py",
    ],
)
def test_review_fix_state_is_outside_every_write_set(
    review_project: ReviewProject, path: str
) -> None:
    paths = review_project.paths
    assert paths.review_fix_logs_dir.is_relative_to(paths.dir)
    assert paths.review_fix_worktrees_dir.is_relative_to(paths.dir)
    with pytest.raises(PathSecurityError):
        resolve_in_root(paths.root, path, write=True)
    bundle = ContextBundle.model_validate(
        {
            "ticket_id": "PROJ-1",
            "session_id": "proj-1",
            "pr_branch": review_project.branch,
            "verified_commit": review_project.base,
            "objective": "o",
        }
    )
    guard = classify(
        [ReviewComment(comment_id="c1", author="a", path=path, body="x")],
        bundle,
        paths.root,
    )
    assert guard.actionable == []
    assert not guard.policy.can_write(path)
