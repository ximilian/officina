from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from faber import cli
from faber.cli import app
from faber.paths import ProjectPaths
from faber.session import master_config
from faber.state import ArchitecturePlan, TestPlan
from tests.conftest import (
    LAUNCH_FAILURE,
    cli_suite,
    conflicting_builds,
    git,
    keep_both_sides,
)

runner = CliRunner()
SECRET = "sk-headless-secret-value-0123456789"


def _forbid_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("a headless run must never prompt")

    monkeypatch.setattr("questionary.select", refuse)
    monkeypatch.setattr("questionary.text", refuse)


@pytest.fixture
def headless(
    project: ProjectPaths, fake_suite, monkeypatch: pytest.MonkeyPatch
) -> ProjectPaths:
    cli_suite(monkeypatch, project, fake_suite)
    _forbid_prompts(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    return project


def _start(*extra: str, sid: str = "hl") -> Any:
    return runner.invoke(
        app, ["run", "-s", sid, "-o", "Add", "--non-interactive", *extra]
    )


def _doc(result: Any) -> dict[str, Any]:
    document = json.loads(result.stdout)
    assert document["schema"] == 1
    assert SECRET not in result.output
    return document


def _decide(action: str, sid: str = "hl", *extra: str) -> Any:
    return runner.invoke(app, ["run", "-s", sid, "--decision", action, *extra])


def _checkpoint(project: ProjectPaths, sid: str) -> str:
    with cli._open(project, with_llm=False) as (_rt, graphs, _saver):
        snapshot = graphs.master.get_state(master_config(sid))
        return snapshot.config["configurable"]["checkpoint_id"]


def _decisions(project: ProjectPaths, sid: str) -> list[dict[str, Any]]:
    path = project.session_logs(sid) / "master.jsonl"
    events = [json.loads(line) for line in path.read_text().splitlines()]
    return [e for e in events if e.get("event") == "human_decision"]


def test_non_interactive_stops_at_plan_gate_with_json(
    headless: ProjectPaths,
) -> None:
    result = _start()
    assert result.exit_code == 10, result.output
    document = _doc(result)
    assert document["stop"] == "gate"
    assert document["active_node"] == "gate_human_task_approval"
    gate = document["gate"]
    assert gate["name"] == "task_approval" and gate["headless"] is True
    assert gate["allowed_actions"] == ["approve", "reject", "abort"]
    ArchitecturePlan.model_validate(gate["payload"]["plan"])
    for plan in gate["payload"]["test_plans"]:
        TestPlan.model_validate(plan)
    assert document["integration"] is None


def test_status_json_at_each_headless_gate(headless: ProjectPaths) -> None:
    assert _start().exit_code == 10
    result = runner.invoke(app, ["status", "-s", "hl", "--json"])
    assert result.exit_code == 0, result.output
    before = _doc(result)
    assert before["gate"]["name"] == "task_approval"

    assert _decide("approve").exit_code == 10
    result = runner.invoke(app, ["status", "--json"])
    after = _doc(result)
    assert after["gate"]["name"] == "integration"
    assert after["gate"]["allowed_actions"] == ["approve", "abort"]
    payload = after["gate"]["payload"]
    assert payload["verified_commit"] == after["integration"]["verified_commit"]
    assert payload["merged"] == ["t-add"] and payload["worktree"]
    assert [t["status"] for t in after["tasks"]] == ["completed"]
    assert after["usage"]["cost_usd"] >= 0


def test_status_json_is_read_only(headless: ProjectPaths) -> None:
    assert _start().exit_code == 10
    before = _checkpoint(headless, "hl")
    runner.invoke(app, ["status", "--json"])
    assert _checkpoint(headless, "hl") == before


def test_integration_approve_finishes(headless: ProjectPaths) -> None:
    _start()
    _decide("approve")
    verified = _doc(runner.invoke(app, ["status", "--json"]))["integration"][
        "verified_commit"
    ]
    result = _decide("approve")
    assert result.exit_code == 0, result.output
    document = _doc(result)
    assert document["stop"] == "finished" and document["phase"] == "completed"
    assert document["integration"]["verified_commit"] == verified


def test_abort_exits_13(headless: ProjectPaths) -> None:
    _start()
    result = _decide("abort")
    assert result.exit_code == 13, result.output
    assert _doc(result)["stop"] == "aborted"


@pytest.mark.parametrize("gate", ["merge_conflict", "verification"])
def test_interactive_gates_accept_only_abort(
    headless: ProjectPaths, gate: str
) -> None:
    _start()
    _decide("approve")
    node = f"gate_human_{gate}"
    routing = {
        "merge_conflict": "reconciliation_agent",
        "verification": "final_verification",
    }
    with cli._open(headless, with_llm=False) as (_rt, graphs, _saver):
        graphs.master.update_state(
            master_config("hl"), {"route": node}, as_node=routing[gate]
        )
    before = _checkpoint(headless, "hl")
    assert _decide("retry").exit_code == 2
    assert _decide("resume").exit_code == 2
    assert _checkpoint(headless, "hl") == before

    result = _decide("abort", "hl", "--gate", gate)
    assert result.exit_code == 13, result.output
    assert _doc(result)["stop"] == "aborted"


def test_conflict_is_resolved_and_reviewed_headlessly(
    headless: ProjectPaths, fake_suite
) -> None:
    fake_suite.ops = ("add", "mul")
    conflicting_builds(fake_suite)
    keep_both_sides(fake_suite, "# review\n" * 450 + "# end\n")
    _start()
    stopped = _doc(_decide("approve"))["gate"]
    assert stopped["name"] == "merge_conflict"
    assert stopped["allowed_actions"] == ["resume", "resolve", "abort"]
    assert "calc/registry.py" in stopped["payload"]["hunks"]
    assert _decide("resume").exit_code == 2

    result = _decide("resolve")
    assert result.exit_code == 10, result.output
    gate = _doc(result)["gate"]
    assert gate["name"] == "conflict_resolution" and gate["headless"] is True
    assert gate["allowed_actions"] == ["approve", "reject", "abort"]
    assert gate["payload"]["outcome"] == "passed"
    assert "VERSION" in gate["payload"]["diff"]
    assert len(gate["payload"]["diff"]) > 4000
    assert "+# end" in gate["payload"]["diff"]

    result = _decide("approve", "hl", "--gate", "conflict_resolution")
    assert result.exit_code == 10, result.output
    assert _doc(result)["gate"]["name"] == "integration"


def test_paused_setup_is_resumed_headlessly(
    headless: ProjectPaths, runner_faults
) -> None:
    runner_faults.anywhere = True
    runner_faults.infra_on = {1}
    _start()
    gate = _doc(_decide("approve"))["gate"]
    assert gate["name"] == "merge_conflict"
    assert gate["payload"]["kind"] == "verification_paused"
    assert "resume" in gate["allowed_actions"]

    result = _decide("resume", "hl", "--gate", "merge_conflict")

    assert result.exit_code == 10, result.output
    assert _doc(result)["gate"]["name"] == "integration"


def test_paused_setup_is_replanned_headlessly(
    headless: ProjectPaths, fake_suite, runner_faults, tmp_path: Path
) -> None:
    runner_faults.anywhere = True
    runner_faults.infra_on = {1}
    _start()
    gate = _doc(_decide("approve"))["gate"]
    assert gate["allowed_actions"] == ["resume", "replan", "abort"]
    assert LAUNCH_FAILURE in gate["payload"]["details"]

    before = _checkpoint(headless, "hl")
    assert _decide("replan").exit_code == 2
    assert _checkpoint(headless, "hl") == before

    result = _decide(
        "replan",
        "hl",
        "--gate",
        "merge_conflict",
        "--feedback-file",
        _feedback(tmp_path, "keep the stubs out of the registry"),
    )

    assert result.exit_code == 10, result.output
    assert _doc(result)["gate"]["name"] == "task_approval"
    architect = [c for c in fake_suite.calls if c[0] == "software_architect"]
    assert "keep the stubs out of the registry" in architect[-1][1]
    assert LAUNCH_FAILURE in architect[-1][1]
    assert _doc(_decide("approve"))["gate"]["name"] == "integration"


def test_replan_is_not_offered_at_other_conflicts(
    headless: ProjectPaths, fake_suite, tmp_path: Path
) -> None:
    fake_suite.ops = ("add", "mul")
    conflicting_builds(fake_suite)
    _start()
    gate = _doc(_decide("approve"))["gate"]
    assert "replan" not in gate["allowed_actions"]
    before = _checkpoint(headless, "hl")
    result = _decide(
        "replan", "hl", "--feedback-file", _feedback(tmp_path, "try again")
    )
    assert result.exit_code == 2
    assert _checkpoint(headless, "hl") == before


def test_aborted_status_says_why(headless: ProjectPaths) -> None:
    root = headless.root
    (root / "tests" / "conftest.py").write_text("import removed_module\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "stale conftest")
    _start()

    result = _decide("approve")

    assert result.exit_code == 13, result.output
    error = _doc(result)["error"]
    assert "cannot run" in error and "removed_module" in error


def test_reject_reruns_architect_with_feedback(
    headless: ProjectPaths, fake_suite, tmp_path: Path
) -> None:
    _start()
    feedback = tmp_path / "feedback.md"
    feedback.write_text("split it in two\n")
    result = _decide("reject", "hl", "--feedback-file", str(feedback))
    assert result.exit_code == 10, result.output
    assert _doc(result)["gate"]["name"] == "task_approval"
    architect = [c for c in fake_suite.calls if c[0] == "software_architect"]
    assert [c[1] for c in architect][-1] == "split it in two"
    assert len(_decisions(headless, "hl")) == 1


def test_reject_needs_feedback_file(headless: ProjectPaths) -> None:
    _start()
    before = _checkpoint(headless, "hl")
    assert _decide("reject").exit_code == 2
    assert _checkpoint(headless, "hl") == before


def test_wrong_gate_or_action_leaves_state_untouched(
    headless: ProjectPaths,
) -> None:
    _start()
    before = _checkpoint(headless, "hl")
    assert _decide("approve", "hl", "--gate", "integration").exit_code == 2
    assert _decide("resume").exit_code == 2
    assert _decide("retry").exit_code == 2
    assert _decide("bogus").exit_code == 2
    assert _checkpoint(headless, "hl") == before


def test_decision_needs_a_headless_gate_and_a_session(
    headless: ProjectPaths,
) -> None:
    assert _decide("approve", "never-started").exit_code == 2
    _start()
    _decide("approve")
    _decide("approve")
    before = _checkpoint(headless, "hl")
    assert _decide("approve").exit_code == 2
    assert _checkpoint(headless, "hl") == before


def test_decision_replay_after_interruption(
    headless: ProjectPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start()
    import faber.session as session

    original = session.continue_master

    def die(*_a: object, **_k: object) -> None:
        raise RuntimeError("killed")

    monkeypatch.setattr(session, "continue_master", die)
    result = _decide("approve")
    assert result.exit_code == 1 and isinstance(result.exception, RuntimeError)
    monkeypatch.setattr(session, "continue_master", original)

    result = runner.invoke(app, ["run", "-s", "hl", "--non-interactive"])
    assert result.exit_code == 10, result.output
    assert _doc(result)["gate"]["name"] == "integration"
    plan_decisions = [
        e for e in _decisions(headless, "hl") if e["gate"].endswith("approval")
    ]
    assert len(plan_decisions) == 1
    again = runner.invoke(app, ["run", "-s", "hl", "--non-interactive"])
    assert again.exit_code == 10
    assert len(_decisions(headless, "hl")) == 1


def test_blocked_tasks_exit_11(headless: ProjectPaths, fake_suite) -> None:
    fake_suite.build_failures["t-add"] = 10
    _start()
    result = _decide("approve")
    assert result.exit_code == 11, result.output
    document = _doc(result)
    assert document["stop"] == "blocked"
    assert [t["status"] for t in document["tasks"]] == ["blocked"]


def test_environment_failure_exit_12(
    headless: ProjectPaths, fake_suite, runner_faults
) -> None:
    fake_suite.run_tests = False
    runner_faults.infra_on = {1}
    _start()
    result = _decide("approve")
    assert result.exit_code == 12, result.output
    assert _doc(result)["stop"] == "environment"


def _block(fake_suite) -> dict[str, Any]:
    fake_suite.build_failures["t-add"] = 10
    _start()
    result = _decide("approve")
    assert result.exit_code == 11, result.output
    return _doc(result)


def _feedback(tmp_path: Path, text: str) -> str:
    path = tmp_path / "feedback.md"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_blocked_stop_lists_tasks_and_actions(
    headless: ProjectPaths, fake_suite
) -> None:
    document = _block(fake_suite)
    assert document["gate"] is None
    [entry] = document["blocked"]
    assert entry["task_id"] == "t-add"
    assert "retry" in entry["allowed_actions"]
    assert "abort" in entry["allowed_actions"]
    assert "sync-base" not in entry["allowed_actions"]
    assert entry["reason"]
    status = _doc(runner.invoke(app, ["status", "--json"]))
    assert status["blocked"] == document["blocked"]


def test_blocked_retry_resumes_to_integration(
    headless: ProjectPaths, fake_suite, tmp_path: Path
) -> None:
    _block(fake_suite)
    fake_suite.build_failures["t-add"] = 0
    result = _decide(
        "retry",
        "hl",
        "--gate",
        "blocked",
        "--task",
        "t-add",
        "--feedback-file",
        _feedback(tmp_path, "check the edge case"),
    )
    assert result.exit_code == 10, result.output
    document = _doc(result)
    assert document["gate"]["name"] == "integration"
    assert document["blocked"] == []


def test_blocked_replan_returns_to_plan_gate(
    headless: ProjectPaths, fake_suite, tmp_path: Path
) -> None:
    _block(fake_suite)
    result = _decide(
        "replan", "hl", "--feedback-file", _feedback(tmp_path, "split it")
    )
    assert result.exit_code == 10, result.output
    assert _doc(result)["gate"]["name"] == "task_approval"
    architect = [c for c in fake_suite.calls if c[0] == "software_architect"]
    assert "split it" in architect[-1][1]


def test_blocked_abort_fails_the_task(
    headless: ProjectPaths, fake_suite
) -> None:
    _block(fake_suite)
    result = _decide("abort", "hl", "--gate", "blocked")
    assert result.exit_code == 13, result.output
    document = _doc(result)
    assert document["stop"] == "aborted"
    assert document["blocked"] == []
    assert [t["status"] for t in document["tasks"]] == ["failed"]


@pytest.mark.parametrize(
    "extra",
    [
        ("bogus",),
        ("sync-base",),
        ("retry", "--task", "t-other"),
        ("retry", "--gate", "integration"),
        ("approve",),
    ],
)
def test_bad_blocked_decision_leaves_state_untouched(
    headless: ProjectPaths, fake_suite, extra: tuple[str, ...]
) -> None:
    _block(fake_suite)
    before = _checkpoint(headless, "hl")
    result = _decide(extra[0], "hl", *extra[1:])
    assert result.exit_code == 2, result.output
    assert _checkpoint(headless, "hl") == before


def _block_both(fake_suite) -> dict[str, Any]:
    fake_suite.ops = ("add", "mul")
    fake_suite.disjoint = True
    fake_suite.register_in_registry = False
    fake_suite.build_failures.update({"t-add": 10, "t-mul": 10})
    _start()
    result = _decide("approve")
    assert result.exit_code == 11, result.output
    return _doc(result)


def _child_checkpoints(project: ProjectPaths, sid: str) -> dict[str, str]:
    from faber.graph import thread_config
    from faber.session import list_blocked_tasks

    with cli._open(project, with_llm=False) as (_rt, graphs, saver):
        return {
            b.task_id: graphs.task.get_state(thread_config(b.thread_id)).config[
                "configurable"
            ]["checkpoint_id"]
            for b in list_blocked_tasks(graphs, saver, sid)
        }


def test_several_blocked_tasks_need_task(
    headless: ProjectPaths, fake_suite
) -> None:
    document = _block_both(fake_suite)
    assert sorted(b["task_id"] for b in document["blocked"]) == [
        "t-add",
        "t-mul",
    ]
    before = (_checkpoint(headless, "hl"), _child_checkpoints(headless, "hl"))
    result = _decide("abort", "hl", "--gate", "blocked")
    assert result.exit_code == 2
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "pass --task" in plain
    assert (
        _checkpoint(headless, "hl"),
        _child_checkpoints(headless, "hl"),
    ) == before


def test_targeted_blocked_decision_leaves_others_blocked(
    headless: ProjectPaths, fake_suite
) -> None:
    _block_both(fake_suite)
    untouched = _child_checkpoints(headless, "hl")["t-mul"]
    fake_suite.build_failures["t-add"] = 0
    result = _decide("retry", "hl", "--task", "t-add")
    assert result.exit_code == 11, result.output
    document = _doc(result)
    assert [b["task_id"] for b in document["blocked"]] == ["t-mul"]
    status = {t["id"]: t["status"] for t in document["tasks"]}
    assert status == {"t-add": "completed", "t-mul": "blocked"}
    assert _child_checkpoints(headless, "hl")["t-mul"] == untouched
    builds = [c[1] for c in fake_suite.calls if c[0] == "builder"]
    assert builds.count("t-mul") == builds.count("t-add") - 1


def test_interrupted_agent_needs_explicit_retry(
    headless: ProjectPaths, fake_suite
) -> None:
    original = fake_suite.builder
    builds: list[str] = []

    def flaky(*args: Any, **kwargs: Any) -> Any:
        builds.append("x")
        run = original(*args, **kwargs)
        if len(builds) == 1:
            raise TimeoutError("provider timed out")
        return run

    fake_suite.builder = flaky
    _start()
    document = _doc(_decide("approve"))
    [entry] = document["blocked"]
    assert entry["recovery"] == "uncertain_operation"
    assert entry["allowed_actions"] == ["retry", "abort"]
    before = (_checkpoint(headless, "hl"), _child_checkpoints(headless, "hl"))
    result = _decide("resume", "hl", "--task", "t-add")
    assert result.exit_code == 2
    assert (
        _checkpoint(headless, "hl"),
        _child_checkpoints(headless, "hl"),
    ) == before
    assert len(builds) == 1
    result = _decide("retry", "hl", "--task", "t-add")
    assert result.exit_code == 10, result.output
    assert _doc(result)["gate"]["name"] == "integration"
    assert len(builds) == 2


def test_task_option_only_at_blocked_gate(headless: ProjectPaths) -> None:
    _start()
    before = _checkpoint(headless, "hl")
    assert _decide("approve", "hl", "--task", "t-add").exit_code == 2
    assert _checkpoint(headless, "hl") == before
    result = runner.invoke(app, ["run", "-s", "hl", "--task", "t-add"])
    assert result.exit_code == 2


def test_environment_resume_reverifies(
    headless: ProjectPaths, fake_suite, runner_faults
) -> None:
    fake_suite.run_tests = False
    runner_faults.infra_on = {1}
    _start()
    document = _doc(_decide("approve"))
    [entry] = document["blocked"]
    assert entry["allowed_actions"] == ["resume", "abort"]
    result = _decide("resume", "hl", "--gate", "blocked")
    assert result.exit_code == 10, result.output
    assert _doc(result)["gate"]["name"] == "integration"


def test_doctor_json_is_one_redacted_document(
    headless: ProjectPaths, fake_suite
) -> None:
    fake_suite.roadblocks["t-add"] = (
        "environment",
        f"fixture leaks {SECRET} from {headless.root}/conftest.py",
    )
    _start()
    assert _decide("approve").exit_code == 12
    result = runner.invoke(app, ["doctor", "-s", "hl", "--export", "--json"])
    assert result.exit_code == 0, result.output
    document = json.loads(result.stdout)
    assert document["schema"] == 1
    assert document["session_id"] == "hl"
    [task] = document["tasks"]
    assert task["id"] == "t-add" and task["status"] == "blocked"
    assert "fixture leaks [REDACTED:OPENAI_API_KEY]" in task["blocker"]
    assert SECRET not in result.output
    assert str(headless.root) not in result.stdout
    assert not list(headless.session_logs("hl").glob("doctor-*"))
    conflict = runner.invoke(app, ["doctor", "--json", "-o", "-"])
    assert conflict.exit_code == 2


def test_objective_file(headless: ProjectPaths, tmp_path: Path) -> None:
    objective = tmp_path / "objective.md"
    objective.write_text("  Add operations\n", encoding="utf-8")
    args = ["run", "-s", "of", "--objective-file", str(objective)]
    result = runner.invoke(app, [*args, "--non-interactive"])
    assert result.exit_code == 10, result.output
    assert _doc(result)["objective"] == "Add operations"

    again = runner.invoke(app, args)
    assert again.exit_code == 1 and "already exists" in again.output


@pytest.mark.parametrize(
    ("content", "message"),
    [("  \n", "is empty"), ("x" * (64 * 1024 + 1), "larger than 64 KiB")],
)
def test_objective_file_rejects_bad_content(
    headless: ProjectPaths, tmp_path: Path, content: str, message: str
) -> None:
    objective = tmp_path / "objective.md"
    objective.write_text(content, encoding="utf-8")
    result = runner.invoke(
        app, ["run", "-s", "of", "--objective-file", str(objective)]
    )
    assert result.exit_code == 2
    assert message in result.output


def test_objective_file_conflicts_with_objective(
    headless: ProjectPaths, tmp_path: Path
) -> None:
    objective = tmp_path / "objective.md"
    objective.write_text("Add", encoding="utf-8")
    result = runner.invoke(
        app, ["run", "-o", "x", "--objective-file", str(objective)]
    )
    assert result.exit_code == 2 and "mutually exclusive" in result.output


def test_non_interactive_requires_session_and_objective(
    headless: ProjectPaths,
) -> None:
    result = runner.invoke(app, ["run", "--non-interactive"])
    assert result.exit_code == 1 and "no session given" in result.output
    result = runner.invoke(app, ["run", "-s", "new", "--non-interactive"])
    assert result.exit_code == 1 and "objective is required" in result.output
