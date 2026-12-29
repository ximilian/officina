from __future__ import annotations

import copy

from magister.plan_audit import audit, feedback, is_protected
from tests.core_fakes import plan_payload


def _rules(payload: dict) -> list[str]:
    return [f.rule for f in audit(payload["plan"], payload["test_plans"])]


def test_clean_plan_has_no_findings() -> None:
    assert _rules(plan_payload()) == []


def test_parallel_overlap_unless_ordered() -> None:
    payload = plan_payload(overlap=True)
    assert _rules(payload) == ["parallel_overlap"]
    payload["plan"]["tasks"][1]["depends_on"] = ["t-export"]
    assert _rules(payload) == []


def test_human_owned_files() -> None:
    payload = plan_payload()
    payload["plan"]["tasks"][0]["mutates_modules"].append(".github/ci.yml")
    payload["plan"]["tasks"][1]["test_files"].append("pyproject.toml")
    assert _rules(payload) == ["human_owned", "human_owned"]


def test_missing_contract_for_shared_module() -> None:
    payload = plan_payload()
    tasks = payload["plan"]["tasks"]
    tasks[1]["description"] = "Uses billing.export to format the rows"
    assert _rules(payload) == ["missing_contract"]
    payload["plan"]["contracts"] = [{"module_path": "src/billing/export.py"}]
    assert _rules(payload) == []


def test_plain_words_are_not_module_references() -> None:
    payload = plan_payload()
    payload["plan"]["tasks"][1]["description"] = "Formats the export nicely"
    assert _rules(payload) == []


def test_empty_test_plans() -> None:
    payload = plan_payload()
    assert _rules({**payload, "test_plans": []}) == ["empty_test_plans"]
    partial = copy.deepcopy(payload)
    partial["test_plans"][1]["cases"] = []
    assert _rules(partial) == ["empty_test_plans"]


def test_no_plan() -> None:
    assert [f.rule for f in audit(None, None)] == ["no_plan"]


def test_feedback_lists_findings() -> None:
    payload = plan_payload(overlap=True)
    text = feedback(audit(payload["plan"], payload["test_plans"]))
    assert "[parallel_overlap]" in text


def test_is_protected() -> None:
    for rel in (
        "Makefile",
        "go.mod",
        "a/.env",
        "gradle/x",
        "app/src/androidTest/A.kt",
    ):
        assert is_protected(rel)
    for rel in ("src/a.py", "gradle.py", "docs/x.md"):
        assert not is_protected(rel)
