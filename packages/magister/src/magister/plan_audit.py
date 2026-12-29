"""Mechanical checks of a Faber plan at the `task_approval` gate.

Only defects that can be decided without judgement are reported; anything
else is for the human approver. Faber enforces most of these itself;
this is a second line that turns them into precise rejection feedback.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

# Kept in step with faber.policy.PROTECTED_*; Magister cannot import
# Faber, so a copy is the price of the host/sandbox split.
PROTECTED_NAMES = frozenset(
    {
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "tox.ini",
        "pytest.ini",
        "requirements.txt",
        "uv.lock",
        "go.mod",
        "go.sum",
        "go.work",
        "Makefile",
        "build.gradle",
        "build.gradle.kts",
        "settings.gradle",
        "settings.gradle.kts",
        "gradle.properties",
        "gradlew",
        "gradlew.bat",
        "libs.versions.toml",
        "AndroidManifest.xml",
        "proguard-rules.pro",
        "local.properties",
    }
)
PROTECTED_SOURCE_SETS = frozenset({"androidTest"})
PROTECTED_ROOT_DIRS = frozenset({"gradle"})


def is_protected(rel: str) -> bool:
    path = PurePosixPath(rel)
    if not path.parts:
        return True
    return (
        any(part.startswith(".") for part in path.parts)
        or path.name in PROTECTED_NAMES
        or bool(PROTECTED_SOURCE_SETS & set(path.parts[:-1]))
        or (path.parts[0] in PROTECTED_ROOT_DIRS and len(path.parts) > 1)
    )


@dataclass(frozen=True)
class Finding:
    rule: str
    message: str


def _tasks(plan: dict[str, Any]) -> list[dict[str, Any]]:
    tasks = plan.get("tasks")
    return (
        [t for t in tasks if isinstance(t, dict)]
        if isinstance(tasks, list)
        else []
    )


def _strings(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, str)]


def _ancestors(task_id: str, by_id: dict[str, dict[str, Any]]) -> set[str]:
    seen: set[str] = set()
    stack = list(_strings(by_id.get(task_id, {}).get("depends_on")))
    while stack:
        dep = stack.pop()
        if dep in seen or dep not in by_id:
            continue
        seen.add(dep)
        stack.extend(_strings(by_id[dep].get("depends_on")))
    return seen


def _module_names(rel: str) -> set[str]:
    # A bare stem like `export` is ordinary prose, so only paths, dotted
    # module names and snake_case stems count as a reference.
    path = PurePosixPath(rel)
    names = {rel}
    if "_" in path.stem:
        names.add(path.stem)
    parts = list(path.with_suffix("").parts)
    if parts and parts[0] == "src":
        parts = parts[1:]
    if len(parts) > 1:
        names.add(".".join(parts))
    return {n for n in names if len(n) > 2}


def _prose(task: dict[str, Any]) -> str:
    parts = [str(task.get("description", ""))]
    for key in ("acceptance_criteria", "signatures", "mock_behaviors"):
        parts.extend(_strings(task.get(key)))
    return "\n".join(parts)


def audit(
    plan: dict[str, Any] | None, test_plans: list[Any] | None
) -> list[Finding]:
    if not plan:
        return [Finding("no_plan", "the gate carries no plan")]
    findings: list[Finding] = []
    tasks = _tasks(plan)
    by_id = {str(t.get("task_id")): t for t in tasks}
    ancestors = {tid: _ancestors(tid, by_id) for tid in by_id}

    for task in tasks:
        tid = str(task.get("task_id"))
        for rel in (
            *_strings(task.get("mutates_modules")),
            *_strings(task.get("test_files")),
        ):
            if is_protected(rel):
                findings.append(
                    Finding(
                        "human_owned",
                        f"{tid}: {rel} is a human-owned file; remove it "
                        "from the task",
                    )
                )

    ids = list(by_id)
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            if a in ancestors[b] or b in ancestors[a]:
                continue
            ta, tb = by_id[a], by_id[b]
            shared = sorted(
                set(_strings(ta.get("mutates_modules")))
                & set(_strings(tb.get("mutates_modules")))
                | set(_strings(ta.get("test_files")))
                & set(_strings(tb.get("test_files")))
            )
            if shared:
                findings.append(
                    Finding(
                        "parallel_overlap",
                        f"{a} and {b} can run in parallel but both lock "
                        f"{', '.join(shared)}; merge them or add "
                        "`depends_on`",
                    )
                )

    contracts = plan.get("contracts")
    contracted = {
        str(c.get("module_path"))
        for c in (contracts if isinstance(contracts, list) else [])
        if isinstance(c, dict)
    }
    for owner in tasks:
        oid = str(owner.get("task_id"))
        for rel in _strings(owner.get("mutates_modules")):
            if rel in contracted:
                continue
            names = _module_names(rel)
            users = sorted(
                str(other.get("task_id"))
                for other in tasks
                if other is not owner
                and any(
                    re.search(
                        rf"(?<![\w.]){re.escape(n)}(?![\w])", _prose(other)
                    )
                    for n in names
                )
            )
            if users:
                findings.append(
                    Finding(
                        "missing_contract",
                        f"{rel} (owned by {oid}) is used by "
                        f"{', '.join(users)} but has no module contract; "
                        "add one so the shared symbols are fixed up front",
                    )
                )

    plans = [p for p in (test_plans or []) if isinstance(p, dict)]
    if not plans:
        findings.append(Finding("empty_test_plans", "test_plans is empty"))
    else:
        covered = {
            str(p.get("task_id"))
            for p in plans
            if isinstance(p.get("cases"), list) and p["cases"]
        }
        for tid in ids:
            if tid not in covered:
                findings.append(
                    Finding("empty_test_plans", f"{tid}: no test cases")
                )
    return findings


def feedback(findings: list[Finding]) -> str:
    lines = [
        "Mechanical plan check failed. Fix exactly these issues and keep "
        "everything else unchanged:",
        "",
    ]
    lines += [f"- [{f.rule}] {f.message}" for f in findings]
    return "\n".join(lines) + "\n"
