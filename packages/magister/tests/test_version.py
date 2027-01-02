from __future__ import annotations

import logging
from pathlib import Path

import pytest
from typer.testing import CliRunner

import magister
from magister.cli import app

runner = CliRunner()


def test_version_prefers_the_deployed_commit_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stamp = tmp_path / "GIT_COMMIT"
    stamp.write_text("abc1234-dirty\n")
    monkeypatch.setattr(magister, "COMMIT_FILE", stamp)
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0, result.output
    assert result.output.endswith(".abc1234-dirty\n")
    assert result.output == f"{magister.version_string()}\n"


def test_serve_logs_the_version(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    result = runner.invoke(app, ["serve", "-c", str(tmp_path / "none.yaml")])
    assert result.exit_code == 1
    assert f"magister {magister.version_string()}" in caplog.messages
