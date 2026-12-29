"""`magister` command line."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Annotated

import typer

import pacta
from magister import config as config_mod

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Magister: host-side orchestrator that drives Faber from chat.",
    epilog="New here? Run `magister help` for the guide.",
)
schema_app = typer.Typer(no_args_is_help=True, help="Shared JSON contracts.")
app.add_typer(schema_app, name="schema")

ConfigOpt = Annotated[
    Path,
    typer.Option(
        "--config", "-c", envvar="MAGISTER_CONFIG", help="magister.yaml"
    ),
]


def _load(path: Path) -> config_mod.MagisterConfig:
    try:
        return config_mod.load(path)
    except config_mod.ConfigError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from None


@schema_app.command("export")
def schema_export(
    directory: Annotated[
        Path, typer.Argument(help="Target directory, e.g. packages/pacta")
    ] = Path("contracts"),
) -> None:
    """Write the Pacta JSON Schema and fixtures (packages/pacta in-repo)."""
    for path in pacta.export(directory):
        typer.echo(path)


@app.command()
def serve(config: ConfigOpt = Path("magister.yaml")) -> None:
    """Poll chat and handle `@magister` commands until stopped."""
    from magister import daemon
    from magister.operations import Magister

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    cfg = _load(config)
    services = daemon.build_services(cfg)
    with services.workspace.lock():
        loop = daemon.Loop(Magister(services), daemon.agent_handler(cfg))
        loop.forever(cfg.limits.poll_seconds)


@app.command()
def check(config: ConfigOpt = Path("magister.yaml")) -> None:
    """Validate the config and report the sandbox tool versions."""
    from magister.sandbox import Sandbox, SandboxError

    cfg = _load(config)
    sandbox = Sandbox(
        cfg.project.clone, cfg.project.sandbox, workshop=cfg.project.workshop
    )
    try:
        versions = sandbox.versions()
    except SandboxError as error:
        typer.echo(f"sandbox: {error}", err=True)
        raise typer.Exit(1) from None
    for tool, version in versions.items():
        typer.echo(f"{tool}: {version}")
    if "missing" in versions.values():
        raise typer.Exit(1)


@app.command()
def sessions(config: ConfigOpt = Path("magister.yaml")) -> None:
    """List the sessions in magister.db as JSON lines."""
    from magister.store import Store
    from magister.workspace import Workspace

    cfg = _load(config)
    store = Store(Workspace(cfg.project.clone).db_path)
    for s in store.all():
        typer.echo(
            json.dumps(
                {
                    "ticket_id": s.ticket_id,
                    "session_id": s.session_id,
                    "status": str(s.status),
                    "pr_branch": s.pr_branch,
                    "pr_url": s.pr_url,
                    "updated_at": s.updated_at,
                }
            )
        )


@app.command("help")
def help_command(
    ctx: typer.Context,
    topic: Annotated[
        list[str] | None,
        typer.Argument(
            help="A help topic or a command name, e.g. 'workflow' or "
            "'schema export'.",
            show_default=False,
        ),
    ] = None,
) -> None:
    """Show the user guide, a help topic or a command's usage."""
    from magister.helptopics import OVERVIEW, TOPICS, topic_list, topic_text

    words = topic or []
    if not words:
        typer.echo(topic_text(OVERVIEW))
        typer.echo("Help topics (magister help <topic>):\n")
        typer.echo(topic_list())
        return
    if len(words) == 1 and words[0] in TOPICS:
        typer.echo(topic_text(words[0]))
        return
    root = ctx.find_root().command
    command = root
    for word in words:
        children = getattr(command, "commands", None) or {}
        command = children.get(word)
        if command is None:
            break
    if command is not None:
        root.main(
            args=[*words, "--help"],
            prog_name=ctx.find_root().info_name,
            standalone_mode=False,
        )
        return
    typer.echo(f"No help topic or command {' '.join(words)!r}.", err=True)
    typer.echo(f"Topics: {', '.join(TOPICS)}. Commands: magister --help.")
    raise typer.Exit(2)
