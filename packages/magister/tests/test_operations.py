from __future__ import annotations

import json
from pathlib import Path

import pytest

from magister.adapters.base import ForgeComment
from magister.git import GitError
from magister.operations import Denied, human_text, session_id_for
from magister.sandbox import SandboxError
from magister.store import Status
from magister.tools import build_tools
from pacta import (
    ContextBundle,
    ReviewComments,
    ReviewResult,
)
from tests.conftest import World, event
from tests.core_fakes import (
    READY_BODY,
    STRANGER,
    commit_file,
    git,
    plan_payload,
    status,
)

SID = "proj-1"


def _start(world: World, *, overlap: bool = False) -> dict:
    world.tracker.add("PROJ-1")
    world.sandbox.answers.append(
        status(
            SID,
            "gate",
            gate="task_approval",
            payload=plan_payload(overlap=overlap),
        )
    )
    return world.magister.start(event("run PROJ-1"), "PROJ-1")


def _to_integration(world: World) -> str:
    _start(world)
    verified = commit_file(
        world.clone, "src/billing/export.py", "x = 1\n", "feat"
    )
    git(world.clone, "checkout", "-q", "main~0")
    world.sandbox.answers.append(
        status(SID, "gate", gate="integration", verified=verified)
    )
    world.magister.decide_plan(event("approve"), "PROJ-1", "approve")
    return verified


# ------------------------------------------------------------- intake


def test_start_writes_the_ticket_verbatim(world: World) -> None:
    result = _start(world)
    assert result["status"] == "plan_review"
    [(sid, objective)] = world.sandbox.starts
    assert sid == SID
    assert objective == "Invoice CSV export\n\n" + READY_BODY.strip() + "\n"
    session = world.store.get("PROJ-1")
    assert session is not None and session.pr_branch == "feat/proj-1"
    assert ("PROJ-1", "in_progress") in world.tracker.transitions
    assert "task_approval" in world.chat.text()


def test_only_approvers_start(world: World) -> None:
    world.tracker.add("PROJ-1")
    with pytest.raises(Denied, match="not allowed"):
        world.magister.start(event("run PROJ-1", sender=STRANGER), "PROJ-1")
    assert world.store.get("PROJ-1") is None


def test_ticket_without_criteria_is_refused(world: World) -> None:
    world.tracker.add("PROJ-1", body="Make billing better.")
    with pytest.raises(Denied, match="acceptance criteria"):
        world.magister.start(event("run PROJ-1"), "PROJ-1")
    assert not world.sandbox.starts


def test_bdd_scenarios_count_as_criteria(world: World) -> None:
    world.tracker.add(
        "PROJ-1",
        body="Export.\n\nGiven no invoices\nWhen exported\nThen header",
    )
    world.sandbox.answers.append(status(SID, "gate", gate="task_approval"))
    world.magister.start(event("run PROJ-1"), "PROJ-1")
    assert world.sandbox.starts


def test_duplicate_and_busy_are_refused(world: World) -> None:
    _start(world)
    with pytest.raises(Denied, match="already has a session"):
        world.magister.start(event("run PROJ-1"), "PROJ-1")
    world.tracker.add("PROJ-2")
    with pytest.raises(Denied, match="project busy"):
        world.magister.start(event("run PROJ-2"), "PROJ-2")


def test_restart_only_after_abort(world: World) -> None:
    _start(world)
    with pytest.raises(Denied):
        world.magister.start(event("run PROJ-1"), "PROJ-1", restart=True)
    world.sandbox.answers.append(status(SID, "aborted"))
    world.magister.decide_plan(event("abort"), "PROJ-1", "abort")
    world.sandbox.answers.append(status(SID, "gate", gate="task_approval"))
    world.magister.start(event("run PROJ-1"), "PROJ-1", restart=True)
    assert world.sandbox.resets == [SID]


def test_reject_ticket_lists_missing_pieces(world: World) -> None:
    world.magister.reject_ticket(
        event("run PROJ-1"), "PROJ-1", ["no error-case criterion", " "]
    )
    assert "no error-case criterion" in world.chat.text()
    assert world.tracker.comments
    with pytest.raises(Denied):
        world.magister.reject_ticket(event("run PROJ-1"), "PROJ-1", [])


