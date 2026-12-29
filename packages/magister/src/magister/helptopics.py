"""Packaged user guide behind `magister help`."""

from __future__ import annotations

from importlib import resources

OVERVIEW = "overview"

TOPICS: dict[str, str] = {
    "workflow": "From a ticket to a merged PR, step by step",
    "commands": "Mattermost commands and every CLI command and option",
    "config": "The magister.yaml reference",
    "adapters": "Mattermost, Jira, Vikunja, GitHub and Forgejo settings",
    "security": "Secrets, approvers, untrusted text and what is pushed",
    "deploy": "Local stack, Juju machine, systemd and credentials",
    "contracts": "What Magister exchanges with Faber in the sandbox",
}


def topic_text(name: str) -> str:
    if name != OVERVIEW and name not in TOPICS:
        raise KeyError(name)
    return (
        resources.files("magister")
        .joinpath("templates", "help", f"{name}.md")
        .read_text(encoding="utf-8")
    )


def topic_list() -> str:
    width = max(map(len, TOPICS))
    return "\n".join(
        f"  {name.ljust(width)}  {summary}" for name, summary in TOPICS.items()
    )
