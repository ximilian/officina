"""Traces and metrics of the sandbox runs, exported over OTLP.

Faber cannot reach a collector from the sandbox: it appends OTLP/JSON lines
to `<clone>/.faber/telemetry/`, and Magister relays them from the host.
That file is written by the sandbox, so it is untrusted: symlinks are
refused and lines are size capped. Export needs the `otel` extra and an
endpoint; without them only the Faber file is produced.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any
from urllib.parse import unquote

import httpx

from magister import logs

log = logging.getLogger("magister")

ENDPOINT_ENV = "OTEL_EXPORTER_OTLP_ENDPOINT"
RELAY_SECONDS = 5.0
MAX_LINE = 1024 * 1024


def spans_path(clone: Path, session_id: str) -> Path:
    return clone / ".faber" / "telemetry" / f"{session_id}.otlp.jsonl"


def open_spans(clone: Path, session_id: str) -> IO[bytes] | None:
    path = spans_path(clone, session_id)
    if path.parent.is_symlink() or path.parent.parent.is_symlink():
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    return os.fdopen(fd, "rb")


def _lines(handle: IO[bytes]) -> Iterator[bytes]:
    """Complete lines from the current position; oversized ones are skipped."""
    skipping = False
    while True:
        start = handle.tell()
        line = handle.readline(MAX_LINE)
        complete = line.endswith(b"\n")
        if not complete and len(line) < MAX_LINE:
            handle.seek(start)
            return
        if complete and not skipping:
            yield line
        skipping = not complete


def _spans(document: Any) -> Iterator[dict[str, Any]]:
    try:
        for resource in document["resourceSpans"]:
            for scope in resource["scopeSpans"]:
                yield from (s for s in scope["spans"] if isinstance(s, dict))
    except KeyError, TypeError:
        return


def _attributes(span: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for item in span.get("attributes") or []:
        try:
            [value] = item["value"].values()
            values[str(item["key"])] = value
        except AttributeError, KeyError, TypeError, ValueError:
            continue
    return values


def describe(line: bytes) -> Iterator[str]:
    """One readable line per span of an OTLP/JSON line."""
    try:
        document = json.loads(line)
    except ValueError:
        return
    for span in _spans(document):
        try:
            start = int(span["startTimeUnixNano"])
            seconds = (int(span["endTimeUnixNano"]) - start) / 1e9
            when = datetime.fromtimestamp(start / 1e9, UTC)
        except KeyError, TypeError, ValueError, OverflowError, OSError:
            continue
        attributes = " ".join(
            f"{key.removeprefix('faber.')}={value}"
            for key, value in _attributes(span).items()
            if key != "faber.session_id"
        )
        yield logs.clean(
            f"{when:%H:%M:%S} {seconds:8.1f}s "
            f"{span.get('name', '?')} {attributes}".replace("\n", " ")
        )


def events(clone: Path, session_id: str, follow: bool) -> Iterator[str]:
    handle = None
    while (handle := open_spans(clone, session_id)) is None:
        if not follow:
            return
        time.sleep(logs.POLL_SECONDS)
    with handle:
        while True:
            for line in _lines(handle):
                yield from describe(line)
            if not follow:
                return
            time.sleep(logs.POLL_SECONDS)


def _headers() -> dict[str, str]:
    pairs = os.environ.get("OTEL_EXPORTER_OTLP_HEADERS", "").split(",")
    return {
        key.strip(): unquote(value.strip())
        for key, sep, value in (p.partition("=") for p in pairs)
        if sep and key.strip()
    }


@dataclass
class Instruments:
    tracer: Any
    propagator: Any
    runs: Any
    duration: Any
    test_failures: Any
    cost: Any


def _instruments(endpoint: str) -> Instruments | None:
    try:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import (
            OTLPMetricExporter,
        )
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import (
            PeriodicExportingMetricReader,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.trace.propagation.tracecontext import (
            TraceContextTextMapPropagator,
        )
    except ImportError:
        log.warning(
            "telemetry: install officina-magister[otel] to export to %s",
            endpoint,
        )
        return None
    resource = Resource.create({"service.name": "magister"})
    traces = TracerProvider(resource=resource)
    traces.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces"))
    )
    metrics = MeterProvider(
        resource=resource,
        metric_readers=[
            PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics")
            )
        ],
    )
    meter = metrics.get_meter("magister")
    return Instruments(
        tracer=traces.get_tracer("magister"),
        propagator=TraceContextTextMapPropagator(),
        runs=meter.create_counter("magister.faber.runs"),
        duration=meter.create_histogram("magister.faber.duration", unit="s"),
        test_failures=meter.create_counter("magister.faber.test_failures"),
        cost=meter.create_counter("magister.faber.cost", unit="USD"),
    )


@dataclass
class Dispatch:
    """One sandbox command: the environment to give it and its outcome."""

    env: dict[str, str] = field(default_factory=dict)
    exit_code: int | None = None


class Telemetry:
    def __init__(
        self,
        clone: Path,
        offsets: Path,
        endpoint: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        self.clone = clone
        self.offsets = offsets
        self.endpoint = endpoint.rstrip("/")
        self._instruments = (
            _instruments(self.endpoint) if self.endpoint else None
        )
        self._client = client or httpx.Client(timeout=10.0)

    @contextmanager
    def dispatch(self, session_id: str, command: str) -> Iterator[Dispatch]:
        run = Dispatch({"FABER_TELEMETRY": "1"})
        inst = self._instruments
        if inst is None:
            yield run
            return
        from opentelemetry.trace import set_span_in_context

        started = time.monotonic()
        stop = threading.Event()
        relay = threading.Thread(
            target=self._follow, args=(session_id, stop), daemon=True
        )
        attributes = {"faber.command": command}
        with inst.tracer.start_as_current_span(
            f"magister.{command}",
            attributes={**attributes, "faber.session_id": session_id},
        ) as span:
            carrier: dict[str, str] = {}
            inst.propagator.inject(carrier, set_span_in_context(span))
            if "traceparent" in carrier:
                run.env["TRACEPARENT"] = carrier["traceparent"]
            relay.start()
            try:
                yield run
            finally:
                stop.set()
                relay.join()
                outcome = {**attributes, "exit_code": str(run.exit_code)}
                inst.runs.add(1, outcome)
                inst.duration.record(time.monotonic() - started, attributes)

    def _follow(self, session_id: str, stop: threading.Event) -> None:
        while True:
            stopping = stop.wait(RELAY_SECONDS)
            try:
                self.relay(session_id)
            except Exception:  # telemetry must not break a run
                log.warning("telemetry relay failed", exc_info=True)
            if stopping:
                return

    def relay(self, session_id: str) -> None:
        """Forward the new span lines; a failed one is retried next time."""
        handle = open_spans(self.clone, session_id)
        if handle is None or not self.endpoint:
            return
        cursor = self.offsets / f"{session_id}.offset"
        with handle:
            try:
                offset = int(cursor.read_text())
            except OSError, ValueError:
                offset = 0
            if offset > os.fstat(handle.fileno()).st_size:
                offset = 0
            handle.seek(offset)
            for line in _lines(handle):
                if not self._send(line):
                    return
                cursor.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                cursor.write_text(str(handle.tell()))

    def _send(self, line: bytes) -> bool:
        try:
            document = json.loads(line)
        except ValueError:
            return True
        spans = list(_spans(document))
        if not spans:
            return True
        try:
            response = self._client.post(
                f"{self.endpoint}/v1/traces",
                content=line,
                headers={**_headers(), "content-type": "application/json"},
            )
        except httpx.HTTPError as error:
            log.warning("telemetry export failed: %s", type(error).__name__)
            return False
        if response.is_server_error or response.status_code == 429:
            log.warning("telemetry export failed: %s", response.status_code)
            return False
        self._count(spans)
        return True

    def _count(self, spans: list[dict[str, Any]]) -> None:
        inst = self._instruments
        if inst is None:
            return
        for span in spans:
            attributes = _attributes(span)
            failed = attributes.get("faber.outcome") != "passed"
            if span.get("name") == "test_run" and failed:
                inst.test_failures.add(1)
            cost = attributes.get("faber.cost_usd")
            if isinstance(cost, int | float) and cost > 0:
                inst.cost.add(cost)