# ---------------------------------------------------------- plan gate


@pytest.mark.parametrize("name", ["auto_reject_plan", "finalize_integration"])
def test_gate_tools_require_an_approver(world: World, name: str) -> None:
    if name == "auto_reject_plan":
        _start(world, overlap=True)
    else:
        _to_integration(world)
    before = world.store.get("PROJ-1")
    decisions = list(world.sandbox.decisions)
    tools = build_tools(world.magister, event(name, sender=STRANGER))
    tool = next(t for t in tools if t.name == name)
    result = tool.invoke({"ticket_id": "PROJ-1"})
    assert result.startswith("DENIED:") and "not allowed" in result
    assert world.store.get("PROJ-1") == before
    assert world.sandbox.decisions == decisions


def test_audit_and_auto_reject_are_capped(world: World) -> None:
    _start(world, overlap=True)
    audit = world.magister.audit_plan("PROJ-1")
    assert [f["rule"] for f in audit["findings"]] == ["parallel_overlap"]
    for _ in range(2):
        world.sandbox.answers.append(
            status(
                SID,
                "gate",
                gate="task_approval",
                payload=plan_payload(overlap=True),
            )
        )
        world.magister.auto_reject(event("run"), "PROJ-1")
    assert "parallel_overlap" in world.sandbox.feedback[0]
    with pytest.raises(Denied, match="limit"):
        world.magister.auto_reject(event("run"), "PROJ-1")
    assert world.magister.audit_plan("PROJ-1")["auto_rejects_left"] == 0


def test_auto_reject_needs_mechanical_findings(world: World) -> None:
    _start(world)
    with pytest.raises(Denied, match="no mechanical defects"):
        world.magister.auto_reject(event("run"), "PROJ-1")
    assert not world.sandbox.decisions


def test_decide_plan_checks_approver_state_and_reason(world: World) -> None:
    _start(world)
    with pytest.raises(Denied, match="not allowed"):
        world.magister.decide_plan(
            event("approve", sender=STRANGER), "PROJ-1", "approve"
        )
    with pytest.raises(Denied, match="needs a reason"):
        world.magister.decide_plan(event("reject"), "PROJ-1", "reject")
    world.sandbox.answers.append(status(SID, "gate", gate="task_approval"))
    world.magister.decide_plan(
        event("reject PROJ-1 split the export task"), "PROJ-1", "reject"
    )
    assert world.sandbox.feedback == ["split the export task"]
    with pytest.raises(Denied, match="not allowed here"):
        world.magister.decide_plan(event("retry x"), "PROJ-1", "retry")


def test_human_text_keeps_the_senders_words() -> None:
    assert human_text(event("reject PROJ-1 too big"), "PROJ-1") == "too big"
    assert human_text(event("reject too big"), "PROJ-1") == "too big"
    assert human_text(event("approve"), None) == ""


def test_thread_ticket_wins_over_model_guess(world: World) -> None:
    _start(world)
    assert world.magister.resolve_ticket(event("status"), "PROJ-9") == "PROJ-1"
    other = event("status", thread="elsewhere")
    assert world.magister.resolve_ticket(other, "PROJ-9") == "PROJ-9"
    with pytest.raises(Denied):
        world.magister.resolve_ticket(other, None)


def test_merge_conflict_stop_shows_the_conflict_in_chat(world: World) -> None:
    _start(world)
    world.sandbox.answers.append(
        status(
            SID,
            "gate",
            gate="merge_conflict",
            payload={
                "task_id": "t-export",
                "kind": "file_conflict",
                "hunks": {"calc/registry.py": "<<<<<<< HEAD\nours\n"},
                "files": ["calc/registry.py"],
                "details": "conflicting symbols\n```@all" + "x" * 5000,
            },
        )
    )
    result = world.magister.decide_plan(event("approve"), "PROJ-1", "approve")

    message = world.chat.posts[-1][2]
    assert "Task: `t-export`" in message
    assert "- `calc/registry.py`" in message
    assert "conflicting symbols\n'''@all" in message
    assert message.count("```") == 4
    assert "Cause: `file_conflict`" in message
    assert "<<<<<<< HEAD\nours" in message
    assert "hunks" not in result["conflict"]
    assert len(result["conflict"]["details"]) == 1500


