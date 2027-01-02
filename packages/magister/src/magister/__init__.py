"""Magister: drives Faber in a Workshop sandbox from chat, tracker and forge."""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

from magister import process

# Written by deploy/juju/install.sh: the deployed copy has no `.git`.
COMMIT_FILE = Path(__file__).with_name("GIT_COMMIT")


def _commit() -> str:
    if COMMIT_FILE.is_file():
        return COMMIT_FILE.read_text().strip()
    # An officina checkout: <root>/packages/magister/src/magister/__init__.py.
    root = Path(__file__).resolve().parents[4]
    if not (root / ".git").exists():
        return ""
    argv = ["git", "-C", str(root), "describe", "--always", "--dirty"]
    try:
        done = process.run([*argv, "--exclude=*"], timeout=10)
    except process.ProcessError:
        return ""
    return done.stdout.strip() if done.code == 0 else ""


def version_string() -> str:
    """The package version, followed by the commit when known (as Faber's)."""
    base = version("officina-magister")
    commit = _commit()
    return f"{base}.{commit}" if commit else base
