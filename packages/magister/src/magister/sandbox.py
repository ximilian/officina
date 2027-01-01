"""`faber` and `faber review-fix` in the Workshop sandbox, over `workshop exec`.

Both print one JSON document on stdout and log on stderr. Arguments
are validated identifiers and paths Magister wrote itself; free text (the
objective, feedback, review comments) always travels in files.
"""

from __future__ import annotations

import json
import re
import shlex
from functools import partial
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from magister import logs, process
from magister.telemetry import Telemetry
from pacta import REVIEW_EXIT, ReviewResult

# finished, gate, blocked, environment, aborted
STOP_EXIT = {"finished": 0, "gate": 10, "blocked": 11, "environment": 12,
             "aborted": 13}  # fmt: skip
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_REL = re.compile(r"^\.magister/[A-Za-z0-9_./-]+$")
_BRANCH = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_-]*(?:[./][A-Za-z0-9][A-Za-z0-9_-]*)*$"
)
MAX_JSON = 8 * 1024 * 1024
SANDBOX_PROJECT_DIR = "/project"
GateName = Literal[
    "task_approval",
    "integration",
    "blocked",
    "merge_conflict",
    "verification",
    "conflict_resolution",
]


class SandboxError(RuntimeError):
    pass


class _Lenient(BaseModel):
    # Faber may add fields within schema 1.
    model_config = ConfigDict(extra="ignore", frozen=True)


class Gate(_Lenient):
    name: str
    allowed_actions: list[str] = Field(default_factory=list)
    headless: bool = False
    payload: dict[str, Any] = Field(default_factory=dict)


class BlockedTask(_Lenient):
    task_id: str
    node: str = ""
    recovery: str | None = None
    allowed_actions: list[str] = Field(default_factory=list)
    reason: str = ""


class Integration(_Lenient):
    branch: str
    verified_commit: str | None = None
    merged: list[str] = Field(default_factory=list)


class TaskRow(_Lenient):
    id: str
    status: str
    node: str = ""
    error: str = ""


class StatusUsage(_Lenient):
    cost_usd: float = 0.0


class FaberStatus(_Lenient):
    schema_: Literal[1] = Field(alias="schema")
    session_id: str
    objective: str = ""
    phase: str
    active_node: str = ""
    stop: Literal[
        "finished", "gate", "blocked", "environment", "aborted", "running"
    ]
    gate: Gate | None = None
    blocked: list[BlockedTask] = Field(default_factory=list)
    integration: Integration | None = None
    tasks: list[TaskRow] = Field(default_factory=list)
    usage: StatusUsage = Field(default_factory=StatusUsage)
    error: str = ""


class Finding(_Lenient):
    rule: str
    severity: str
    task_id: str | None = None
    title: str | None = None
    remedy: str | None = None
    command: str | None = None


class DoctorTask(_Lenient):
    id: str
    status: str
    recovery: str | None = None
    build_retries: int | None = None
    reviews_used: int | None = None
    stop_cause: str | None = None
    blocker: str | None = None


class DoctorReport(_Lenient):
    schema_: Literal[1] = Field(alias="schema")
    session_id: str
    phase: str | None = None
    pending_node: str | None = None
    findings: list[Finding] = Field(default_factory=list)
    tasks: list[DoctorTask] = Field(default_factory=list)


def _check_id(value: str, what: str) -> str:
    if not _ID.fullmatch(value):
        raise SandboxError(f"invalid {what}: {value!r}")
    return value


def _check_rel(value: str) -> str:
    if not _REL.fullmatch(value) or ".." in Path(value).parts:
        raise SandboxError(f"invalid sandbox file: {value!r}")
    return value


def _check_branch(value: str) -> str:
    if not _BRANCH.fullmatch(value) or len(value) > 200:
        raise SandboxError(f"invalid branch: {value!r}")
    return value


def _tail(done: process.Completed) -> str:
    # stderr is untrusted log text; keep only a short tail for operators.
    return " ".join((done.stderr or done.stdout).split())[-500:]


