"""Deterministic triage of review comments, before any model call.

The write set is derived from the comments and the approved plan only; the
model never chooses what it may edit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from faber.paths import PathSecurityError, resolve_in_root
from faber.policy import AccessPolicy, is_protected
from faber.state import ArchitecturePlan, TechnicalTask
from pacta import ContextBundle, ReviewComment, UnresolvedComment

ROLE = "review_fix"


@dataclass(frozen=True)
class GuardResult:
    actionable: list[ReviewComment]
    unresolved: list[UnresolvedComment]
    policy: AccessPolicy
    tasks: list[TechnicalTask] = field(default_factory=list)


def parse_plan(bundle: ContextBundle) -> ArchitecturePlan | None:
    try:
        return ArchitecturePlan.model_validate(bundle.architecture_plan)
    except ValidationError:
        return None


def _refusal(
    comment: ReviewComment, worktree: Path, planned: frozenset[str]
) -> str | None:
    path = comment.path
    if is_protected(path):
        return f"Requires modifying {path} (human-owned file)."
    try:
        target = resolve_in_root(worktree, path)
    except PathSecurityError:
        return f"{path} is outside the files review-fix may access."
    if not target.is_file() and path not in planned:
        return f"{path} does not exist on this branch."
    return None


def classify(
    comments: list[ReviewComment], bundle: ContextBundle, worktree: Path
) -> GuardResult:
    plan = parse_plan(bundle)
    tasks = plan.tasks if plan else []
    planned = frozenset().union(*(t.locked_paths for t in tasks))
    actionable: list[ReviewComment] = []
    unresolved: list[UnresolvedComment] = []
    for comment in comments:
        reason = _refusal(comment, worktree, planned)
        if reason is None:
            actionable.append(comment)
        else:
            unresolved.append(
                UnresolvedComment(comment_id=comment.comment_id, reason=reason)
            )
    commented = {c.path for c in actionable}
    related = [t for t in tasks if t.locked_paths & commented]
    writable = commented.union(*(t.locked_paths for t in related))
    policy = AccessPolicy.for_paths(
        ROLE, (p for p in writable if not is_protected(p))
    )
    return GuardResult(actionable, unresolved, policy, related)
