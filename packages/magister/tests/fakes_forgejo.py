"""A stateful stand-in for Forgejo, built from recorded responses."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from magister.adapters.forgejo import ForgejoAdapter, Options

FIXTURES = Path(__file__).parent / "fixtures" / "forgejo"
REPO = "ximilian/hortinomicon"
URL = "http://git.lab.local/"
TOKEN = "s3cret-forge-token"


def recorded(name: str) -> Any:
    document = json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))
    return document["response"]["body"]


def review_comment(comment_id: int, **changes: Any) -> dict[str, Any]:
    """A `PullReviewComment` as the Gitea/Forgejo API returns it."""
    comment: dict[str, Any] = {
        "id": comment_id,
        "body": f"comment {comment_id}",
        "user": {"id": 3, "login": "alice", "username": "alice"},
        "path": "src/app.py",
        "diff_hunk": "@@ -1,2 +1,3 @@\n a\n+b",
        "position": 3,
        "original_position": 3,
        "commit_id": "c" * 40,
        "original_commit_id": "c" * 40,
        "resolver": None,
        "html_url": f"{URL}{REPO}/pulls/1#issuecomment-{comment_id}",
    }
    return comment | changes


class Server:
    def __init__(self, page_size: int = 50) -> None:
        self.prs: list[dict[str, Any]] = []
        self.labels: list[dict[str, Any]] = []
        self.reviews: dict[int, list[dict[str, Any]]] = {}
        self.review_comments: dict[int, list[dict[str, Any]]] = {}
        self.issue_comments: list[tuple[int, str]] = []
        self.requests: list[tuple[str, str, Any]] = []
        self.page_size = page_size
        self.failures: dict[str, int] = {}

    def adapter(self, url: str = URL) -> ForgejoAdapter:
        options = Options(url=url, repo=REPO)
        return ForgejoAdapter(
            options, SecretStr(TOKEN), httpx.MockTransport(self)
        )

    def add(
        self, fixture: str = "pr_create_wip", **changes: Any
    ) -> dict[str, Any]:
        body = recorded(fixture)
        item = copy.deepcopy(body[0] if isinstance(body, list) else body)
        item.update({"id": len(self.prs) + 1, "number": len(self.prs) + 1})
        item.update(changes)
        self.prs.append(item)
        return item

    def review(
        self, number: int, review_id: int, state: str, *comments: dict[str, Any]
    ) -> None:
        self.reviews.setdefault(number, []).append(
            {"id": review_id, "state": state, "comments_count": len(comments)}
        )
        self.review_comments[review_id] = list(comments)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"token {TOKEN}"
        path = request.url.path.removeprefix("/api/v1")
        body: dict[str, Any] = (
            json.loads(request.content) if request.content else {}
        )
        self.requests.append((request.method, path, body))
        if path in self.failures:
            return httpx.Response(self.failures[path], json={"message": "nope"})
        pulls = f"/repos/{REPO}/pulls"
        if path == f"/repos/{REPO}/labels":
            return self._page(request, self.labels)
        if path == pulls and request.method == "GET":
            state = request.url.params.get("state", "open")
            return self._page(
                request, [p for p in self.prs if p["state"] == state]
            )
        if path == pulls:
            number = len(self.prs) + 1
            item = self.add(
                number=number,
                title=body["title"],
                body=body["body"],
                html_url=f"{URL}{REPO}/pulls/{number}",
            )
            item["head"] |= {"ref": body["head"]}
            item["base"] |= {"ref": body["base"]}
            return httpx.Response(201, json=item)
        if path.endswith("/requested_reviewers"):
            return httpx.Response(201, json=[])
        if found := re.fullmatch(rf"{pulls}/(\d+)/reviews", path):
            return self._page(request, self.reviews.get(int(found[1]), []))
        if found := re.fullmatch(rf"{pulls}/\d+/reviews/(\d+)/comments", path):
            return self._page(request, self.review_comments[int(found[1])])
        if found := re.fullmatch(rf"/repos/{REPO}/issues/(\d+)/comments", path):
            self.issue_comments.append((int(found[1]), body["body"]))
            return httpx.Response(201, json={"id": 1})
        found = [p for p in self.prs if path == f"{pulls}/{p['number']}"]
        if not found:
            return httpx.Response(404, json=recorded("pr_find_missing"))
        if request.method == "PATCH":
            found[0].update(title=body["title"], body=body["body"])
            return httpx.Response(201, json=found[0])
        return httpx.Response(200, json=found[0])

    def _page(
        self, request: httpx.Request, items: list[dict[str, Any]]
    ) -> httpx.Response:
        size = min(
            int(request.url.params.get("limit", self.page_size)), self.page_size
        )
        start = (int(request.url.params.get("page", 1)) - 1) * size
        return httpx.Response(200, json=items[start : start + size])
