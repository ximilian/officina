from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from magister import logs, process
from magister.cli import app
from magister.sandbox import FaberStatus, Sandbox
from magister.workspace import Workspace


def _config(tmp_path: Path) -> Path:
    clone = tmp_path / "clone"
    clone.mkdir()
    config = tmp_path / "magister.yaml"
    config.write_text(
        f"project: {{clone: {clone}, sandbox: faber}}\n"
        "chat: {type: mattermost}\ntracker: {type: vikunja}\n"
        "forge: {type: forgejo}\napprovers: [u]\n"
    )
    return config


def test_run_appends_stderr_to_the_log_as_it_arrives(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "p-1.log"
    script = (
        "import pathlib, sys\n"
        "print('one', file=sys.stderr, flush=True)\n"
        f"print(pathlib.Path({str(path)!r}).read_text(), end='')\n"
    )
    first = process.run([sys.executable, "-c", script], log=path)
    assert first.stdout == "one\n" and first.stderr == "one\n"
    second = process.run(
        [sys.executable, "-c", "import sys; sys.stderr.write('two')"], log=path
    )
    assert second.stderr == "two"
    assert path.read_text() == "one\ntwo"
    assert path.stat().st_mode & 0o777 == 0o600


def test_prune_removes_logs_older_than_30_days(tmp_path: Path) -> None:
    old, new = tmp_path / "old.log", tmp_path / "new.log"
    for path, age in ((old, 31), (new, 29)):
        path.write_text("x")
        stamp = path.stat().st_mtime - age * 86400
        os.utime(path, (stamp, stamp))
    logs.prune(tmp_path)
    assert not old.exists() and new.exists()


def test_logs_command_strips_control_characters(tmp_path: Path) -> None:
    config = _config(tmp_path)
    clone = tmp_path / "clone"
    args = ["logs", "PROJ-1", "-c", str(config)]
    assert CliRunner().invoke(app, args).exit_code == 1
    path = logs.log_path(Workspace(clone).log_dir, "proj-1")
    logs.header(path, "faber run")
    with path.open("a") as handle:
        handle.write("\x1b]0;title\x07done\n")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "faber run\n]0;titledone" in result.output


def test_status_command_prints_the_redacted_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = FaberStatus.model_validate(
        {
            "schema": 1,
            "session_id": "proj-1",
            "phase": "building",
            "stop": "running",
            "objective": "SECRET",
        }
    )
    monkeypatch.setattr(Sandbox, "status", lambda _self, _id: found)
    config = _config(tmp_path)
    result = CliRunner().invoke(app, ["status", "PROJ-1", "-c", str(config)])
    assert result.exit_code == 0, result.output
    assert "running" in result.output and "SECRET" not in result.output
