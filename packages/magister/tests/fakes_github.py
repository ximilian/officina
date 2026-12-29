"""A stateful stand-in for the GitHub REST and GraphQL APIs."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx
from pydantic import SecretStr

from magister.adapters.github import GitHubAdapter, Options

REPO = "acme/widgets"
TOKEN = "ghp_s3cret"
URL = "https://api.github.com"


def pull(
    number: int, branch: str, repo: str = REPO, **changes: Any
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": 1000 + number,
        "number": number,
        "state": "open",
        "title": f"PR {number}",
        "body": "",
        "html_url": f"https://github.com/{REPO}/pull/{number}",
        "merged_at": None,
        "head": {
            "ref": branch,
            "sha": f"{number:040x}",
            "repo": {"full_name": repo},
        },
        "base": {"ref": "main", "repo": {"full_name": REPO}},
    }
    return item | changes


def thread(
    *comments: dict[str, Any], resolved: bool = False, outdated: bool = False
) -> dict[str, Any]:
    return {
        "isResolved": resolved,
        "isOutdated": outdated,
        "comments": {"nodes": list(comments)},
    }


def thread_comment(database_id: int, **changes: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "databaseId": database_id,
        "author": {"login": "alice"},
        "path": "src/app.py",
        "line": 12,
        "originalLine": 10,
        "diffHunk": "@@ -1 +1 @@\n-a\n+b",
        "body": f"comment {database_id}",
        "commit": {"oid": "c" * 40},
    }
    return node | changes


class Server:
    def __init__(self, page_size: int = 30, thread_page: int = 100) -> None:
        self.prs: list[dict[str, Any]] = []
        self.threads: list[dict[str, Any]] = []
        self.requests: list[tuple[str, str, Any]] = []
        self.headers: list[httpx.Headers] = []
        self.issue_comments: list[tuple[int, str]] = []
        self.failures: dict[str, int] = {}
        self.graphql_errors: list[dict[str, Any]] | None = None
        self.page_size = page_size
        self.thread_page = thread_page

    def adapter(self, url: str = URL) -> GitHubAdapter:
        return GitHubAdapter(
            Options(url=url, repo=REPO),
            SecretStr(TOKEN),
            httpx.MockTransport(self),
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.headers.append(request.headers)
        path = request.url.path.removeprefix("/api/v3")
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, str(request.url), body))
        if path in self.failures:
            return httpx.Response(
                self.failures[path],
                json={"message": f"Bad credentials {TOKEN}"},
            )
        if path in ("/graphql", "/api/graphql"):
            return self._graphql(body)
        pulls = f"/repos/{REPO}/pulls"
        if path == pulls and request.method == "GET":
            return self._page(request, self.prs)
        if path == pulls:
            item = pull(len(self.prs) + 1, body["head"])
            item.update(title=body["title"], body=body["body"])
            item["base"]["ref"] = body["base"]
            self.prs.append(item)
            return httpx.Response(201, json=item)
        if found := re.fullmatch(rf"/repos/{REPO}/issues/(\d+)/comments", path):
            self.issue_comments.append((int(found[1]), body["body"]))
            return httpx.Response(201, json={"id": 1})
        if re.fullmatch(
            rf"{pulls}/\d+/requested_reviewers", path
        ) or re.fullmatch(rf"/repos/{REPO}/issues/\d+/labels", path):
            return httpx.Response(201, json={})
        found = [p for p in self.prs if path == f"{pulls}/{p['number']}"]
        if not found:
            return httpx.Response(404, json={"message": "Not Found"})
        if request.method == "PATCH":
            found[0].update(title=body["title"], body=body["body"])
        return httpx.Response(200, json=found[0])

    def _graphql(self, body: dict[str, Any]) -> httpx.Response:
        if self.graphql_errors is not None:
            return httpx.Response(200, json={"errors": self.graphql_errors})
        variables = body["variables"]
        assert (variables["owner"], variables["name"]) == ("acme", "widgets")
        if variables["number"] not in [p["number"] for p in self.prs]:
            return httpx.Response(
                200, json={"data": {"repository": {"pullRequest": None}}}
            )
        start = int(variables["cursor"] or 0)
        nodes = self.threads[start : start + self.thread_page]
        end = start + len(nodes)
        threads = {
            "pageInfo": {
                "hasNextPage": end < len(self.threads),
                "endCursor": str(end),
            },
            "nodes": nodes,
        }
        pull_request = {"reviewThreads": threads}
        data = {"repository": {"pullRequest": pull_request}}
        return httpx.Response(200, json={"data": data})

    def _page(
        self, request: httpx.Request, items: list[dict[str, Any]]
    ) -> httpx.Response:
        params = request.url.params
        assert params["state"] == "open"
        head = params.get("head")
        if head:
            items = [
                p for p in items if p["head"]["ref"] == head.split(":", 1)[1]
            ]
        size = min(int(params.get("per_page", self.page_size)), self.page_size)
        start = (int(params.get("page", 1)) - 1) * size
        return httpx.Response(200, json=items[start : start + size])