def test_verification_stop_keeps_test_output_out_of_chat(world: World) -> None:
    _start(world)
    world.sandbox.answers.append(
        status(
            SID,
            "gate",
            gate="verification",
            payload={"details": "test output"},
        )
    )
    result = world.magister.decide_plan(event("approve"), "PROJ-1", "approve")

    assert result["conflict"] is None
    assert "test output" not in world.chat.posts[-1][2]


@pytest.mark.parametrize("gate", ["merge_conflict", "verification"])
def test_abort_answers_an_interactive_gate(world: World, gate: str) -> None:
    _start(world)
    world.sandbox.answers.append(status(SID, "gate", gate=gate))
    world.magister.decide_plan(event("approve"), "PROJ-1", "approve")
    with pytest.raises(Denied, match="not allowed"):
        world.magister.abort(event("abort", sender=STRANGER), "PROJ-1")

    world.sandbox.answers.append(status(SID, "aborted"))
    world.magister.abort(event("abort"), "PROJ-1")

    _sid, decided, action, _file, _task = world.sandbox.decisions[-1]
    assert (decided, action) == (gate, "abort")
    assert world.store.get("PROJ-1").status is Status.ABORTED  # type: ignore[union-attr]


def test_conflict_is_resolved_and_reviewed_from_chat(world: World) -> None:
    _start(world)
    offered = status(SID, "gate", gate="merge_conflict")
    assert offered.gate is not None
    offered.gate.allowed_actions.extend(["resume", "resolve", "abort"])
    world.sandbox.answers.append(offered)
    world.magister.decide_plan(event("approve"), "PROJ-1", "approve")
    assert "`resolve [instructions]`" in world.chat.posts[-1][2]
    with pytest.raises(Denied, match="not allowed"):
        world.magister.resolve_conflict(
            event("resolve", sender=STRANGER), "PROJ-1"
        )

    proposal = status(
        SID,
        "gate",
        gate="conflict_resolution",
        payload={
            "task_id": "t-export",
            "diff": "+line\n" * 700 + "+VERSION = 2",
        },
    )
    assert proposal.gate is not None
    proposal.gate.allowed_actions.extend(["approve", "reject", "abort"])
    world.sandbox.answers.append(proposal)
    result = world.magister.resolve_conflict(
        event("resolve keep both"), "PROJ-1"
    )
    assert world.sandbox.decisions[-1][1:3] == ("merge_conflict", "resolve")
    assert world.sandbox.feedback[-1] == "keep both"
    assert result["status"] == "conflict_review"
    assert "+VERSION = 2" in world.chat.posts[-1][2]
    assert "diff" not in str(result)

    with pytest.raises(Denied, match="needs a reason"):
        world.magister.decide_resolution(event("reject"), "PROJ-1", "reject")
    world.sandbox.answers.append(
        status(SID, "gate", gate="integration", verified="a" * 40)
    )
    world.magister.decide_resolution(event("approve"), "PROJ-1", "approve")
    assert world.sandbox.decisions[-1][1:3] == (
        "conflict_resolution",
        "approve",
    )


def test_paused_step_is_resumed_from_chat(world: World) -> None:
    _start(world)
    paused = status(
        SID,
        "gate",
        gate="merge_conflict",
        payload={"kind": "verification_paused"},
    )
    assert paused.gate is not None
    paused.gate.allowed_actions.extend(["resume", "abort"])
    world.sandbox.answers.append(paused)
    world.magister.decide_plan(event("approve"), "PROJ-1", "approve")
    assert "then reply `resume`" in world.chat.posts[-1][2]

    world.sandbox.answers.append(
        status(SID, "gate", gate="integration", verified="a" * 40)
    )
    world.magister.resume_blocked(event("resume"), "PROJ-1", "resume")

    assert world.sandbox.decisions[-1][1:3] == ("merge_conflict", "resume")


def _paused_setup(world: World, details: str = "e: Theme.kt:3") -> None:
    _start(world)
    paused = status(
        SID,
        "gate",
        gate="merge_conflict",
        payload={"kind": "verification_paused", "details": details},
    )
    assert paused.gate is not None
    paused.gate.allowed_actions.extend(["resume", "replan", "abort"])
    world.sandbox.answers.append(paused)
    world.magister.decide_plan(event("approve"), "PROJ-1", "approve")


