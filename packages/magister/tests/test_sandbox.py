from __future__ import annotations

import json
import os
import shlex
from collections.abc import Sequence
from pathlib import Path

import pytest

from magister import process
from magister.sandbox import Sandbox, SandboxError
from pacta import FIXTURES

STATUS = {
    "schema": 1,
    "session_id": "p-1",
    "phase": "awaiting_approval",
    "stop": "gate",
    "gate": {"name": "task_approval", "allowed_actions": ["approve"]},
    "future_field": True,
}


class Runner:
    def __init__(self, *answers: process.Completed) -> None:
        self.answers = list(answers)
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str]) -> process.Completed:
        self.calls.append(list(argv))
        return self.answers.pop(0)

    @property
    def inner(self) -> str:
        return self.calls[-1][-1]


def _sandbox(runner: Runner) -> Sandbox:
    return Sandbox(Path("/srv/repo"), "faber", run=runner)


def test_start_uses_workshop_exec_and_files() -> None:
    runner = Runner(process.Completed(10, json.dumps(STATUS)))
    status = _sandbox(runner).start("p-1", ".magister/p-1/objective.md")
    assert status.gate is not None and status.gate.name == "task_approval"
    argv = runner.calls[0]
    assert argv[:7] == [
        "workshop", "--project", "/srv/repo", "exec", "-I", "faber", "--"
    ]  # fmt: skip
    assert "--objective-file .magister/p-1/objective.md" in runner.inner
    assert "--non-interactive" in runner.inner


@pytest.mark.parametrize(
    "path", ["/etc/passwd", "objective.md", ".magister/../x", ".magister/a b"]
)
def test_only_magister_files_are_passed(path: str) -> None:
    with pytest.raises(SandboxError):
        _sandbox(Runner()).start("p-1", path)


def test_rejects_bad_ids_before_running() -> None:
    runner = Runner()
    with pytest.raises(SandboxError):
        _sandbox(runner).decide("p-1;rm", "task_approval", "approve")
    with pytest.raises(SandboxError):
        _sandbox(runner).decide("p-1", "blocked", "retry", task_id="$(x)")
    assert runner.calls == []


def test_unexpected_exit_or_output_is_an_error() -> None:
    with pytest.raises(SandboxError, match="exited 1"):
        _sandbox(Runner(process.Completed(1, "", "boom"))).resume("p-1")
    with pytest.raises(SandboxError, match="without JSON"):
        _sandbox(Runner(process.Completed(10, "not json"))).resume("p-1")


def test_status_missing_session() -> None:
    runner = Runner(process.Completed(1, "", "session 'p-1' not found"))
    assert _sandbox(runner).status("p-1") is None


def test_sandbox_reads_captured_faber_outputs() -> None:
    # Captured from doctor.export_json(examine(...)) and review-fix's fake
    # engine happy path. Keep the wire format independent of the models.
    doctor = (
        '{"schema": 1, "faber": "0.2.0.e02c430-dirty", "session_id": "s1", '
        '"phase": "planning", "pending_node": null, "log_scope": "all", '
        '"findings": [{"rule": "provider-failure", "severity": "error", '
        '"task_id": null, "title": "LLM provider error: '
        'ProviderError: HTTP 429", "remedy": "Check the provider credential '
        "environment variable and rate limits, or raise "
        'llm.call_deadline_seconds.", '
        '"command": "faber run --resume"}], "tasks": []}'
    )
    review = (
        '{"schema_version":1,"status":"fixed",'
        '"commit_sha":"75ce84f5a605696f3ff3580f22c4572a2bf1ef85",'
        '"summary":"Handled the empty list.","addressed_comment_ids":["c1"],'
        '"unresolved_comments":[],"usage":{"cost_usd":0.01}}'
    )
    sandbox = _sandbox(
        Runner(process.Completed(0, doctor), process.Completed(0, review))
    )
    [finding] = sandbox.doctor("s1").findings
    assert finding.rule == "provider-failure"
    assert finding.command == "faber run --resume"
    result = sandbox.review_fix("feat/proj-1", ".magister/a", ".magister/b")
    assert result.addressed_comment_ids == ["c1"]
    assert result.commit_sha == "75ce84f5a605696f3ff3580f22c4572a2bf1ef85"


