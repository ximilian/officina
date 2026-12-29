"""A stateful stand-in for Jira Cloud REST v3, in the real response shapes."""

from __future__ import annotations

import base64
import json
import re
from typing import Any

import httpx
from pydantic import SecretStr

from magister.adapters.jira import JiraAdapter, Options

URL = "https://acme.atlassian.net"
EMAIL = "bot@acme.example"
TOKEN = "s3cret-jira-token"
TRANSITIONS = {
    "in_progress": "Start progress",
    "in_review": "Request review",
    "done": "Done",
}


def doc(*content: dict[str, Any]) -> dict[str, Any]:
    return {"version": 1, "type": "doc", "content": list(content)}


def para(text: str) -> dict[str, Any]:
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


DESCRIPTION = doc(
    para("Export the report as CSV."),
    {
        "type": "heading",
        "attrs": {"level": 2},
        "content": [{"type": "text", "text": "Acceptance criteria"}],
    },
    {
        "type": "bulletList",
        "content": [
            {
                "type": "listItem",
                "content": [para("The file has a header row")],
            },
            {"type": "listItem", "content": [para("Dates are ISO 8601")]},
        ],
    },
)


class Server:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, Any]] = []
        self.failures: dict[str, int] = {}
        self.issues: dict[str, dict[str, Any]] = {
            "ENG-7": {
                "key": "ENG-7",
                "fields": {
                    "summary": "CSV export",
                    "description": DESCRIPTION,
                    "status": {"name": "To Do"},
                },
            },
            "ENG-8": {
                "key": "ENG-8",
                "fields": {
                    "summary": "No description",
                    "description": None,
                    "status": {"name": "To Do"},
                },
            },
        }
        self.available = [
            {
                "id": "11",
                "name": "Start progress",
                "to": {"name": "In Progress"},
            },
            {"id": "21", "name": "Done", "to": {"name": "Done"}},
        ]
        self.comments: list[tuple[str, dict[str, Any]]] = []
        self.links: list[tuple[str, dict[str, Any]]] = []
        self.transitioned: list[tuple[str, str]] = []

    def adapter(
        self,
        transitions: dict[str, str] | None = None,
        project: str | None = None,
    ) -> JiraAdapter:
        options = Options(
            url=URL,
            email=EMAIL,
            project=project,
            transitions=TRANSITIONS if transitions is None else transitions,
        )
        return JiraAdapter(options, SecretStr(TOKEN), httpx.MockTransport(self))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        pair = base64.b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()
        assert request.headers["Authorization"] == f"Basic {pair}"
        path = request.url.path
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, path, body))
        if path in self.failures:
            return httpx.Response(
                self.failures[path],
                json={"errorMessages": [f"failed with {TOKEN}"], "errors": {}},
            )
        found = re.fullmatch(r"/rest/api/3/issue/([A-Z]+-\d+)(?:/(\w+))?", path)
        assert found, path
        key, sub = found[1], found[2]
        issue = self.issues.get(key)
        if issue is None:
            return httpx.Response(
                404,
                json={"errorMessages": ["Issue does not exist"], "errors": {}},
            )
        if sub is None:
            assert request.url.params["fields"] == "summary,description,status"
            return httpx.Response(200, json=issue)
        if sub == "comment":
            self.comments.append((key, body["body"]))
            return httpx.Response(201, json={"id": "1"})
        if sub == "remotelink":
            self.links.append((key, body["object"]))
            return httpx.Response(201, json={"id": 1})
        assert sub == "transitions"
        if request.method == "GET":
            return httpx.Response(200, json={"transitions": self.available})
        self.transitioned.append((key, body["transition"]["id"]))
        return httpx.Response(204)
