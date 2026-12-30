"""Audit events as OpenTelemetry spans in an OTLP/JSON file.

Enabled by `FABER_TELEMETRY=1` and the `otel` extra. The sandbox has no
collector access, so spans are appended to
`.faber/telemetry/<session>.otlp.jsonl` for the host to relay. Only
metadata is recorded: never prompts, replies, output or error messages.
A span is written when it ends, and `TRACEPARENT` joins the caller's trace.
"""

from __future__ import annotations

import atexit
import base64
import json
import os
import sys
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from faber.audit import UsageTotals

RETENTION_DAYS = 30
_USAGE_EVENTS = frozenset({"llm_turn", "llm_usage", "structured_output"})
_ATTRIBUTES = (
    "node",
    "source",
    "operation",
    "attempt",
    "outcome",
    "exit_code",
    "route",
    "status",
    "model",
    "reason",
    "gate",
    "action",
)

_lock = threading.RLock()
_recorders: dict[Path, Recorder] = {}
_disabled = False


def prune(directory: Path, days: int = RETENTION_DAYS) -> None:
    cutoff = time.time() - days * 86400
    for path in directory.glob("*.otlp.jsonl"):
        if path.stat().st_mtime < cutoff:
            path.unlink(missing_ok=True)


def record(
    session_dir: Path,
    task_id: str | None,
    event: str,
    fields: Mapping[str, Any],
) -> None:
    """Feed one audit event; a telemetry failure never stops the run."""
    global _disabled
    with _lock:
        if _disabled:
            return
        try:
            recorder = _recorders.get(session_dir)
            if recorder is None:
                recorder = _recorders[session_dir] = Recorder(session_dir)
                atexit.register(recorder.close)
            recorder.record(task_id, event, fields)
        except Exception as error:
            _disabled = True
            hint = (
                "install officina-faber[otel]"
                if isinstance(error, ImportError)
                else f"{type(error).__name__}: {error}"
            )
            print(f"faber: telemetry disabled: {hint}", file=sys.stderr)


def _hex_ids(document: dict[str, Any]) -> dict[str, Any]:
    # OTLP/JSON wants hex ids; protobuf's JSON mapping emits base64.
    for resource in document.get("resourceSpans", []):
        for scope in resource.get("scopeSpans", []):
            for span in scope.get("spans", []):
                for key in ("traceId", "spanId", "parentSpanId"):
                    if key in span:
                        span[key] = base64.b64decode(span[key]).hex()
    return document


