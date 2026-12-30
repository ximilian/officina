from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from magister.adapters.base import AdapterError
from magister.adapters.forgejo import ForgejoAdapter
from magister.adapters.github import GitHubAdapter
from magister.adapters.jira import JiraAdapter
from magister.adapters.mattermost import MattermostAdapter
from magister.adapters.registry import (
    build_chat,
    build_forge,
    build_tracker,
)
from magister.adapters.vikunja import VikunjaAdapter
from magister.config import load

SECRET = SecretStr("s3cret")
CHANNEL = "c" * 26


def test_build_chat() -> None:
    section = {
        "type": "mattermost",
        "url": "https://chat.example",
        "channel_ids": [CHANNEL],
    }
    assert isinstance(build_chat(section, SECRET), MattermostAdapter)


def test_build_chat_passes_the_cursor_and_transport() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/users/me"):
            return httpx.Response(200, json={"id": "b", "username": "bot"})
        return httpx.Response(200, json={"order": [], "posts": {}})

    section = {
        "type": "mattermost",
        "url": "https://chat.example",
        "channel_ids": [CHANNEL],
    }
    cursor = f'{{"{CHANNEL}":[5,[]]}}'
    chat = build_chat(section, SECRET, cursor, httpx.MockTransport(answer))
    assert chat.poll() == []
    assert chat.cursor == cursor
    assert seen[1].url.params["since"] == "5"


def test_build_tracker_dispatches() -> None:
    vikunja = {
        "type": "vikunja",
        "url": "https://board.example",
        "project": "P",
        "key_prefix": "P",
        "states": {"done": "Done"},
    }
    jira = {
        "type": "jira",
        "url": "https://a.atlassian.net",
        "email": "a@b.example",
    }
    assert isinstance(build_tracker(vikunja, SECRET), VikunjaAdapter)
    assert isinstance(build_tracker(jira, SECRET), JiraAdapter)


def test_build_forge_dispatches() -> None:
    forgejo = {"type": "forgejo", "url": "https://git.example", "repo": "a/b"}
    github = {"type": "github", "repo": "a/b"}
    assert isinstance(build_forge(forgejo, SECRET), ForgejoAdapter)
    assert isinstance(build_forge(github, SECRET), GitHubAdapter)


def test_the_example_config_builds_every_adapter() -> None:
    example = Path(__file__).parents[1] / "deploy" / "magister.example.yaml"
    config = load(example)
    chat = config.chat.model_dump() | {"channel_ids": [CHANNEL]}
    assert isinstance(build_chat(chat, SECRET), MattermostAdapter)
    tracker = config.tracker.model_dump()
    assert isinstance(build_tracker(tracker, SECRET), VikunjaAdapter)
    assert isinstance(
        build_forge(config.forge.model_dump(), SECRET), ForgejoAdapter
    )


def test_section_is_not_modified() -> None:
    section = {"type": "github", "repo": "a/b"}
    build_forge(section, SECRET)
    assert section == {"type": "github", "repo": "a/b"}


@pytest.mark.parametrize(
    ("build", "kind"),
    [(build_chat, "chat"), (build_tracker, "tracker"), (build_forge, "forge")],
)
@pytest.mark.parametrize(
    "section", [{"type": "carrier-pigeon"}, {}, {"type": 3}]
)
def test_unknown_type(build, kind: str, section: dict[str, object]) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(AdapterError, match=f"unknown {kind} type"):
        build(section, SECRET)


def test_unknown_type_lists_the_known_ones() -> None:
    with pytest.raises(AdapterError, match="one of: jira, vikunja"):
        build_tracker({"type": "trello"}, SECRET)


def test_invalid_options_name_fields_without_values() -> None:
    section = {
        "type": "github",
        "repo": "bad repo with s3cret-value",
        "extra": 1,
    }
    with pytest.raises(AdapterError) as failure:
        build_forge(section, SECRET)
    assert str(failure.value) == "invalid forge config for github: extra, repo"
    assert "s3cret-value" not in str(failure.value)
