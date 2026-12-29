"""Vikunja tasks as tickets, registered as tracker type `vikunja`.

A ticket id is `<key_prefix>-<task index>` or a plain numeric task id. A
state maps to a bucket of the project's kanban view; `done` also sets the
task's done flag.
"""

from __future__ import annotations

import re
from html import escape
from typing import Any

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
)

from magister.adapters import html
from magister.adapters.base import (
    TICKET_STATES,
    AdapterError,
    Ticket,
)
from magister.adapters.http import JsonClient
from magister.adapters.text import acceptance_criteria

PAGE_SIZE = 50
MAX_PAGES = 100

_KEY = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)-(\d+)$")


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(pattern=r"^https?://[^/@\s]+(/[^?#@\s]*)?$")
    project: str = Field(min_length=1)
    key_prefix: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    view: str = "Kanban"
    states: dict[str, str] = Field(default_factory=dict)
    """Bucket title of each ticket state; `done` may be left out."""

    @field_validator("states")
    @classmethod
    def _known(cls, states: dict[str, str]) -> dict[str, str]:
        if unknown := [s for s in states if s not in TICKET_STATES]:
            raise ValueError(f"unknown states: {', '.join(unknown)}")
        return states


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Item(_Payload):
    id: int


class _Named(_Item):
    title: str


class _View(_Named):
    view_kind: str


class _Task(_Named):
    index: int
    project_id: int
    description: str = ""
    done: bool = False


class VikunjaAdapter:
    def __init__(
        self,
        options: Options,
        token: SecretStr,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.options = options
        self._base = options.url.rstrip("/")
        secret = token.get_secret_value()
        self._http = JsonClient(
            f"{self._base}/api/v1",
            {"Authorization": f"Bearer {secret}"},
            secrets=(secret,),
            transport=transport,
        )
        self._project_id: int | None = None
        self._view_id: int | None = None
        self._ids: dict[int, int] = {}

    def get_ticket(self, ticket_id: str) -> Ticket:
        task = self._task(self._task_id(ticket_id, check=False))
        body = html.to_markdown(task.description)
        return Ticket(
            ticket_id=f"{self.options.key_prefix}-{task.index}",
            title=task.title,
            body=body,
            url=f"{self._base}/tasks/{task.id}",
            status="done" if task.done else "open",
            acceptance_criteria=acceptance_criteria(body),
        )

    def comment(self, ticket_id: str, markdown: str) -> None:
        path = f"/tasks/{self._task_id(ticket_id)}/comments"
        self._http.request(
            "PUT", path, json={"comment": html.from_markdown(markdown)}
        )

    def attach_link(self, ticket_id: str, url: str, title: str) -> None:
        if not re.fullmatch(r"https?://\S+", url):
            raise AdapterError("a link must be an http(s) URL")
        link = (
            f'<p><a href="{escape(url)}">{escape(title.strip() or url)}</a></p>'
        )
        path = f"/tasks/{self._task_id(ticket_id)}/comments"
        self._http.request("PUT", path, json={"comment": link})

    def transition(self, ticket_id: str, state: str) -> None:
        if state not in TICKET_STATES:
            raise AdapterError(f"unknown ticket state: {state!r}")
        bucket = self.options.states.get(state)
        if bucket is None and state != "done":
            raise AdapterError(
                f"no Vikunja bucket configured for state {state!r}"
            )
        task_id = self._task_id(ticket_id)
        if bucket is not None:
            self._move(task_id, bucket)
        # Moving a task out of the done bucket already clears the flag, but
        # without a bucket mapping only the flag expresses `done`.
        task = self._raw_task(task_id)
        if bool(task.get("done")) != (state == "done"):
            task["done"] = state == "done"
            self._http.request("POST", f"/tasks/{task_id}", json=task)

    def _move(self, task_id: int, bucket: str) -> None:
        project, view = self._project(), self._view()
        path = f"/projects/{project}/views/{view}/buckets"
        found = [
            item for item in self._list(path, _Named) if item.title == bucket
        ]
        if len(found) != 1:
            raise AdapterError(
                f"no bucket called {bucket!r} in {self.options.view}"
            )
        move = f"{path}/{found[0].id}/tasks"
        self._http.request("POST", move, json={"task_id": task_id})

    def _task_id(self, ticket_id: str, *, check: bool = True) -> int:
        if ticket_id.isascii() and ticket_id.isdigit():
            number = int(ticket_id)
            return self._task(number).id if check else number
        match = _KEY.match(ticket_id)
        if not match or match[1].lower() != self.options.key_prefix.lower():
            raise AdapterError(f"invalid ticket id: {ticket_id!r}")
        index = int(match[2])
        if index not in self._ids:
            self._index_tasks()
        if index not in self._ids:
            raise AdapterError(f"no such task: {ticket_id}")
        return self._ids[index]

    def _index_tasks(self) -> None:
        # The `project_id` parameter is ignored; only the filter works.
        found = self._list(
            "/tasks", _Task, filter=f"project = {self._project()}"
        )
        self._ids = {task.index: task.id for task in found}

    def _task(self, task_id: int) -> _Task:
        task = self._parse(_Task, self._raw_task(task_id), f"/tasks/{task_id}")
        if task.project_id != self._project():
            raise AdapterError(
                f"task {task_id} is not in {self.options.project}"
            )
        return task

    def _raw_task(self, task_id: int) -> dict[str, Any]:
        payload = self._http.request("GET", f"/tasks/{task_id}")
        if not isinstance(payload, dict):
            raise AdapterError(f"GET /tasks/{task_id}: unexpected response")
        return payload

    def _project(self) -> int:
        if self._project_id is None:
            title = self.options.project
            found = [
                p for p in self._list("/projects", _Named) if p.title == title
            ]
            if len(found) != 1:
                raise AdapterError(
                    f"{len(found)} projects are called {title!r}"
                )
            self._project_id = found[0].id
        return self._project_id

    def _view(self) -> int:
        if self._view_id is None:
            path = f"/projects/{self._project()}/views"
            for view in self._list(path, _View):
                if (
                    view.title == self.options.view
                    and view.view_kind == "kanban"
                ):
                    self._view_id = view.id
                    break
            else:
                raise AdapterError(f"no kanban view {self.options.view!r}")
        return self._view_id

    def _list[ItemT: _Item](
        self, path: str, model: type[ItemT], **params: str
    ) -> list[ItemT]:
        pages = self._http.pages(
            path,
            params=params,
            page_param="page",
            size_param="per_page",
            page_size=PAGE_SIZE,
            max_pages=MAX_PAGES,
            ident=lambda item: (
                item.get("id") if isinstance(item, dict) else None
            ),
        )
        return [self._parse(model, item, path) for item in pages]

    def _parse[M: BaseModel](
        self, model: type[M], payload: Any, path: str
    ) -> M:
        try:
            return model.model_validate(payload)
        except ValidationError:
            raise AdapterError(f"{path}: unexpected response") from None
