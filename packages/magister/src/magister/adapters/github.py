"""GitHub pull requests, registered as forge type `github`."""

from __future__ import annotations

from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from magister.adapters.base import (
    AdapterError,
    ForgeComment,
    PullRequest,
    PullRequestDraft,
)
from magister.adapters.http import JsonClient

PAGE_SIZE = 50
MAX_PAGES = 100
MAX_THREAD_PAGES = 20

_THREADS = """
query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          isResolved
          isOutdated
          comments(first: 50) {
            nodes {
              databaseId
              author { login }
              path
              line
              originalLine
              diffHunk
              body
              commit { oid }
            }
          }
        }
      }
    }
  }
}
"""


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(
        default="https://api.github.com",
        pattern=r"^https?://[^/@\s]+(/[^?#@\s]*)?$",
    )
    """REST base; for Enterprise Server `https://<host>/api/v3`."""
    repo: str = Field(
        pattern=r"^[A-Za-z0-9_-][A-Za-z0-9._-]*/[A-Za-z0-9_-][A-Za-z0-9._-]*$"
    )


class GitHubAdapter:
    def __init__(
        self,
        options: Options,
        token: SecretStr,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.options = options
        self._owner, self._name = options.repo.split("/", 1)
        self._repo = f"/repos/{options.repo}"
        base = options.url.rstrip("/")
        self._graphql = (
            base.removesuffix("/v3") + "/graphql"
            if base.endswith("/api/v3")
            else f"{base}/graphql"
        )
        secret = token.get_secret_value()
        self._http = JsonClient(
            base,
            {
                "Authorization": f"Bearer {secret}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            secrets=(secret,),
            transport=transport,
        )

    def find_pr(self, branch: str) -> PullRequest | None:
        head = f"{self._owner}:{branch}"
        for item in self._pages(f"{self._repo}/pulls", state="open", head=head):
            ref = item.get("head") or {}
            if ref.get("ref") == branch and self._own(ref):
                return _pull_request(item)
        return None

    def get_pr(self, number: int) -> PullRequest:
        return _pull_request(
            self._http.request("GET", f"{self._repo}/pulls/{number}")
        )

    def create_pr(self, draft: PullRequestDraft) -> PullRequest:
        body = {
            "title": draft.title,
            "head": draft.branch,
            "base": draft.base,
            "body": draft.body,
        }
        pr = _pull_request(
            self._http.request("POST", f"{self._repo}/pulls", json=body)
        )
        self._decorate(pr.number, draft)
        return pr

    def update_pr(self, number: int, draft: PullRequestDraft) -> PullRequest:
        body = {"title": draft.title, "body": draft.body}
        path = f"{self._repo}/pulls/{number}"
        pr = _pull_request(self._http.request("PATCH", path, json=body))
        self._decorate(number, draft)
        return pr

    def comment_pr(self, number: int, markdown: str) -> None:
        path = f"{self._repo}/issues/{number}/comments"
        self._http.request("POST", path, json={"body": markdown})

    def review_comments(self, number: int) -> list[ForgeComment]:
        found: dict[int, ForgeComment] = {}
        cursor: str | None = None
        for _ in range(MAX_THREAD_PAGES):
            threads = self._threads(number, cursor)
            for thread in threads["nodes"] or []:
                if thread.get("isResolved") or thread.get("isOutdated"):
                    continue
                for item in (thread.get("comments") or {}).get("nodes") or []:
                    if item and item.get("databaseId") is not None:
                        found[int(item["databaseId"])] = _review_comment(item)
            info = threads.get("pageInfo") or {}
            if not info.get("hasNextPage"):
                return [found[key] for key in sorted(found)]
            cursor = info.get("endCursor")
        raise AdapterError(
            f"{self._graphql}: more than {MAX_THREAD_PAGES} pages"
        )

    def _threads(self, number: int, cursor: str | None) -> dict[str, Any]:
        variables = {
            "owner": self._owner,
            "name": self._name,
            "number": number,
            "cursor": cursor,
        }
        payload = self._http.request(
            "POST",
            self._graphql,
            json={"query": _THREADS, "variables": variables},
        )
        try:
            if payload.get("errors"):
                message = str(payload["errors"][0].get("message", ""))[:300]
                raise AdapterError(
                    f"POST {self._graphql}: query failed: {message}"
                )
            pull = payload["data"]["repository"]["pullRequest"]
            if pull is None:
                raise AdapterError(f"pull request {number} not found")
            threads = pull["reviewThreads"]
            if not isinstance(threads, dict):
                raise TypeError
            return threads
        except KeyError, TypeError, AttributeError, IndexError:
            raise AdapterError(
                f"POST {self._graphql}: unexpected response"
            ) from None

    def _decorate(self, number: int, draft: PullRequestDraft) -> None:
        if draft.labels:
            path = f"{self._repo}/issues/{number}/labels"
            self._http.request(
                "POST", path, json={"labels": list(draft.labels)}
            )
        if draft.reviewers:
            path = f"{self._repo}/pulls/{number}/requested_reviewers"
            self._http.request(
                "POST", path, json={"reviewers": list(draft.reviewers)}
            )

    def _own(self, head: dict[str, Any]) -> bool:
        repo = (head.get("repo") or {}).get("full_name", "")
        return bool(repo.lower() == self.options.repo.lower())

    def _pages(self, path: str, **params: str) -> list[dict[str, Any]]:
        return [
            item
            for item in self._http.pages(
                path,
                params=params,
                size_param="per_page",
                page_size=PAGE_SIZE,
                max_pages=MAX_PAGES,
                ident=lambda item: (
                    item.get("id") if isinstance(item, dict) else None
                ),
            )
            if isinstance(item, dict)
        ]


def _pull_request(item: Any) -> PullRequest:
    try:
        head = item["head"]
        merged = bool(item.get("merged") or item.get("merged_at"))
        state = "merged" if merged else str(item["state"])
        if state not in ("open", "closed", "merged"):
            raise ValueError(state)
        return PullRequest(
            number=int(item["number"]),
            url=str(item["html_url"]),
            head_branch=str(head["ref"]),
            head_sha=str(head["sha"]),
            state=state,
        )
    except KeyError, TypeError, ValueError:
        raise AdapterError("unexpected pull request in the response") from None


def _review_comment(item: dict[str, Any]) -> ForgeComment:
    line = item.get("line")
    if line is None:
        line = item.get("originalLine")
    return ForgeComment(
        comment_id=str(item["databaseId"]),
        author=str((item.get("author") or {}).get("login") or "ghost"),
        path=str(item.get("path") or ""),
        line=int(line) if line is not None else None,
        diff_hunk=str(item.get("diffHunk") or ""),
        body=str(item.get("body") or ""),
        commit_sha=str((item.get("commit") or {}).get("oid") or ""),
    )
