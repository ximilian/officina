"""A stateful stand-in for Vikunja, built from recorded responses."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from magister.adapters.vikunja import Options, VikunjaAdapter

FIXTURES = Path(__file__).parent / "fixtures" / "vikunja"
URL = "http://board.lab.local/"
TOKEN = "s3cret-tracker-token"
STATES = {
    "in_progress": "In Progress",
    "in_review": "In Review",
    "blocked": "BLOCKED",
    "done": "Done",
}


def recorded(name: str) -> Any:
    document = json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))
    return copy.deepcopy(document["response"]["body"])


class Server:
    """Project 2 ("Hortinomicon") with tasks 1-4 and a Kanban view 12."""

    def __init__(self, page_size: int = 50) -> None:
        self.page_size = page_size
        self.requests: list[tuple[str, str, Any]] = []
        self.failures: dict[str, int] = {}
        self.buckets: list[dict[str, Any]] = recorded("buckets")
        self.tasks: dict[int, dict[str, Any]] = {
            t["id"]: t for t in recorded("tasks_list")
        }
        self.tasks[2] = recorded("task_get")
        self.bucket_of: dict[int, int] = {}
        self.comments: dict[int, list[str]] = {}

    def adapter(
        self, states: dict[str, str] | None = None, url: str = URL
    ) -> VikunjaAdapter:
        options = Options(
            url=url,
            project="Hortinomicon",
            key_prefix="HORT",
            states=STATES if states is None else states,
        )
        return VikunjaAdapter(
            options, SecretStr(TOKEN), httpx.MockTransport(self)
        )

    def bucket_title(self, task_id: int) -> str:
        wanted = self.bucket_of[task_id]
        return next(b["title"] for b in self.buckets if b["id"] == wanted)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        path = request.url.path.removeprefix("/api/v1")
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, path, body))
        if path in self.failures:
            status = self.failures[path]
            return httpx.Response(status, json=recorded("view_tasks_401"))
        project = recorded("projects")[0]
        if path == "/projects":
            return self._page(request, [project])
        if path == "/projects/2/views":
            return self._page(request, project["views"])
        if path == "/projects/2/views/12/buckets":
            return self._page(request, self.buckets)
        if found := re.fullmatch(
            r"/projects/2/views/12/buckets/(\d+)/tasks", path
        ):
            self.bucket_of[body["task_id"]] = int(found[1])
            if self.buckets_done(int(found[1])):
                self.tasks[body["task_id"]]["done"] = True
            return httpx.Response(200, json=recorded("bucket_move_task"))
        if path == "/tasks":
            assert request.url.params["filter"] == "project = 2"
            return self._page(request, list(self.tasks.values()))
        found = re.fullmatch(r"/tasks/(\d+)(/comments)?", path)
        assert found, path
        task_id = int(found[1])
        if task_id not in self.tasks:
            return httpx.Response(
                404, json={"message": "The task does not exist."}
            )
        if found[2]:
            self.comments.setdefault(task_id, []).append(body["comment"])
            return httpx.Response(201, json={"id": len(self.comments[task_id])})
        if request.method == "POST":
            self.tasks[task_id].update(body)
        return httpx.Response(200, json=self.tasks[task_id])

    def buckets_done(self, bucket_id: int) -> bool:
        return (
            self.buckets[[b["id"] for b in self.buckets].index(bucket_id)][
                "title"
            ]
            == "Done"
        )

    def _page(self, request: httpx.Request, items: list[Any]) -> httpx.Response:
        size = min(int(request.url.params.get("per_page", 50)), self.page_size)
        start = (int(request.url.params.get("page", 1)) - 1) * size
        return httpx.Response(200, json=items[start : start + size])
