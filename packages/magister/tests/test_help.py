from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from magister.cli import app
from magister.helptopics import OVERVIEW, TOPICS, topic_text

runner = CliRunner()
HELP_DIR = Path(__file__).parent.parent / "src/magister/templates/help"


def test_help_topics_match_packaged_files() -> None:
    assert {p.stem for p in HELP_DIR.glob("*.md")} == {OVERVIEW, *TOPICS}
    with pytest.raises(KeyError):
        topic_text("nope")


def test_help_commands_topic_documents_every_cli_option() -> None:
    reference = topic_text("commands")
    missing: list[str] = []

    def walk(command: Any, trail: str) -> None:
        subcommands = getattr(command, "commands", None)
        if subcommands is not None:
            for name, sub in subcommands.items():
                walk(sub, f"{trail} {name}".strip())
            return
        if f"`{trail}`" not in reference:
            missing.append(trail)
        for param in command.params:
            for name in (*param.opts, *param.secondary_opts):
                if name.startswith("-") and name not in reference:
                    missing.append(f"{trail} {name}")

    walk(typer.main.get_command(app), "")
    assert not missing


def test_help_commands_topic_documents_every_chat_command() -> None:
    reference = topic_text("commands")
    instructions = (
        Path(__file__).parent.parent / "src/magister/agent/instructions.md"
    ).read_text()
    for word in (
        "run",
        "approve",
        "reject",
        "abort",
        "retry",
        "resume",
        "replan",
        "diagnose",
        "address-pr",
        "status",
        "help",
    ):
        assert f"`{word}" in instructions, word
        assert f"| `{word}" in reference, word


def test_help_without_arguments_lists_topics_with_summaries() -> None:
    result = runner.invoke(app, ["help"])
    assert result.exit_code == 0, result.output
    assert "# Magister" in result.output
    for name, summary in TOPICS.items():
        assert name in result.output
        assert summary in result.output


@pytest.mark.parametrize("name", sorted(TOPICS))
def test_help_renders_every_topic(name: str) -> None:
    result = runner.invoke(app, ["help", name])
    assert result.exit_code == 0, result.output
    assert result.output.startswith("# ")


@pytest.mark.parametrize("words", [["serve"], ["schema", "export"], ["help"]])
def test_help_command_matches_command_help(words: list[str]) -> None:
    via_help = runner.invoke(app, ["help", *words])
    direct = runner.invoke(app, [*words, "--help"])
    assert via_help.exit_code == 0, via_help.output
    assert via_help.output == direct.output


def test_help_unknown_name_exits_2() -> None:
    result = runner.invoke(app, ["help", "nope"])
    assert result.exit_code == 2
    assert "workflow" in result.output
    assert runner.invoke(app, ["help", "schema", "nope"]).exit_code == 2