def test_review_fix_exit_must_match_status() -> None:
    doc = json.dumps(FIXTURES["review_result"])  # needs_human
    result = _sandbox(Runner(process.Completed(10, doc))).review_fix(
        "feat/p-1", ".magister/p-1/c.json", ".magister/p-1/r.json"
    )
    assert result.status == "needs_human"
    with pytest.raises(SandboxError, match="with exit 0"):
        _sandbox(Runner(process.Completed(0, doc))).review_fix(
            "feat/p-1", ".magister/p-1/c.json", ".magister/p-1/r.json"
        )
    with pytest.raises(SandboxError, match="invalid branch"):
        _sandbox(Runner()).review_fix("../x", ".magister/a", ".magister/b")


def test_children_never_see_magister_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAGISTER_FORGE_TOKEN", "s3cret")
    monkeypatch.setenv("OPENROUTER_API_KEY", "s3cret")
    monkeypatch.setenv("MAGISTER_SOMETHING", "x")
    env = process.child_env()
    assert "MAGISTER_FORGE_TOKEN" not in env
    assert "OPENROUTER_API_KEY" not in env
    assert "MAGISTER_SOMETHING" not in env
    assert env["PATH"] == os.environ["PATH"]
    done = process.run(["env"])
    assert "s3cret" not in done.stdout


def _inner(runner: Runner) -> list[str]:
    # `bash -lc 'cd /project && <argv>'` inside `sh -c`.
    return shlex.split(shlex.split(runner.inner)[2].split("&& ", 1)[1])


def test_faber_command_lines() -> None:
    ok = process.Completed(0, json.dumps({**STATUS, "stop": "finished"}))
    runner = Runner(ok, ok, ok, ok, process.Completed(0, "{}"))
    sandbox = _sandbox(runner)

    sandbox.start("p-1", ".magister/p-1/objective.md")
    assert _inner(runner) == [
        "faber", "run", "-s", "p-1", "--objective-file",
        ".magister/p-1/objective.md", "--non-interactive",
    ]  # fmt: skip
    sandbox.decide(
        "p-1",
        "blocked",
        "retry",
        feedback_file=".magister/p-1/feedback.md",
        task_id="t-1",
    )
    assert _inner(runner) == [
        "faber", "run", "-s", "p-1", "--decision", "retry", "--gate",
        "blocked", "--feedback-file", ".magister/p-1/feedback.md",
        "--task", "t-1",
    ]  # fmt: skip
    sandbox.resume("p-1")
    assert _inner(runner) == [
        "faber", "run", "-s", "p-1", "--non-interactive"
    ]  # fmt: skip
    sandbox.status("p-1")
    assert _inner(runner) == ["faber", "status", "-s", "p-1", "--json"]
    with pytest.raises(SandboxError):
        sandbox.doctor("p-1")
    assert _inner(runner) == [
        "faber", "doctor", "-s", "p-1", "--export", "--json"
    ]  # fmt: skip


def test_maintenance_command_lines() -> None:
    runner = Runner(
        process.Completed(0, ""),
        process.Completed(0, ""),
        process.Completed(0, "0.2.0.abc1234\n"),
        process.Completed(127, "", "faber: not found"),
    )
    sandbox = _sandbox(runner)
    sandbox.reset("p-1")
    assert _inner(runner) == ["faber", "reset", "-s", "p-1", "-y"]
    sandbox.gc()
    assert _inner(runner) == ["faber", "gc", "-y"]
    assert sandbox.versions() == {"faber": "0.2.0.abc1234"}
    assert _inner(runner) == ["faber", "--version"]
    assert sandbox.versions() == {"faber": "missing"}


def test_review_fix_command_line() -> None:
    doc = json.dumps(FIXTURES["review_result"])  # needs_human
    runner = Runner(process.Completed(10, doc))
    _sandbox(runner).review_fix(
        "feat/p-1", ".magister/p-1/c.json", ".magister/p-1/r.json"
    )
    assert _inner(runner) == [
        "faber", "review-fix", "--branch", "feat/p-1",
        "--context-file", ".magister/p-1/c.json",
        "--comments-file", ".magister/p-1/r.json", "--non-interactive",
    ]  # fmt: skip


@pytest.mark.parametrize("code", [2, 11, 127])
def test_review_fix_unexpected_exit_is_an_error(code: int) -> None:
    doc = json.dumps(FIXTURES["review_result"])
    with pytest.raises(SandboxError, match=f"review-fix exited {code}"):
        _sandbox(Runner(process.Completed(code, doc))).review_fix(
            "feat/p-1", ".magister/a", ".magister/b"
        )