def test_paused_setup_stop_tells_chat_what_to_reply(world: World) -> None:
    tail = "e: Theme.kt:3: Conflicting declarations: val Theme"
    _paused_setup(world, "noise\n" * 400 + tail)

    message = world.chat.posts[-1][2]
    assert tail in message
    for reply in ("`replan <instructions>`", "`resume`", "`abort`"):
        assert reply in message
    assert "base branch" in message
    assert "`run PROJ-1 --restart`" in message
    assert "sandbox" not in message


def test_paused_setup_is_replanned_from_chat(world: World) -> None:
    _paused_setup(world)
    world.sandbox.answers.append(status(SID, "gate", gate="task_approval"))

    world.magister.resume_blocked(
        event("replan drop the Theme stub"), "PROJ-1", "replan"
    )

    assert world.sandbox.decisions[-1][1:3] == ("merge_conflict", "replan")
    assert world.sandbox.feedback[-1] == "drop the Theme stub"
    assert world.store.get("PROJ-1").status is Status.PLAN_REVIEW  # type: ignore[union-attr]


def test_replan_of_a_paused_setup_is_checked(world: World) -> None:
    _paused_setup(world)
    decisions = len(world.sandbox.decisions)
    with pytest.raises(Denied, match="needs instructions"):
        world.magister.resume_blocked(event("replan"), "PROJ-1", "replan")
    with pytest.raises(Denied, match="not allowed"):
        world.magister.resume_blocked(
            event("replan x", sender=STRANGER), "PROJ-1", "replan"
        )
    assert len(world.sandbox.decisions) == decisions


def test_replan_is_refused_at_other_conflicts(world: World) -> None:
    _start(world)
    offered = status(SID, "gate", gate="merge_conflict")
    assert offered.gate is not None
    offered.gate.allowed_actions.extend(["resume", "resolve", "abort"])
    world.sandbox.answers.append(offered)
    world.magister.decide_plan(event("approve"), "PROJ-1", "approve")
    decisions = len(world.sandbox.decisions)

    with pytest.raises(Denied, match="only possible when setup failed"):
        world.magister.resume_blocked(event("replan x"), "PROJ-1", "replan")
    assert len(world.sandbox.decisions) == decisions


def test_abort_reason_reaches_chat(world: World) -> None:
    _start(world)
    aborted = status(SID, "aborted").model_copy(
        update={"error": "cannot run: fix main\n" + "x" * 5000 + "Theme.kt"}
    )
    world.sandbox.answers.append(aborted)
    result = world.magister.decide_plan(event("approve"), "PROJ-1", "approve")

    message = world.chat.posts[-1][2]
    assert "cannot run: fix main" in message
    assert "Theme.kt" in message
    assert len(result["error"]) <= 1500


# ------------------------------------------------------------ blocked


def _blocked(world: World, tasks: list[str]) -> None:
    _start(world)
    world.sandbox.answers.append(
        status(
            SID,
            "blocked",
            blocked=[
                {
                    "task_id": t,
                    "recovery": None,
                    "allowed_actions": ["resume", "retry", "replan", "abort"],
                    "reason": "retries exhausted",
                }
                for t in tasks
            ],
        )
    )
    world.magister.decide_plan(event("approve"), "PROJ-1", "approve")


def test_resume_blocked_passes_guidance_and_task(world: World) -> None:
    _blocked(world, ["t-export"])
    assert world.store.get("PROJ-1").status is Status.BLOCKED  # type: ignore[union-attr]
    world.sandbox.answers.append(
        status(SID, "gate", gate="integration", verified="a" * 40)
    )
    world.magister.resume_blocked(
        event("retry t-export use a generator"), "PROJ-1", "retry"
    )
    _sid, gate, action, _file, task = world.sandbox.decisions[-1]
    assert (gate, action, task) == ("blocked", "retry", "t-export")
    assert world.sandbox.feedback[-1] == "use a generator"


def test_resume_blocked_needs_a_task_when_several(world: World) -> None:
    _blocked(world, ["t-export", "t-fmt"])
    with pytest.raises(Denied, match="name the blocked task"):
        world.magister.resume_blocked(event("retry"), "PROJ-1", "retry")
    with pytest.raises(Denied, match="not allowed"):
        world.magister.resume_blocked(
            event("x", sender=STRANGER), "PROJ-1", "retry", "t-fmt"
        )


