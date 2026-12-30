from __future__ import annotations

import atexit
import json
import os
from itertools import pairwise
from pathlib import Path

import pytest

from faber import telemetry
from faber.audit import AuditLog

TRACE = "0af7651916cd43dd8448eb211c80319c"


def _spans(directory: Path) -> dict[str, dict]:
    spans: dict[str, dict] = {}
    for line in (directory / "s1.otlp.jsonl").read_text().splitlines():
        for resource in json.loads(line)["resourceSpans"]:
            for scope in resource["scopeSpans"]:
                spans.update({s["name"]: s for s in scope["spans"]})
    return spans


def test_audit_events_become_nested_metadata_spans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FABER_TELEMETRY", "1")
    monkeypatch.setenv("TRACEPARENT", f"00-{TRACE}-b7ad6b7169203331-01")
    directory = tmp_path / ".faber" / "telemetry"
    directory.mkdir(parents=True)
    stale = directory / "old.otlp.jsonl"
    stale.write_text("")
    os.utime(stale, (0, 0))
    session = tmp_path / ".faber" / "logs" / "s1"
    log = AuditLog(session)

    log.task("t1", "node_start", node="tdd_build")
    log.task("t1", "operation_started", source="builder", operation="op")
    log.task(
        "t1",
        "llm_turn",
        operation="op",
        usage={"input_tokens": 5, "cost_usd": 0.5},
        content="SECRET",
    )
    log.task(
        "t1",
        "test_run",
        operation="op",
        outcome="failed",
        duration_seconds=2.0,
        output="SECRET",
    )
    log.task(
        "t1", "operation_failed", operation="op", error="ValueError: SECRET"
    )
    log.task("t1", "node_end", node="tdd_build", route="verify")
    log.master("task_settled", task_id="t1", status="done")
    recorder = telemetry._recorders.pop(session)
    atexit.unregister(recorder.close)
    recorder.close()

    assert "SECRET" not in (directory / "s1.otlp.jsonl").read_text()
    assert not stale.exists()
    spans = _spans(directory)
    chain = [
        "faber.run",
        "task",
        "node tdd_build",
        "agent builder",
        "test_run",
    ]
    for parent, child in pairwise(chain):
        assert spans[child]["parentSpanId"] == spans[parent]["spanId"], child
    assert spans["faber.run"]["traceId"] == TRACE
    attributes = {
        a["key"]: next(iter(a["value"].values()))
        for a in spans["agent builder"]["attributes"]
    }
    assert attributes["faber.cost_usd"] == 0.5
    assert attributes["faber.error_type"] == "ValueError"


def test_no_telemetry_file_unless_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FABER_TELEMETRY", raising=False)
    AuditLog(tmp_path / ".faber" / "logs" / "s1").master("node_start", node="a")
    assert not (tmp_path / ".faber" / "telemetry").exists()
