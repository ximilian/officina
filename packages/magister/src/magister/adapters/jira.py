"""Jira Cloud issues as tickets, registered as tracker type `jira`."""

from __future__ import annotations

import base64
import re
from typing import Any

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
)

from magister.adapters import adf
from magister.adapters.base import (
    TICKET_STATES,
    AdapterError,
    Ticket,
)
from magister.adapters.http import JsonClient
from magister.adapters.text import acceptance_criteria

_KEY = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(pattern=r"^https?://[^/@\s]+(/[^?#@\s]*)?$")
    email: str = Field(pattern=r"^[^@\s:]+@[^@\s:]+$")
    project: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9_]+$")
    transitions: dict[str, str] = Field(default_factory=dict)
    """Jira transition name of each ticket state."""

    @field_validator("transitions")
    @classmethod
    def _known(cls, transitions: dict[str, str]) -> dict[str, str]:
        if unknown := [s for s in transitions if s not in TICKET_STATES]:
            raise ValueError(f"unknown states: {', '.join(unknown)}")
        return transitions


class JiraAdapter:
    def __init__(
        self,
        options: Options,
        token: SecretStr,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.options = options
        self._base = options.url.rstrip("/")
        secret = token.get_secret_value()
        pair = f"{options.email}:{secret}".encode()
        self._http = JsonClient(
            self._base,
            {
                "Authorization": f"Basic {base64.b64encode(pair).decode()}",
                "Accept": "application/json",
            },
            secrets=(secret,),
            transport=transport,
        )

    def get_ticket(self, ticket_id: str) -> Ticket:
        key = self._key(ticket_id)
        path = f"/rest/api/3/issue/{key}"
        issue = self._http.request(
            "GET", path, params={"fields": "summary,description,status"}
        )
        try:
            fields = issue["fields"]
            title = str(fields["summary"])
            status = (fields.get("status") or {}).get("name") or ""
            body = adf.to_markdown(fields.get("description"))
        except KeyError, TypeError, AttributeError:
            raise AdapterError(f"GET {path}: unexpected response") from None
        return Ticket(
            ticket_id=key,
            title=title,
            body=body,
            url=f"{self._base}/browse/{key}",
            status=str(status),
            acceptance_criteria=acceptance_criteria(body),
        )

    def comment(self, ticket_id: str, markdown: str) -> None:
        key = self._key(ticket_id)
        body = adf.from_markdown(markdown)
        self._http.request(
            "POST", f"/rest/api/3/issue/{key}/comment", json={"body": body}
        )

    def attach_link(self, ticket_id: str, url: str, title: str) -> None:
        key = self._key(ticket_id)
        link = {"object": {"url": url, "title": title or url}}
        self._http.request(
            "POST", f"/rest/api/3/issue/{key}/remotelink", json=link
        )

    def transition(self, ticket_id: str, state: str) -> None:
        key = self._key(ticket_id)
        if state not in TICKET_STATES:
            raise AdapterError(f"unknown ticket state: {state!r}")
        name = self.options.transitions.get(state)
        if name is None:
            raise AdapterError(
                f"no Jira transition configured for state {state!r}"
            )
        path = f"/rest/api/3/issue/{key}/transitions"
        payload = self._http.request("GET", path)
        available: list[Any] = []
        if isinstance(payload, dict) and isinstance(
            payload.get("transitions"), list
        ):
            available = payload["transitions"]
        for item in available:
            if (
                isinstance(item, dict)
                and str(item.get("name", "")).casefold() == name.casefold()
                and item.get("id") is not None
            ):
                self._http.request(
                    "POST", path, json={"transition": {"id": str(item["id"])}}
                )
                return
        raise AdapterError(f"{key} has no transition named {name!r}")

    def _key(self, ticket_id: str) -> str:
        project = self.options.project
        if not _KEY.fullmatch(ticket_id) or (
            project and not ticket_id.startswith(f"{project}-")
        ):
            raise AdapterError(f"invalid ticket id: {ticket_id!r}")
        return ticket_id