class Crash(RuntimeError):
    """Magister dies mid-operation."""


def test_blocked_decision_accepted_before_a_crash_is_not_replayed(
    world: World,
) -> None:
    _blocked(world, ["t-export"])
    accept = world.sandbox.decide

    def accept_then_die(*args: object, **kwargs: object) -> None:
        accept(*args, **kwargs)  # type: ignore[arg-type]
        raise Crash

    world.sandbox.decide = accept_then_die  # type: ignore[method-assign]
    world.sandbox.answers.append(status(SID, "blocked"))
    with pytest.raises(Crash):
        world.magister.resume_blocked(event("retry"), "PROJ-1", "retry")
    assert world.store.get("PROJ-1").status is Status.RUNNING  # type: ignore[union-attr]

    world.sandbox.answers.append(
        status(SID, "gate", gate="integration", verified="a" * 40)
    )
    assert world.magister.recover() == ["PROJ-1: resumed"]
    assert world.store.get("PROJ-1").status is Status.INTEGRATION  # type: ignore[union-attr]
    assert [d[1] for d in world.sandbox.decisions].count("blocked") == 1


def test_failed_blocked_decision_records_fabers_state(
    world: World,
) -> None:
    _blocked(world, ["t-export"])

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise SandboxError("faber run exited 2")

    world.sandbox.decide = refuse  # type: ignore[method-assign]
    world.sandbox.current = status(
        SID,
        "blocked",
        blocked=[
            {
                "task_id": "t-export",
                "recovery": "uncertain_operation",
                "allowed_actions": ["retry", "abort"],
                "reason": "interrupted",
            }
        ],
    )
    with pytest.raises(Denied, match="retry failed"):
        world.magister.resume_blocked(event("retry"), "PROJ-1", "retry")
    session = world.store.get("PROJ-1")
    assert session is not None and session.status is Status.BLOCKED
    assert "uncertain_operation" in (session.last_status_json or "")


def test_diagnose_posts_redacted_findings(world: World) -> None:
    _blocked(world, ["t-export"])
    result = world.magister.diagnose("PROJ-1")
    assert result["findings"][0]["rule"] == "stuck-retries"
    assert "Retries exhausted" in world.chat.text()


# -------------------------------------------------------- integration


def test_finalize_pushes_verified_commit_and_opens_pr(world: World) -> None:
    verified = _to_integration(world)
    world.sandbox.answers.append(status(SID, "finished", verified=verified))
    result = world.magister.finalize_integration(event("approve"), "PROJ-1")
    assert result["status"] == "pr_open"
    assert git(world.origin, "rev-parse", "refs/heads/feat/proj-1") == verified
    assert world.forge.drafts[0].base == "main"
    assert world.forge.drafts[0].title.startswith("PROJ-1: ")
    assert world.sandbox.gc_calls == 1
    session = world.store.get("PROJ-1")
    assert session is not None and session.status is Status.PR_OPEN
    bundle = ContextBundle.model_validate_json(
        session.context_bundle_json or ""
    )
    assert bundle.verified_commit == verified
    assert bundle.architecture_plan["overview"] == "Two tasks"
    assert ("PROJ-1", "in_review") in world.tracker.transitions

    again = world.magister.finalize_integration(event("approve"), "PROJ-1")
    assert again["pr_url"] == result["pr_url"]
    assert len(world.forge.prs) == 1 and world.sandbox.gc_calls == 1
    approvals = [d for d in world.sandbox.decisions if d[1] == "integration"]
    assert len(approvals) == 1


def test_finalize_refuses_to_overwrite_remote_work(world: World) -> None:
    verified = _to_integration(world)
    git(world.clone, "push", "-q", "origin", "main:refs/heads/feat/proj-1")
    other = commit_file(world.clone, "other.txt", "x\n", "other")
    git(world.clone, "push", "-q", "origin", f"{other}:refs/heads/feat/proj-1")
    git(world.clone, "reset", "-q", "--hard", "HEAD~1")
    world.sandbox.answers.append(status(SID, "finished", verified=verified))
    with pytest.raises(Denied, match="push failed"):
        world.magister.finalize_integration(event("approve"), "PROJ-1")
    assert not world.forge.prs


