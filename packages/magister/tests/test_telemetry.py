from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace.propagation.tracecontext import (
    TraceContextTextMapPropagator,
)

from magister import process, telemetry
from magister.sandbox import Sandbox

SPAN = {
    "name": "test_run",
    "startTimeUnixNano": "1000000000",
    "endTimeUnixNano": "3500000000",
    "attributes": [
        {"key": "faber.outcome", "value": {"stringValue": "failed"}}
    ],
}


@pytest.fixture(autouse=True)
def _no_exporters(monkeypatch: pytest.MonkeyPatch) -> None:
    instruments = telemetry.Instruments(
        TracerProvider().get_tracer("test"),
        TraceContextTextMapPropagator(),
        *(MagicMock() for _ in range(4)),
    )
    monkeypatch.setattr(telemetry, "_instruments", lambda _url: instruments)


def _line(span: dict = SPAN) -> str:
    return json.dumps({"resourceSpans": [{"scopeSpans": [{"spans": [span]}]}]})


def _write(clone: Path, text: str) -> Path:
    path = telemetry.spans_path(clone, "p-1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_events_describes_complete_lines_only(tmp_path: Path) -> None:
    _write(tmp_path, f"{_line()}\nnot json\n{_line()}")
    assert list(telemetry.events(tmp_path, "p-1", follow=False)) == [
        "00:00:01      2.5s test_run outcome=failed"
    ]


def test_symlinked_span_file_is_refused(tmp_path: Path) -> None:
    secret = tmp_path / "secret"
    secret.write_text(f"{_line()}\n")
    path = telemetry.spans_path(tmp_path, "p-1")
    path.parent.mkdir(parents=True)
    path.symlink_to(secret)
    assert telemetry.open_spans(tmp_path, "p-1") is None


def test_relay_sends_new_lines_once_and_retries_failures(
    tmp_path: Path,
) -> None:
    sent: list[bytes] = []
    codes = [503, 200, 200]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/traces"
        code = codes.pop(0)
        if code == 200:
            sent.append(request.content)
        return httpx.Response(code)

    exporter = telemetry.Telemetry(
        tmp_path,
        tmp_path / "offsets",
        "http://collector:4318/",
        httpx.Client(transport=httpx.MockTransport(handler)),
    )
    path = _write(tmp_path, f"{_line()}\n")
    exporter.relay("p-1")
    assert sent == []
    exporter.relay("p-1")
    with path.open("a") as handle:
        handle.write(f"{_line()}\n")
    exporter.relay("p-1")
    exporter.relay("p-1")
    assert len(sent) == 2


def test_sandbox_passes_trace_context_into_the_sandbox(tmp_path: Path) -> None:
    calls: list[tuple[list[str], dict]] = []

    def run(argv, **options):
        calls.append((list(argv), options))
        status = {"schema": 1, "session_id": "p-1", "phase": "x",
                  "stop": "finished"}  # fmt: skip
        return process.Completed(0, json.dumps(status))

    sandbox = Sandbox(
        tmp_path,
        "faber",
        run=run,
        log_dir=tmp_path / "logs",
        telemetry=telemetry.Telemetry(
            tmp_path, tmp_path / "logs", "http://collector:4318"
        ),
    )
    sandbox.resume("p-1")
    [(argv, options)] = calls
    assert "FABER_TELEMETRY=1 TRACEPARENT=00-" in argv[-1]
    assert options["log"] == tmp_path / "logs" / "p-1.log"
    assert "faber run" in options["log"].read_text()
