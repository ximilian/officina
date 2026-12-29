"""Magister runs on the host and must never pull in Faber or its stack."""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent
LOCK = PACKAGE.parent.parent / "uv.lock"
NEVER = {"officina-faber", "libcst"}
NEVER_DIRECT = {"langgraph"}


def _lock() -> dict[str, dict]:
    data = tomllib.loads(LOCK.read_text(encoding="utf-8"))
    return {p["name"]: p for p in data["package"]}


def _runtime_closure(packages: dict[str, dict], root: str) -> set[str]:
    seen: set[str] = set()
    pending = [root]
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        pending.extend(
            d["name"] for d in packages[name].get("dependencies", [])
        )
    return seen


def test_resolved_dependencies_exclude_faber_and_libcst() -> None:
    closure = _runtime_closure(_lock(), "officina-magister")
    assert "officina-pacta" in closure
    assert not closure & NEVER


def test_no_direct_langgraph_dependency() -> None:
    # deepagents brings langgraph in transitively; Magister itself must not.
    direct = {
        d["name"] for d in _lock()["officina-magister"].get("dependencies", [])
    }
    assert not direct & (NEVER | NEVER_DIRECT)


def test_no_module_imports_faber() -> None:
    offenders: list[str] = []
    for path in sorted((PACKAGE / "src" / "magister").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            else:
                continue
            if any(n == "faber" or n.startswith("faber.") for n in names):
                offenders.append(f"{path.relative_to(PACKAGE)}:{node.lineno}")
    assert not offenders
