from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from magister.adapters.base import ChatEvent
from magister.config import MagisterConfig
from magister.git import Git
from magister.operations import Magister, Services
from magister.store import Store
from magister.workspace import Workspace
from tests.core_fakes import (
    APPROVER,
    FakeChat,
    FakeForge,
    FakeSandbox,
    FakeTracker,
    commit_file,
    git,
)


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    for name in ("GIT_DIR", "GIT_WORK_TREE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.com")


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path]:
    origin = tmp_path / "origin.git"
    origin.mkdir()
    git(origin, "init", "-q", "--bare", "-b", "main")
    clone = tmp_path / "clone"
    clone.mkdir()
    git(clone, "init", "-q", "-b", "main")
    commit_file(clone, "README.md", "demo\n", "init")
    git(clone, "remote", "add", "origin", str(origin))
    git(clone, "push", "-q", "origin", "main")
    return clone, origin


def make_config(clone: Path, **extra: Any) -> MagisterConfig:
    data: dict[str, Any] = {
        "project": {"clone": str(clone), "sandbox": "faber"},
        "chat": {"type": "mattermost"},
        "tracker": {"type": "vikunja"},
        "forge": {"type": "forgejo"},
        "approvers": [APPROVER],
        "review_authors": ["alice"],
    }
    data.update(extra)
    return MagisterConfig.model_validate(data)


@dataclass
class World:
    magister: Magister
    chat: FakeChat
    tracker: FakeTracker
    forge: FakeForge
    sandbox: FakeSandbox
    store: Store
    clone: Path
    origin: Path


@pytest.fixture
def world(repos: tuple[Path, Path]) -> World:
    clone, origin = repos
    workspace = Workspace(clone)
    store = Store(workspace.db_path)
    chat, tracker = FakeChat(), FakeTracker()
    forge = FakeForge(origin)
    sandbox = FakeSandbox(clone)
    services = Services(
        config=make_config(clone),
        workspace=workspace,
        store=store,
        sandbox=sandbox,  # type: ignore[arg-type]
        git=Git(clone),
        chat=chat,
        tracker=tracker,
        forge=forge,
    )
    return World(
        Magister(services), chat, tracker, forge, sandbox, store, clone, origin
    )


def event(
    text: str,
    sender: str = APPROVER,
    thread: str = "th-1",
    event_id: str = "e1",
) -> ChatEvent:
    return ChatEvent(
        event_id=event_id,
        channel_id="ch-1",
        thread_id=thread,
        sender_id=sender,
        sender_name="alice" if sender == APPROVER else "mallory",
        text=text,
    )
