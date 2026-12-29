from __future__ import annotations

from pathlib import Path

from faber.review_fix.guard import classify
from faber.review_fix.loop import ReviewFixAnswer, reconcile
from pacta import ContextBundle, ReviewComment
from tests.review_fix_helpers import PLAN, answer

SHA = "a" * 40


def _bundle(plan: dict | None = None) -> ContextBundle:
    return ContextBundle.model_validate(
        {
            "ticket_id": "PROJ-1",
            "session_id": "proj-1",
            "pr_branch": "feat/x",
            "verified_commit": SHA,
            "objective": "o",
            "architecture_plan": PLAN if plan is None else plan,
        }
    )


def _comment(comment_id: str, path: str) -> ReviewComment:
    return ReviewComment(
        comment_id=comment_id, author="a", path=path, body="change it"
    )


def _tree(tmp_path: Path) -> Path:
    (tmp_path / "calc").mkdir(parents=True)
    (tmp_path / "calc" / "stats.py").write_text("x = 1\n")
    (tmp_path / "pyproject.toml").write_text("")
    return tmp_path


def test_protected_and_hidden_paths_are_unresolved(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / ".github").mkdir()
    (root / ".github" / "ci.yml").write_text("")
    result = classify(
        [
            _comment("c1", "pyproject.toml"),
            _comment("c2", ".github/ci.yml"),
            _comment("c3", "calc/stats.py"),
        ],
        _bundle(),
        root,
    )
    assert [c.comment_id for c in result.actionable] == ["c3"]
    reasons = {u.comment_id: u.reason for u in result.unresolved}
    assert (
        reasons["c1"] == "Requires modifying pyproject.toml (human-owned file)."
    )
    assert "human-owned" in reasons["c2"]


def test_escaping_symlink_and_missing_files_are_unresolved(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path / "wt")
    outside = tmp_path / "secret.py"
    outside.write_text("")
    (root / "link.py").symlink_to(outside)
    result = classify(
        [_comment("c1", "link.py"), _comment("c2", "calc/missing.py")],
        _bundle(),
        root,
    )
    assert result.actionable == []
    assert {u.comment_id for u in result.unresolved} == {"c1", "c2"}


def test_planned_missing_file_is_actionable(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    result = classify([_comment("c1", "tests/test_stats.py")], _bundle(), root)
    assert [c.comment_id for c in result.actionable] == ["c1"]


def test_write_set_is_comment_paths_plus_owning_task_files(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path)
    (root / "calc" / "other.py").write_text("")
    result = classify(
        [_comment("c1", "calc/stats.py"), _comment("c2", "calc/other.py")],
        _bundle(),
        root,
    )
    assert result.policy.writable == {
        "calc/stats.py",
        "tests/test_stats.py",
        "calc/other.py",
    }
    assert [t.task_id for t in result.tasks] == ["t-stats"]
    assert not result.policy.can_write("pyproject.toml")


def test_invalid_plan_falls_back_to_comment_paths(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    result = classify(
        [_comment("c1", "calc/stats.py")], _bundle({"tasks": 3}), root
    )
    assert result.policy.writable == {"calc/stats.py"}
    assert result.tasks == []


def test_reconcile_drops_unknown_ids_and_fills_gaps() -> None:
    actionable = [_comment("c1", "a.py"), _comment("c2", "a.py")]
    addressed, unresolved = reconcile(
        answer(["c1", "ghost"], {"ghost": "n/a"}), actionable, edited=True
    )
    assert addressed == ["c1"]
    assert [(u.comment_id, u.reason) for u in unresolved] == [
        ("c2", "Not addressed by the agent.")
    ]


def test_reconcile_without_edits_addresses_nothing() -> None:
    actionable = [_comment("c1", "a.py")]
    addressed, unresolved = reconcile(answer(["c1"]), actionable, edited=False)
    assert addressed == []
    assert "changed no files" in unresolved[0].reason


def test_reconcile_contradictory_answer_stays_unresolved() -> None:
    actionable = [_comment("c1", "a.py")]
    contradictory: ReviewFixAnswer = answer(["c1"], {"c1": "ambiguous request"})
    addressed, unresolved = reconcile(contradictory, actionable, edited=True)
    assert addressed == []
    assert unresolved[0].reason == "ambiguous request"
