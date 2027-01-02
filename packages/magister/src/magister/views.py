"""Rich views of CLI output, shown only on a terminal."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from magister.logs import clean
from pacta import ui

_SESSION_STYLE = {
    "running": "cyan",
    "plan_review": "yellow",
    "blocked": "yellow",
    "environment": "red",
    "conflict_review": "yellow",
    "integration": "magenta",
    "pr_open": "green",
    "addressing": "cyan",
    "aborted": "red",
    "failed": "red",
}


def _text(value: object) -> str:
    # Sandbox data must drive neither the terminal nor Rich markup.
    return ui.escape(clean(str(value))) if value else "-"


def _styled(value: object, styles: dict[str, str]) -> str:
    return ui.styled(clean(str(value)), styles) if value else "-"


def print_versions(versions: Mapping[str, str]) -> None:
    rows = [
        (
            _text(tool),
            "[red]missing[/]" if version == "missing" else _text(version),
        )
        for tool, version in versions.items()
    ]
    ui.console().print(ui.table("Sandbox", ("Tool", "Version"), rows))


def print_sessions(sessions: Sequence[Mapping[str, Any]]) -> None:
    rows = [
        (
            _text(s["ticket_id"]),
            _text(s["session_id"]),
            _styled(s["status"], _SESSION_STYLE),
            _text(s["pr_branch"]),
            _text(s["pr_url"]),
            _text(s["updated_at"]),
        )
        for s in sessions
    ]
    columns = ("Ticket", "Session", "Status", "Branch", "PR", "Updated")
    ui.console().print(ui.table("Sessions", columns, rows))


def print_status(ticket: str, brief: Mapping[str, Any]) -> None:
    summary = [
        ("Ticket", _text(ticket)),
        ("Stop", _text(brief["stop"])),
        ("Phase", _styled(brief["phase"], ui.PHASE_STYLE)),
    ]
    if brief["gate"]:
        summary.append(
            ("Pending approval", f"[bold yellow]{_text(brief['gate'])}[/]")
        )
        summary.append(("Actions", _text(", ".join(brief["allowed_actions"]))))
    conflict = brief["conflict"]
    if conflict:
        summary.extend(
            (
                f"Conflict {key}",
                _text(", ".join(value) if key == "files" else value),
            )
            for key, value in conflict.items()
        )
    if brief["error"]:
        summary.append(("Error", f"[red]{_text(brief['error'])}[/]"))
    summary.append(("Cost", f"${brief['cost_usd']}"))
    console = ui.console()
    console.print(ui.summary_panel("Faber status", summary))
    if brief["tasks"]:
        rows = [
            (_text(t["id"]), _styled(t["status"], ui.TASK_STYLE))
            for t in brief["tasks"]
        ]
        console.print(ui.table("Tasks", ("Task", "Status"), rows))
    if brief["blocked"]:
        rows = [
            (
                _text(b["task_id"]),
                _text(b["recovery"]),
                _text(", ".join(b["allowed_actions"])),
                _text(b["reason"]),
            )
            for b in brief["blocked"]
        ]
        columns = ("Task", "Recovery", "Actions", "Reason")
        console.print(ui.table("Blocked", columns, rows))