class Recorder:
    def __init__(self, session_dir: Path) -> None:
        from google.protobuf.json_format import MessageToDict
        from opentelemetry.exporter.otlp.proto.common.trace_encoder import (
            encode_spans,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import (
            SimpleSpanProcessor,
            SpanExporter,
            SpanExportResult,
        )
        from opentelemetry.trace import set_span_in_context
        from opentelemetry.trace.propagation.tracecontext import (
            TraceContextTextMapPropagator,
        )

        self.session_id = session_dir.name
        directory = session_dir.parent.parent / "telemetry"
        directory.mkdir(parents=True, exist_ok=True)
        prune(directory)
        path = directory / f"{self.session_id}.otlp.jsonl"

        class FileExporter(SpanExporter):
            def export(self, spans: Any) -> SpanExportResult:
                document = MessageToDict(
                    encode_spans(spans), use_integers_for_enums=True
                )
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(_hex_ids(document)) + "\n")
                return SpanExportResult.SUCCESS

        provider = TracerProvider(
            resource=Resource.create({"service.name": "faber"}),
            shutdown_on_exit=False,
        )
        provider.add_span_processor(SimpleSpanProcessor(FileExporter()))
        self._tracer = provider.get_tracer("faber")
        self._in = set_span_in_context
        parent = TraceContextTextMapPropagator().extract(
            {"traceparent": os.environ.get("TRACEPARENT", "")}
        )
        self._root = self._tracer.start_span(
            "faber.run",
            context=parent,
            attributes={"faber.session_id": self.session_id},
        )
        # Keys are (task_id, kind, name), in the order the spans started.
        self._open: dict[tuple[str, str, str], Any] = {}
        self._usage: dict[tuple[str, str, str], UsageTotals] = {}

    def _parent(self, task: str, operation: str = "") -> Any:
        found = self._open.get((task, "operation", operation))
        if found is not None:
            return found
        for key in reversed(self._open):
            if key[0] == task and key[1] == "node":
                return self._open[key]
        return self._task(task) if task else self._root

    def _start(
        self,
        name: str,
        parent: Any,
        attributes: dict[str, Any],
        start_time: int | None = None,
    ) -> Any:
        return self._tracer.start_span(
            name,
            context=self._in(parent),
            attributes=attributes,
            start_time=start_time,
        )

    def _task(self, task: str) -> Any:
        key = (task, "task", task)
        if key not in self._open:
            self._open[key] = self._start(
                "task", self._root, {"faber.task_id": task}
            )
        return self._open[key]

    def _end(
        self,
        key: tuple[str, str, str],
        attributes: dict[str, Any],
        failed: bool = False,
    ) -> None:
        from opentelemetry.trace import StatusCode

        span = self._open.pop(key, None)
        self._usage.pop(key, None)
        if span is None:
            return
        span.set_attributes(attributes)
        if failed:
            span.set_status(StatusCode.ERROR)
        span.end()

    def record(
        self, task_id: str | None, event: str, fields: Mapping[str, Any]
    ) -> None:
        task = task_id or str(fields.get("task_id") or "")
        attributes: dict[str, Any] = {
            f"faber.{name}": value
            if isinstance(value, bool | int | float)
            else str(value)[:200]
            for name in _ATTRIBUTES
            if (value := fields.get(name)) not in (None, "")
        }
        if task:
            attributes["faber.task_id"] = task
        # Only the exception class: messages can quote project content.
        if error := fields.get("error"):
            kind = str(error).partition(":")[0]
            if kind.isidentifier():
                attributes["faber.error_type"] = kind
        node = str(fields.get("node", ""))
        operation = str(fields.get("operation", ""))
        key = (task, "operation", operation)
        match event:
            case "node_start":
                parent = self._task(task) if task else self._root
                self._open[(task, "node", node)] = self._start(
                    f"node {node}", parent, attributes
                )
            case "node_end" | "node_error":
                self._end(
                    (task, "node", node), attributes, event == "node_error"
                )
            case "operation_started":
                self._open[key] = self._start(
                    f"agent {fields.get('source', '?')}",
                    self._parent(task),
                    attributes,
                )
            case "operation_completed" | "operation_failed":
                self._end(key, attributes, event == "operation_failed")
            case "test_run":
                seconds = float(fields.get("duration_seconds") or 0)
                span = self._start(
                    "test_run",
                    self._parent(task, operation),
                    attributes,
                    time.time_ns() - int(seconds * 1e9),
                )
                span.end()
            case "task_dispatch":
                self._task(task)
            case "task_settled" | "task_error":
                for open_key in reversed(list(self._open)):
                    if open_key[0] == task and open_key[1] != "task":
                        self._end(open_key, {})
                self._end(
                    (task, "task", task), attributes, event == "task_error"
                )
            case _ if event in _USAGE_EVENTS and "usage" in fields:
                self._add_usage(key, task, operation, fields["usage"])
            case "human_decision":
                self._start(event, self._parent(task), attributes).end()

    def _add_usage(
        self,
        key: tuple[str, str, str],
        task: str,
        operation: str,
        usage: Any,
    ) -> None:
        span = self._parent(task, operation)
        if key not in self._open:
            key = next(k for k, v in self._all() if v is span)
        total = self._usage.get(key, UsageTotals()) + UsageTotals.from_usage(
            usage
        )
        self._usage[key] = total
        span.set_attributes(
            {
                "faber.input_tokens": total.input_tokens,
                "faber.output_tokens": total.output_tokens,
                "faber.cost_usd": float(total.cost_usd),
            }
        )

    def _all(self) -> list[tuple[tuple[str, str, str], Any]]:
        return [*self._open.items(), (("", "root", ""), self._root)]

    def close(self) -> None:
        with _lock:
            for key in reversed(list(self._open)):
                self._end(key, {})
            self._root.end()
