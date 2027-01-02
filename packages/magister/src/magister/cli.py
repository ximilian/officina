"""`magister` command line."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Annotated

import typer

import pacta
from magister import config as config_mod
from magister import version_string, views
from pacta import ui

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
    logging.info("magister %s", version_string())
    cfg = _load(config)
    services = daemon.build_services(cfg)
    with services.workspace.lock():
        loop = daemon.Loop(Magister(services), daemon.agent_handler(cfg))
        loop.forever(cfg.limits.poll_seconds)


@app.command()
def version() -> None:
    """Print the Magister version."""
    typer.echo(version_string())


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
    if ui.interactive():
        views.print_versions(versions)
    else:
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
    found = [
        {
            "ticket_id": s.ticket_id,
            "session_id": s.session_id,
            "status": str(s.status),
            "pr_branch": s.pr_branch,
            "pr_url": s.pr_url,
            "updated_at": s.updated_at,
        }
        for s in store.all()
    ]
    if ui.interactive():
        views.print_sessions(found)
        return
    for item in found:
        typer.echo(json.dumps(item))


TicketArg = Annotated[str, typer.Argument(help="Ticket id, e.g. PROJ-123")]


@app.command()
def status(
    ticket: TicketArg, config: ConfigOpt = Path("magister.yaml")
) -> None:
    """Ask Faber where a ticket's session is, even while it runs."""
    from magister.operations import session_id_for, status_brief
    from magister.sandbox import Sandbox, SandboxError

    cfg = _load(config)
    sandbox = Sandbox(
        cfg.project.clone, cfg.project.sandbox, workshop=cfg.project.workshop
    )
    try:
        found = sandbox.status(session_id_for(ticket))
    except SandboxError as error:
        typer.echo(f"sandbox: {error}", err=True)
        raise typer.Exit(1) from None
    if found is None:
        typer.echo(f"{ticket} has no Faber session", err=True)
        raise typer.Exit(1)
    brief = status_brief(found.model_dump(mode="json", by_alias=True))
    if ui.interactive():
        views.print_status(ticket, brief)
        return
    typer.echo(json.dumps(brief))


@app.command("logs")
def logs_command(
    ticket: TicketArg,
    follow: Annotated[
        bool, typer.Option("--follow", "-f", help="Keep printing new output.")
    ] = False,
    events: Annotated[
        bool,
        typer.Option("--events", help="Show Faber's telemetry spans instead."),
    ] = False,
    config: ConfigOpt = Path("magister.yaml"),
) -> None:
    """Print the output of a ticket's Faber runs."""
    from magister import logs, telemetry
    from magister.operations import session_id_for
    from magister.workspace import Workspace

    workspace = Workspace(_load(config).project.clone)
    session_id = session_id_for(ticket)
    path = (
        telemetry.spans_path(workspace.clone, session_id)
        if events
        else logs.log_path(workspace.log_dir, session_id)
    )
    if not follow and not path.is_file():
        typer.echo(f"no log for {ticket}: {path}", err=True)
        raise typer.Exit(1)
    try:
        if events:
            for line in telemetry.events(workspace.clone, session_id, follow):
                typer.echo(line)
            return
        while not path.is_file():
            time.sleep(logs.POLL_SECONDS)
        for chunk in logs.read(path, follow):
            typer.echo(chunk, nl=False)
    except KeyboardInterrupt:
        raise typer.Exit(0) from None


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

    def show(text: str) -> None:
        if ui.interactive():
            ui.render_document(ui.console(), text)
        else:
            typer.echo(text)

    words = topic or []
    if not words:
        show(topic_text(OVERVIEW))
        typer.echo("Help topics (magister help <topic>):\n")
        typer.echo(topic_list())
        return
    if len(words) == 1 and words[0] in TOPICS:
        show(topic_text(words[0]))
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
