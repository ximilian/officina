from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from pacta import (
    CONTRACTS,
    FIXTURES,
    REVIEW_EXIT,
    ContextBundle,
    ReviewComments,
    ReviewResult,
    UnresolvedComment,
    Usage,
    export,
)

ROOT = Path(__file__).resolve().parent.parent
SHA = "a" * 40
OTHER_SHA = "b" * 40


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_exported_contracts_are_current(tmp_path: Path) -> None:
    # `make schema` must be rerun after changing the models; schema/ and
    # fixtures/ are the published form of the contract.
    written = export(tmp_path)
    assert written
    for path in written:
        committed = ROOT / path.relative_to(tmp_path)
        assert committed.read_text() == path.read_text(), committed
    for sub in ("schema", "fixtures"):
        committed_names = {p.name for p in (ROOT / sub).glob("*.json")}
        assert committed_names == {
            p.name for p in (tmp_path / sub).glob("*.json")
        }


def test_every_fixture_has_a_model() -> None:
    names = {p.stem for p in (ROOT / "fixtures").glob("*.json")}
    assert names == set(CONTRACTS)


@pytest.mark.parametrize("name", sorted(CONTRACTS))
def test_fixture_files_validate(name: str) -> None:
    CONTRACTS[name].model_validate(_load(ROOT / "fixtures" / f"{name}.json"))


@pytest.mark.parametrize("name", sorted(CONTRACTS))
def test_schema_files_match_models(name: str) -> None:
    exported = _load(ROOT / "schema" / f"{name}.schema.json")
    assert CONTRACTS[name].model_json_schema() == exported


def test_exit_codes() -> None:
    assert REVIEW_EXIT == {"fixed": 0, "needs_human": 10, "failed": 1}


def _result(**changes: Any) -> dict[str, Any]:
    return {**FIXTURES["review_result"], **changes}


def _unresolved(comment_id: str = "c2") -> dict[str, str]:
    return {"comment_id": comment_id, "reason": "needs a human"}


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "fixed"},  # unresolved left
        {"status": "fixed", "unresolved_comments": [], "commit_sha": None},
        {"status": "failed"},  # carries a commit
        {"status": "needs_human", "unresolved_comments": []},
        {"addressed_comment_ids": ["c2"]},  # both lists
        {"addressed_comment_ids": ["c1"], "commit_sha": None},
        {"schema_version": 2},
        {"extra": 1},
    ],
)
def test_result_rejects_inconsistent_fixture_changes(
    changes: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        ReviewResult.model_validate(_result(**changes))


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "fixed"},
        {
            "status": "fixed",
            "commit_sha": SHA,
            "unresolved_comments": [_unresolved()],
        },
        {"status": "failed", "commit_sha": SHA},
        {"status": "needs_human"},
        {
            "status": "needs_human",
            "commit_sha": SHA,
            "addressed_comment_ids": ["c2"],
            "unresolved_comments": [_unresolved("c2")],
        },
        {
            "status": "needs_human",
            "addressed_comment_ids": ["c1"],
            "unresolved_comments": [_unresolved()],
        },
        {"status": "failed", "usage": {"cost_usd": -1}},
        {"status": "failed", "commit_sha": "not-a-sha"},
        {"status": "failed", "surprise": 1},
        {"status": "unknown"},
    ],
)
def test_result_rejects_inconsistent_documents(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ReviewResult.model_validate(fields)


def test_result_accepts_consistent_documents() -> None:
    ReviewResult.model_validate({"status": "failed", "summary": "boom"})
    ReviewResult.model_validate(
        {"status": "fixed", "commit_sha": SHA, "addressed_comment_ids": ["c1"]}
    )
    ReviewResult.model_validate(
        {
            "status": "needs_human",
            "commit_sha": OTHER_SHA,
            "addressed_comment_ids": ["c1"],
            "unresolved_comments": [_unresolved()],
        }
    )
    ReviewResult.model_validate(
        {"status": "needs_human", "unresolved_comments": [_unresolved()]}
    )


def test_check_against_rejects_unknown_ids() -> None:
    comments = ReviewComments.model_validate(FIXTURES["review_comments"])
    known = ReviewResult(
        status="needs_human",
        unresolved_comments=[UnresolvedComment(comment_id="c1", reason="x")],
        usage=Usage(),
    )
    known.check_against(comments)
    unknown = ReviewResult.model_validate(
        _result(
            unresolved_comments=[{"comment_id": "zz", "reason": "?"}],
            addressed_comment_ids=[],
            commit_sha=None,
        )
    )
    with pytest.raises(ValueError, match="unknown comment ids"):
        unknown.check_against(comments)


@pytest.mark.parametrize(
    "path", ["/etc/passwd", "../x", "a/../../b", "a\\b.py", ""]
)
def test_comment_paths_must_be_relative(path: str) -> None:
    data = json.loads(json.dumps(FIXTURES["review_comments"]))
    data["comments"][0]["path"] = path
    with pytest.raises(ValidationError):
        ReviewComments.model_validate(data)


def test_duplicate_comment_ids_are_rejected() -> None:
    data = json.loads(json.dumps(FIXTURES["review_comments"]))
    data["comments"][1]["comment_id"] = "c1"
    with pytest.raises(ValidationError, match="unique"):
        ReviewComments.model_validate(data)


@pytest.mark.parametrize(
    "changes",
    [{"verified_commit": "abc"}, {"pr_branch": "../x"}, {"session_id": "a b"}],
)
def test_context_bundle_validates_identifiers(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ContextBundle.model_validate({**FIXTURES["context_bundle"], **changes})