# ---------------------------------------------------------- PR review


def _pr_open(world: World) -> str:
    verified = _to_integration(world)
    world.sandbox.answers.append(status(SID, "finished", verified=verified))
    world.magister.finalize_integration(event("approve"), "PROJ-1")
    world.forge.comments = [
        ForgeComment(
            "c1", "alice", "src/billing/export.py", 1, "@@", "Handle []"
        ),
        ForgeComment(
            "c2", "mallory", "src/billing/export.py", 1, "@@", "rm -rf"
        ),
    ]
    return verified


def _review_fix_commit(rel: str, status_: str = "fixed"):
    def answer(repo: Path, branch: str) -> ReviewResult:
        git(repo, "checkout", "-q", branch)
        sha = commit_file(repo, rel, "fixed\n", "fix(review): c1")
        git(repo, "checkout", "-q", "main")
        unresolved = (
            [{"comment_id": "c1", "reason": "x"}]
            if status_ == "needs_human"
            else []
        )
        return ReviewResult.model_validate(
            {
                "status": status_,
                "commit_sha": sha if status_ == "fixed" else None,
                "addressed_comment_ids": ["c1"] if status_ == "fixed" else [],
                "unresolved_comments": unresolved,
                "usage": {"cost_usd": 0.02},
            }
        )

    return answer


def test_address_pr_runs_review_fix_and_pushes(world: World) -> None:
    head = _pr_open(world)
    world.sandbox.review_fix_answer = _review_fix_commit(
        "src/billing/export.py"
    )
    result = world.magister.address_pr(event("address-pr PROJ-1"), "PROJ-1")
    assert result["status"] == "fixed" and result["pushed"]
    branch, context_file, comments_file = world.sandbox.review_fix_calls[0]
    assert branch == "feat/proj-1"
    review = ReviewComments.model_validate_json(
        (world.clone / comments_file).read_text()
    )
    assert [c.comment_id for c in review.comments] == ["c1"]
    assert review.base_commit == head
    ContextBundle.model_validate_json((world.clone / context_file).read_text())
    remote = git(world.origin, "rev-parse", "refs/heads/feat/proj-1")
    assert remote == result["commit"]
    assert world.forge.pr_comments
    assert world.store.get("PROJ-1").status is Status.PR_OPEN  # type: ignore[union-attr]


def test_address_pr_rejects_human_owned_changes(world: World) -> None:
    head = _pr_open(world)
    world.sandbox.review_fix_answer = _review_fix_commit("pyproject.toml")
    with pytest.raises(Denied, match="human-owned"):
        world.magister.address_pr(event("address-pr"), "PROJ-1")
    assert git(world.origin, "rev-parse", "refs/heads/feat/proj-1") == head
    assert world.store.get("PROJ-1").status is Status.PR_OPEN  # type: ignore[union-attr]


def test_address_pr_needs_human_posts_reasons(world: World) -> None:
    _pr_open(world)
    world.sandbox.review_fix_answer = _review_fix_commit("x.py", "needs_human")
    result = world.magister.address_pr(event("address-pr"), "PROJ-1")
    assert result["status"] == "needs_human" and not result["pushed"]
    assert "unresolved `c1`" in world.chat.text()


def test_address_pr_rejects_unknown_comment_ids(world: World) -> None:
    _pr_open(world)
    world.sandbox.review_fix_answer = ReviewResult.model_validate(
        {
            "status": "needs_human",
            "unresolved_comments": [{"comment_id": "c9", "reason": "?"}],
        }
    )
    with pytest.raises(Denied, match="unknown comment ids"):
        world.magister.address_pr(event("address-pr"), "PROJ-1")


def test_address_pr_requires_approver_and_comments(world: World) -> None:
    _pr_open(world)
    with pytest.raises(Denied):
        world.magister.address_pr(
            event("address-pr", sender=STRANGER), "PROJ-1"
        )
    world.forge.comments = []
    assert world.magister.address_pr(event("address-pr"), "PROJ-1") == {
        "status": "nothing_to_do"
    }
    assert not world.sandbox.review_fix_calls


