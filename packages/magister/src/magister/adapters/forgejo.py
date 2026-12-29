"""Forgejo pull requests, registered as forge type `forgejo`."""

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


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(pattern=r"^https?://[^/@\s]+(/[^?#@\s]*)?$")
    repo: str = Field(
        pattern=r"^[A-Za-z0-9_-][A-Za-z0-9._-]*/[A-Za-z0-9_-][A-Za-z0-9._-]*$"
    )


class ForgejoAdapter:
    def __init__(
        self,
        options: Options,
        token: SecretStr,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.options = options
        self._repo = f"/repos/{options.repo}"
        secret = token.get_secret_value()
        self._http = JsonClient(
            f"{options.url.rstrip('/')}/api/v1",
            {"Authorization": f"token {secret}"},
            secrets=(secret,),
            transport=transport,
        )

    def find_pr(self, branch: str) -> PullRequest | None:
        # The `head` filter is ignored, and a fork may use the same branch.
        for item in self._pages(f"{self._repo}/pulls", state="open"):
            head = item.get("head") or {}
            if head.get("ref") == branch and self._own(head):
                return _pull_request(item)
        return None

    def get_pr(self, number: int) -> PullRequest:
        return _pull_request(
            self._http.request("GET", f"{self._repo}/pulls/{number}")
        )

    def create_pr(self, draft: PullRequestDraft) -> PullRequest:
        body: dict[str, Any] = {
            "base": draft.base,
            "head": draft.branch,
            "title": draft.title,
            "body": draft.body,
        }
        if draft.labels:
            body["labels"] = self._label_ids(draft.labels)
        created = self._http.request("POST", f"{self._repo}/pulls", json=body)
        pr = _pull_request(created)
        self._request_reviews(pr.number, draft.reviewers)
        return pr

    def update_pr(self, number: int, draft: PullRequestDraft) -> PullRequest:
        body: dict[str, Any] = {"title": draft.title, "body": draft.body}
        if draft.labels:
            body["labels"] = self._label_ids(draft.labels)
        updated = self._http.request(
            "PATCH", f"{self._repo}/pulls/{number}", json=body
        )
        pr = _pull_request(updated)
        self._request_reviews(number, draft.reviewers)
        return pr

    def comment_pr(self, number: int, markdown: str) -> None:
        path = f"{self._repo}/issues/{number}/comments"
        self._http.request("POST", path, json={"body": markdown})

    def review_comments(self, number: int) -> list[ForgeComment]:
        base = f"{self._repo}/pulls/{number}/reviews"
        found: dict[int, ForgeComment] = {}
        for review in self._pages(base):
            if (
                review.get("state") == "PENDING"
                or review.get("comments_count") == 0
            ):
                continue
            for item in self._pages(f"{base}/{review.get('id')}/comments"):
                comment = _review_comment(item)
                if comment is not None:
                    found[int(item["id"])] = comment
        return [found[key] for key in sorted(found)]

    def _own(self, head: dict[str, Any]) -> bool:
        repo = (head.get("repo") or {}).get("full_name", "")
        return bool(repo.lower() == self.options.repo.lower())

    def _request_reviews(self, number: int, reviewers: tuple[str, ...]) -> None:
        if reviewers:
            path = f"{self._repo}/pulls/{number}/requested_reviewers"
            self._http.request(
                "POST", path, json={"reviewers": list(reviewers)}
            )

    def _label_ids(self, names: tuple[str, ...]) -> list[int]:
        ids = {i["name"]: i["id"] for i in self._pages(f"{self._repo}/labels")}
        if missing := [name for name in names if name not in ids]:
            raise AdapterError(
                f"no such label in {self.options.repo}: {', '.join(missing)}"
            )
        return [ids[name] for name in names]

    def _pages(self, path: str, **params: str) -> list[dict[str, Any]]:
        return [
            item
            for item in self._http.pages(
                path,
                params=params,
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
        state = "merged" if item.get("merged") else str(item["state"])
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


def _review_comment(item: dict[str, Any]) -> ForgeComment | None:
    # Forgejo reports a comment on code that has since changed as position 0.
    position = item.get("position")
    if item.get("resolver") or not position:
        return None
    user = item.get("user") or {}
    return ForgeComment(
        comment_id=str(item["id"]),
        author=str(user.get("login") or user.get("username") or ""),
        path=str(item.get("path") or ""),
        line=int(position),
        diff_hunk=str(item.get("diff_hunk") or ""),
        body=str(item.get("body") or ""),
        commit_sha=str(item.get("commit_id") or ""),
    )
