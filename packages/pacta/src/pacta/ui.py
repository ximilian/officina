"""Terminal look shared by the Faber and Magister command lines.

Not a contract: nothing here crosses the host/sandbox boundary, and
``import pacta`` does not load it.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Iterable, Sequence

from rich.console import Console, Group, RenderableType
from rich.markdown import Markdown
from rich.markup import escape
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

# Faber's task statuses and phases; its StrEnums match the plain string keys.
TASK_STYLE = {
    "pending": "dim",
    "running": "cyan",
    "blocked": "yellow",
    "completed": "green",
    "failed": "red",
}
PHASE_STYLE = {
    "planning": "cyan",
    "awaiting_approval": "yellow",
    "executing": "cyan",
    "reconciling": "cyan",
    "documenting": "cyan",
    "awaiting_integration": "magenta",
    "completed": "green",
    "aborted": "red",
}

_MERMAID_BLOCK = re.compile(r"```mermaid\s*\n(.*?)```", re.DOTALL)


def console(*, stderr: bool = False) -> Console:
    return Console(stderr=stderr, highlight=False)


def interactive() -> bool:
    """Whether stdout is a terminal; piped output stays machine readable."""
    return sys.stdout.isatty()


def styled(value: str, styles: dict[str, str]) -> str:
    style = styles.get(value)
    return f"[{style}]{escape(value)}[/]" if style else escape(value)


def table(
    title: str, columns: Sequence[str], rows: Iterable[Sequence[str]]
) -> Table:
    """A titled table; cells are Rich markup, so escape untrusted text."""
    result = Table(title=title)
    for column in columns:
        result.add_column(column, overflow="fold")
    for row in rows:
        result.add_row(*row)
    return result


def summary_panel(title: str, rows: Iterable[tuple[str, str]]) -> Panel:
    grid = Table.grid(padding=(0, 2))
    for label, value in rows:
        grid.add_row(label, value)
    return Panel(grid, title=title)


def extract_mermaid(markdown: str) -> list[str]:
    return [block.strip() for block in _MERMAID_BLOCK.findall(markdown)]


def _ascii(diagram: str) -> str | None:
    binary = shutil.which("mermaid-ascii")
    if binary is None:
        return None
    proc = subprocess.run(
        [binary],
        input=diagram,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return proc.stdout if proc.returncode == 0 and proc.stdout.strip() else None


def render_diagram(diagram: str, title: str) -> RenderableType:
    art = _ascii(diagram)
    body: RenderableType = (
        Text(art)
        if art
        else Syntax(diagram, "text", theme="ansi_dark", word_wrap=True)
    )
    return Panel(body, title=title, border_style="cyan")


def render_document(
    console: Console, markdown: str, *, diagrams_only: bool = False
) -> int:
    diagrams = extract_mermaid(markdown)
    if diagrams_only:
        console.print(
            Group(
                *(
                    render_diagram(d, f"Diagram {i + 1}")
                    for i, d in enumerate(diagrams)
                )
            )
        )
        return len(diagrams)
    cursor = 0
    for index, match in enumerate(_MERMAID_BLOCK.finditer(markdown), start=1):
        prose = markdown[cursor : match.start()].strip()
        if prose:
            console.print(Markdown(prose))
        console.print(
            render_diagram(match.group(1).strip(), f"Diagram {index}")
        )
        cursor = match.end()
    tail = markdown[cursor:].strip()
    if tail:
        console.print(Markdown(tail))
    return len(diagrams)