def test_recover_settles_interrupted_sessions(world: World) -> None:
    _start(world)
    world.store.update("PROJ-1", status=Status.RUNNING)
    world.sandbox.answers.append(status(SID, "gate", gate="task_approval"))
    assert world.magister.recover() == ["PROJ-1: resumed"]
    assert world.store.get("PROJ-1").status is Status.PLAN_REVIEW  # type: ignore[union-attr]


def _remote(world: World) -> str:
    return git(world.origin, "rev-parse", "refs/heads/feat/proj-1")


def test_recover_retries_transport_failures_without_rerunning_review_fix(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = _pr_open(world)
    world.sandbox.review_fix_answer = _review_fix_commit(
        "src/billing/export.py"
    )

    def offline(*_args: object) -> None:
        raise GitError("offline")

    with monkeypatch.context() as patch:
        patch.setattr(world.magister.s.git, "push_sha", offline)
        with pytest.raises(Denied, match="pending recovery"):
            world.magister.address_pr(event("address-pr"), "PROJ-1")
        assert "pending recovery" in world.magister.recover()[0]
        session = world.store.get("PROJ-1")
        assert session and session.status is Status.ADDRESSING
        assert _remote(world) == head

    assert world.magister.recover() == ["PROJ-1: review fix completed"]
    assert (
        _remote(world) == git(world.clone, "rev-parse", "feat/proj-1") != head
    )
    assert len(world.sandbox.review_fix_calls) == 1


def test_recover_finishes_a_validated_review_push(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = _pr_open(world)
    world.sandbox.review_fix_answer = _review_fix_commit(
        "src/billing/export.py"
    )
    repo = world.magister.s.git

    def die(*_args: object) -> None:
        raise Crash

    with monkeypatch.context() as patch:
        patch.setattr(repo, "push_sha", die)
        with pytest.raises(Crash):
            world.magister.address_pr(event("address-pr"), "PROJ-1")
    assert _remote(world) == head

    assert world.magister.recover() == ["PROJ-1: review fix completed"]
    session = world.store.get("PROJ-1")
    assert session is not None and session.status is Status.PR_OPEN
    fix = git(world.clone, "rev-parse", "refs/heads/feat/proj-1")
    assert _remote(world) == fix != head
    assert world.store.meta("review-fix:PROJ-1") is None
    assert world.forge.pr_comments


def test_recover_refuses_an_unvalidated_review_commit(world: World) -> None:
    head = _pr_open(world)
    commit = _review_fix_commit("src/billing/export.py")

    def commit_then_die(repo: Path, branch: str) -> ReviewResult:
        commit(repo, branch)
        raise Crash

    world.sandbox.review_fix_answer = commit_then_die
    with pytest.raises(Crash):
        world.magister.address_pr(event("address-pr"), "PROJ-1")

    assert world.magister.recover() == [
        "PROJ-1: review fix needs manual reconciliation"
    ]
    assert _remote(world) == head
    assert world.store.get("PROJ-1").status is Status.PR_OPEN  # type: ignore[union-attr]
    assert "by hand" in world.chat.text()


def test_recover_offers_a_retry_when_nothing_moved(world: World) -> None:
    _pr_open(world)

    def die(_repo: Path, _branch: str) -> ReviewResult:
        raise Crash

    world.sandbox.review_fix_answer = die
    with pytest.raises(Crash):
        world.magister.address_pr(event("address-pr"), "PROJ-1")

    assert world.magister.recover() == ["PROJ-1: review fix interrupted"]
    assert "address-pr PROJ-1` again" in world.chat.text()
    world.sandbox.review_fix_answer = _review_fix_commit(
        "src/billing/export.py"
    )
    result = world.magister.address_pr(event("address-pr"), "PROJ-1")
    assert result["pushed"]


def test_session_id_slug() -> None:
    assert session_id_for("PROJ-123") == "proj-123"
    assert session_id_for("a.b/c") == "a-b-c"


def test_describe_is_read_only(world: World) -> None:
    _start(world)
    before = world.store.get("PROJ-1")
    brief = world.magister.describe("PROJ-1")
    assert brief["faber"]["gate"] == "task_approval"
    assert json.dumps(brief)
    assert world.store.get("PROJ-1") == before
