"""Pacta: the documents exchanged between Magister and Faber.

*Pacta* is Latin for "agreements" (as in *pacta sunt servanda*, agreements
must be kept). Magister on the host and Faber in the sandbox never import
each other; these models are the only thing they share. Magister writes
`context_bundle.json` and `review_comments.json`; `faber review-fix` reads
them and prints one `ReviewResult` on stdout (`schema_version: 1`).

`packages/pacta/schema/` and `packages/pacta/fixtures/` in the officina
repository are exported from these models (`make schema`); a test fails
when they are stale. Additive changes
keep version 1; a breaking change bumps it.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

SCHEMA_VERSION = 1
MAX_TEXT = 64 * 1024
MAX_DOC = 256 * 1024
MAX_COMMENTS = 100

Sha = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
Identifier = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
]
TicketId = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
]
BranchName = Annotated[
    str,
    StringConstraints(
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*(?:[./][A-Za-z0-9][A-Za-z0-9_-]*)*$",
        max_length=200,
    ),
]
CommentId = Annotated[str, StringConstraints(min_length=1, max_length=64)]
Text = Annotated[str, StringConstraints(max_length=MAX_TEXT)]


def _relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in value
        or "\0" in value
    ):
        raise ValueError(f"not a relative repository path: {value!r}")
    return path.as_posix()


RelPath = Annotated[
    str,
    StringConstraints(max_length=500),
    AfterValidator(_relative_path),
]


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ContextBundle(_Contract):
    """What Faber built, kept after `faber gc` for review fixes."""

    schema_version: Literal[1] = 1
    ticket_id: TicketId
    session_id: Identifier
    pr_branch: BranchName
    verified_commit: Sha
    objective: Text
    architecture_plan: dict[str, JsonValue] = Field(default_factory=dict)
    test_plans: list[JsonValue] | dict[str, JsonValue] = Field(
        default_factory=dict
    )
    architecture_doc: Annotated[str, StringConstraints(max_length=MAX_DOC)] = ""


class ReviewComment(_Contract):
    comment_id: CommentId
    author: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    path: RelPath
    line: int | None = Field(default=None, ge=1)
    diff_hunk: Text = ""
    body: Annotated[str, StringConstraints(min_length=1, max_length=MAX_TEXT)]


class ReviewComments(_Contract):
    """Unresolved review comments of one PR.

    `base_commit` is the PR head the comments were read against;
    `faber review-fix` must build on exactly this commit.
    """

    schema_version: Literal[1] = 1
    pr_url: Annotated[
        str, StringConstraints(pattern=r"^https?://\S+$", max_length=500)
    ]
    base_commit: Sha
    comments: Annotated[list[ReviewComment], Field(max_length=MAX_COMMENTS)]

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        ids = [c.comment_id for c in self.comments]
        if len(ids) != len(set(ids)):
            raise ValueError("comment ids must be unique")
        return self


class UnresolvedComment(_Contract):
    comment_id: CommentId
    reason: Annotated[str, StringConstraints(min_length=1, max_length=2000)]


class Usage(_Contract):
    cost_usd: float = Field(default=0.0, ge=0)


ReviewStatus = Literal["fixed", "needs_human", "failed"]
REVIEW_EXIT: dict[str, int] = {"fixed": 0, "needs_human": 10, "failed": 1}


class ReviewResult(_Contract):
    """The single stdout document of `faber review-fix`.

    `fixed`: every comment addressed, `commit_sha` set. `needs_human`: some
    comments unresolved; `commit_sha` is set when the others were committed.
    `failed`: nothing usable; `commit_sha` is null.
    """

    schema_version: Literal[1] = 1
    status: ReviewStatus
    commit_sha: Sha | None = None
    summary: Annotated[str, StringConstraints(max_length=4000)] = ""
    addressed_comment_ids: list[CommentId] = Field(default_factory=list)
    unresolved_comments: list[UnresolvedComment] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        addressed = set(self.addressed_comment_ids)
        unresolved = {c.comment_id for c in self.unresolved_comments}
        if addressed & unresolved:
            raise ValueError("a comment cannot be addressed and unresolved")
        if self.status == "fixed" and (self.commit_sha is None or unresolved):
            raise ValueError("fixed needs a commit and no unresolved comments")
        if self.status == "failed" and self.commit_sha is not None:
            raise ValueError("failed results carry no commit")
        if self.status == "needs_human" and not unresolved:
            raise ValueError("needs_human lists the unresolved comments")
        if addressed and self.commit_sha is None:
            raise ValueError("addressed comments need a commit")
        return self

    def check_against(self, comments: ReviewComments) -> None:
        """Every id must come from the input; raises ValueError otherwise."""
        known = {c.comment_id for c in comments.comments}
        reported = set(self.addressed_comment_ids) | {
            c.comment_id for c in self.unresolved_comments
        }
        unknown = reported - known
        if unknown:
            raise ValueError(f"unknown comment ids: {sorted(unknown)}")


CONTRACTS: dict[str, type[BaseModel]] = {
    "context_bundle": ContextBundle,
    "review_comments": ReviewComments,
    "review_result": ReviewResult,
}

_SHA_A = "a" * 40
_SHA_B = "b" * 40
FIXTURES: dict[str, dict[str, Any]] = {
    "context_bundle": {
        "schema_version": 1,
        "ticket_id": "PROJ-123",
        "session_id": "proj-123",
        "pr_branch": "feat/proj-123",
        "verified_commit": _SHA_A,
        "objective": "Export invoices as CSV.\n\nAC: empty list -> header",
        "architecture_plan": {"tasks": []},
        "test_plans": [],
        "architecture_doc": "# Architecture\n",
    },
    "review_comments": {
        "schema_version": 1,
        "pr_url": "https://forge.example/acme/billing/pulls/7",
        "base_commit": _SHA_A,
        "comments": [
            {
                "comment_id": "c1",
                "author": "alice",
                "path": "src/billing/export.py",
                "line": 42,
                "diff_hunk": "@@ -38,6 +38,10 @@",
                "body": "Handle empty invoice lists without IndexError.",
            },
            {
                "comment_id": "c2",
                "author": "alice",
                "path": "pyproject.toml",
                "line": None,
                "diff_hunk": "",
                "body": "Pin the csv dependency.",
            },
        ],
    },
    "review_result": {
        "schema_version": 1,
        "status": "needs_human",
        "commit_sha": _SHA_B,
        "summary": "Handled empty invoice list and added a unit test.",
        "addressed_comment_ids": ["c1"],
        "unresolved_comments": [
            {
                "comment_id": "c2",
                "reason": "Requires modifying pyproject.toml "
                "(human-owned file).",
            }
        ],
        "usage": {"cost_usd": 0.04},
    },
}


def export(directory: Path) -> list[Path]:
    """Write `schema/<name>.schema.json` and `fixtures/<name>.json`."""
    written: list[Path] = []
    for name, model in CONTRACTS.items():
        model.model_validate(FIXTURES[name])
        for sub, document in (
            ("schema", model.model_json_schema()),
            ("fixtures", FIXTURES[name]),
        ):
            suffix = ".schema.json" if sub == "schema" else ".json"
            path = directory / sub / f"{name}{suffix}"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(document, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            written.append(path)
    return written
