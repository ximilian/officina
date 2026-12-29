"""Build adapters from their config sections, dispatching on `type`."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from magister.adapters import (
    forgejo,
    github,
    jira,
    mattermost,
    vikunja,
)
from magister.adapters.base import (
    AdapterError,
    ChatAdapter,
    ForgeAdapter,
    TrackerAdapter,
)

type Section = Mapping[str, Any]


def build_chat(
    section: Section,
    secret: SecretStr,
    cursor: str = "",
    transport: httpx.BaseTransport | None = None,
) -> ChatAdapter:
    options = _options("chat", section, {"mattermost": mattermost.Options})
    assert isinstance(options, mattermost.Options)
    return mattermost.MattermostAdapter(options, secret, cursor, transport)


def build_tracker(
    section: Section,
    secret: SecretStr,
    transport: httpx.BaseTransport | None = None,
) -> TrackerAdapter:
    options = _options(
        "tracker",
        section,
        {"vikunja": vikunja.Options, "jira": jira.Options},
    )
    if isinstance(options, jira.Options):
        return jira.JiraAdapter(options, secret, transport)
    assert isinstance(options, vikunja.Options)
    return vikunja.VikunjaAdapter(options, secret, transport)


def build_forge(
    section: Section,
    secret: SecretStr,
    transport: httpx.BaseTransport | None = None,
) -> ForgeAdapter:
    options = _options(
        "forge",
        section,
        {"forgejo": forgejo.Options, "github": github.Options},
    )
    if isinstance(options, github.Options):
        return github.GitHubAdapter(options, secret, transport)
    assert isinstance(options, forgejo.Options)
    return forgejo.ForgejoAdapter(options, secret, transport)


def _options(
    kind: str,
    section: Section,
    models: Mapping[str, type[BaseModel]],
) -> BaseModel:
    name = section.get("type")
    model = models.get(name) if isinstance(name, str) else None
    if model is None:
        known = ", ".join(sorted(models))
        raise AdapterError(
            f"unknown {kind} type {name!r}; expected one of: {known}"
        )
    values = {key: value for key, value in section.items() if key != "type"}
    try:
        return model.model_validate(values)
    except ValidationError as error:
        # Pydantic's text echoes the input, which may hold secrets.
        where = ""
        if isinstance(error, ValidationError):
            fields = sorted(
                {".".join(str(p) for p in e["loc"]) for e in error.errors()}
            )
            where = f": {', '.join(fields)}"
        raise AdapterError(f"invalid {kind} config for {name}{where}") from None