class Sandbox:
    def __init__(
        self,
        project_dir: Path,
        name: str,
        run: process.Runner = process.run,
        workshop: str = "workshop",
        log_dir: Path | None = None,
        telemetry: Telemetry | None = None,
    ) -> None:
        self.project_dir = project_dir
        self.name = _check_id(name, "sandbox name")
        self._run = run
        self._workshop = workshop
        self._log_dir = log_dir
        self._telemetry = telemetry

    def _command(self, argv: tuple[str, ...], env: dict[str, str]) -> list[str]:
        # Relative `.magister/` paths resolve against the project mount.
        # The host environment does not cross `workshop exec`.
        assignments = "".join(
            f"{key}={shlex.quote(value)} " for key, value in env.items()
        )
        inner = f"cd {SANDBOX_PROJECT_DIR} && {assignments}{shlex.join(argv)}"
        command = [
            self._workshop,
            "--project",
            str(self.project_dir),
            "exec",
            "-I",
            self.name,
            "--",
            "sh",
            "-c",
            f"bash -lc {shlex.quote(inner)}",
        ]
        return command

    def _exec(
        self, *argv: str, env: dict[str, str] | None = None, **options: Any
    ) -> process.Completed:
        try:
            return self._run(self._command(argv, env or {}), **options)
        except process.ProcessError as error:
            raise SandboxError(str(error)) from None

    def _session_exec(self, session_id: str, *argv: str) -> process.Completed:
        """`_exec` for a long run: logged and traced under its session."""
        options: dict[str, Any] = {}
        if self._log_dir is not None:
            logs.prune(self._log_dir)
            path = logs.log_path(self._log_dir, session_id)
            logs.header(path, shlex.join(argv[:2]))
            options["log"] = path
        if self._telemetry is None:
            return self._exec(*argv, **options)
        with self._telemetry.dispatch(session_id, argv[1]) as run:
            done = self._exec(*argv, env=run.env, **options)
            run.exit_code = done.code
        return done

    @staticmethod
    def _json(done: process.Completed, what: str) -> Any:
        if len(done.stdout) > MAX_JSON:
            raise SandboxError(f"{what}: output too large")
        try:
            return json.loads(done.stdout)
        except json.JSONDecodeError:
            raise SandboxError(
                f"{what} exited {done.code} without JSON: {_tail(done)}"
            ) from None

    # ---------------------------------------------------------- faber

    def _drive(self, session_id: str, *args: str) -> FaberStatus:
        _check_id(session_id, "session id")
        done = self._session_exec(
            session_id, "faber", "run", "-s", session_id, *args
        )
        if done.code not in STOP_EXIT.values():
            raise SandboxError(f"faber run exited {done.code}: {_tail(done)}")
        return self._status(done, "faber run")

    def _status(self, done: process.Completed, what: str) -> FaberStatus:
        try:
            return FaberStatus.model_validate(self._json(done, what))
        except ValidationError as error:
            raise SandboxError(
                f"{what}: unexpected status document: "
                f"{error.error_count()} errors"
            ) from None

    def start(self, session_id: str, objective_file: str) -> FaberStatus:
        return self._drive(
            session_id,
            "--objective-file",
            _check_rel(objective_file),
            "--non-interactive",
        )

    def resume(self, session_id: str) -> FaberStatus:
        return self._drive(session_id, "--non-interactive")

    def decide(
        self,
        session_id: str,
        gate: GateName,
        action: str,
        *,
        feedback_file: str | None = None,
        task_id: str | None = None,
    ) -> FaberStatus:
        args = ["--decision", _check_id(action, "action"), "--gate", gate]
        if feedback_file is not None:
            args += ["--feedback-file", _check_rel(feedback_file)]
        if task_id is not None:
            args += ["--task", _check_id(task_id, "task id")]
        return self._drive(session_id, *args)

    def status(self, session_id: str) -> FaberStatus | None:
        _check_id(session_id, "session id")
        done = self._exec("faber", "status", "-s", session_id, "--json")
        if done.code == 0:
            return self._status(done, "faber status")
        if done.code == 1 and "not found" in _tail(done):
            return None
        raise SandboxError(f"faber status exited {done.code}: {_tail(done)}")

    def doctor(self, session_id: str) -> DoctorReport:
        _check_id(session_id, "session id")
        done = self._exec(
            "faber", "doctor", "-s", session_id, "--export", "--json"
        )
        if done.code != 0:
            raise SandboxError(
                f"faber doctor exited {done.code}: {_tail(done)}"
            )
        try:
            return DoctorReport.model_validate(self._json(done, "faber doctor"))
        except ValidationError:
            raise SandboxError("faber doctor: unexpected report") from None

    def reset(self, session_id: str) -> None:
        """Erase one session (restart of an aborted or failed ticket)."""
        _check_id(session_id, "session id")
        done = self._exec("faber", "reset", "-s", session_id, "-y")
        if done.code != 0:
            raise SandboxError(f"faber reset exited {done.code}: {_tail(done)}")

    def gc(self) -> None:
        done = self._exec("faber", "gc", "-y")
        if done.code != 0:
            raise SandboxError(f"faber gc exited {done.code}: {_tail(done)}")

    # ------------------------------------------------------ faber review-fix

    def review_fix(
        self,
        branch: str,
        context_file: str,
        comments_file: str,
        session_id: str | None = None,
    ) -> ReviewResult:
        execute = (
            partial(self._session_exec, _check_id(session_id, "session id"))
            if session_id
            else self._exec
        )
        done = execute(
            "faber",
            "review-fix",
            "--branch",
            _check_branch(branch),
            "--context-file",
            _check_rel(context_file),
            "--comments-file",
            _check_rel(comments_file),
            "--non-interactive",
        )
        what = "faber review-fix"
        if done.code not in REVIEW_EXIT.values():
            raise SandboxError(f"{what} exited {done.code}: {_tail(done)}")
        try:
            result = ReviewResult.model_validate(self._json(done, what))
        except ValidationError as error:
            raise SandboxError(
                f"{what}: invalid result ({error.error_count()} errors)"
            ) from None
        if REVIEW_EXIT[result.status] != done.code:
            raise SandboxError(
                f"{what}: status {result.status} with exit {done.code}"
            )
        return result

    def versions(self) -> dict[str, str]:
        # review-fix ships inside faber, so one version covers both.
        done = self._exec("faber", "--version")
        return {
            "faber": done.stdout.strip()[:100] if done.code == 0 else "missing"
        }
