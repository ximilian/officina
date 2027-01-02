from __future__ import annotations

import pytest
from typer.testing import CliRunner

from magister import views
from magister.cli import app
from pacta import ui


def test_help_renders_markdown_only_on_a_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["help"]).output.startswith("# ")

    monkeypatch.setattr(ui, "interactive", lambda: True)
    result = runner.invoke(app, ["help"])
    assert result.exit_code == 0, result.output
    assert "# Magister" not in result.output
    assert "Magister" in result.output


def test_status_view_escapes_sandbox_text(
    capsys: pytest.CaptureFixture[str],
) -> None:
    views.print_status(
        "PROJ-1",
        {
            "stop": "gate",
            "phase": "executing",
            "gate": "merge_conflict",
            "allowed_actions": ["abort"],
            "conflict": {"files": ["a.py", "b.py"]},
            "error": "[/red]\x1b]0;title\x07",
            "blocked": [],
            "tasks": [{"id": "t-export", "status": "blocked"}],
            "cost_usd": 0.5,
        },
    )
    out = capsys.readouterr().out
    assert "a.py, b.py" in out
    assert "t-export" in out
    assert "[/red]" in out
    assert "\x1b]" not in out
