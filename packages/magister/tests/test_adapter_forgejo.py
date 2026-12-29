from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from magister.adapters.base import AdapterError, PullRequestDraft
from magister.adapters.forgejo import ForgejoAdapter, Options
from tests.fakes_forgejo import (
    REPO,
    TOKEN,
    URL,
    Server,
    recorded,
    review_comment,
)

PULLS = f"/repos/{REPO}/pulls"
DRAFT = PullRequestDraft(
    branch="feat/x", base="main", title="PROJ-1: x", body="Body"
)


def test_get_pr_states() -> None:
    server = Server()
    merged = server.add("pr_get_merged")
    closed = server.add("pr_close_unmerged")
    opened = server.add("pr_create_wip")
    adapter = server.adapter()
    found = adapter.get_pr(merged["number"])
    assert found.state == "merged"
    assert found.head_branch == "magister-test-pr"
    assert found.head_sha == merged["head"]["sha"]
    assert found.url == merged["html_url"]
    assert adapter.get_pr(closed["number"]).state == "closed"
    assert adapter.get_pr(opened["number"]).state == "open"


def test_get_pr_missing() -> None:
    with pytest.raises(AdapterError, match="returned 404: The target couldn't"):
        Server().adapter().get_pr(7)


def test_recorded_open_list() -> None:
    body = recorded("pr_list_open")

    def answer(request: httpx.Request) -> httpx.Response:
        page = request.url.params["page"]
        return httpx.Response(200, json=body if page == "1" else [])

    adapter = ForgejoAdapter(
        Options(url=URL, repo=REPO),
        SecretStr(TOKEN),
        httpx.MockTransport(answer),
    )
    found = adapter.find_pr("magister-test-pr2")
    assert found is not None and found.number == 3


def test_find_pr_reads_every_page_and_ignores_forks() -> None:
    server = Server(page_size=1)
    fork = server.add(number=1)
    fork["head"] |= {"ref": "feat/x", "repo": {"full_name": "eve/hortinomicon"}}
    server.add(number=2)
    server.add(number=3)["head"]["ref"] = "feat/x"
    found = server.adapter().find_pr("feat/x")
    assert found is not None and found.number == 3
    assert server.adapter().find_pr("other") is None


def test_find_pr_only_sees_open_prs() -> None:
    server = Server()
    server.add("pr_close_unmerged")
    assert server.adapter().find_pr("magister-test-pr") is None


def test_find_pr_with_a_deleted_fork() -> None:
    server = Server()
    server.add()["head"] |= {"ref": "feat/x", "repo": None}
    assert server.adapter().find_pr("feat/x") is None


def test_create_pr_with_labels_and_reviewers() -> None:
    server = Server()
    server.labels = [{"id": 4, "name": "bot"}, {"id": 5, "name": "other"}]
    draft = PullRequestDraft(
        **{**DRAFT.__dict__, "labels": ("bot",), "reviewers": ("alice",)}
    )
    created = server.adapter().create_pr(draft)
    assert created.head_branch == "feat/x"
    assert created.state == "open"
    posts = {p: b for m, p, b in server.requests if m == "POST"}
    assert posts[PULLS] == {
        "base": "main",
        "head": "feat/x",
        "title": "PROJ-1: x",
        "body": "Body",
        "labels": [4],
    }
    assert posts[f"{PULLS}/{created.number}/requested_reviewers"] == {
        "reviewers": ["alice"]
    }


def test_unknown_label_is_an_error_before_creating() -> None:
    server = Server()
    draft = PullRequestDraft(**{**DRAFT.__dict__, "labels": ("bot",)})
    with pytest.raises(AdapterError, match="no such label"):
        server.adapter().create_pr(draft)
    assert not [r for r in server.requests if r[0] == "POST"]


def test_update_pr() -> None:
    server = Server()
    adapter = server.adapter()
    created = adapter.create_pr(DRAFT)
    updated = adapter.update_pr(
        created.number,
        PullRequestDraft(**{**DRAFT.__dict__, "title": "new", "body": "b2"}),
    )
    assert updated.number == created.number
    assert server.prs[0]["title"] == "new"
    assert server.prs[0]["body"] == "b2"
    patch = [r for r in server.requests if r[0] == "PATCH"]
    assert patch == [("PATCH", f"{PULLS}/1", {"title": "new", "body": "b2"})]


def test_comment_pr() -> None:
    server = Server()
    server.adapter().comment_pr(4, "hello")
    assert server.issue_comments == [(4, "hello")]


def test_review_comments_skip_resolved_outdated_and_pending() -> None:
    server = Server(page_size=1)
    server.add()
    server.review(
        1,
        10,
        "REQUEST_CHANGES",
        review_comment(103),
        review_comment(101, resolver={"login": "bob"}),
        review_comment(102, position=0),
    )
    server.review(1, 11, "PENDING", review_comment(104))
    server.review(1, 12, "COMMENT", review_comment(100, position=7))
    server.review(1, 13, "APPROVED")
    comments = server.adapter().review_comments(1)
    assert [c.comment_id for c in comments] == ["100", "103"]
    first = comments[1]
    assert first.author == "alice"
    assert first.path == "src/app.py"
    assert first.line == 3
    assert first.body == "comment 103"
    assert first.commit_sha == "c" * 40
    assert first.diff_hunk.startswith("@@")
    assert not first.outdated
    assert comments[0].line == 7
    assert not any(
        f"/reviews/{r}/comments" in p
        for _, p, _ in server.requests
        for r in (11, 13)
    )


def test_review_comments_when_the_server_ignores_paging() -> None:
    body = [{"id": 10, "state": "COMMENT", "comments_count": 1}]
    items = [review_comment(1), review_comment(2)]

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=items if "comments" in request.url.path else body
        )

    adapter = ForgejoAdapter(
        Options(url=URL, repo=REPO),
        SecretStr(TOKEN),
        httpx.MockTransport(answer),
    )
    assert [c.comment_id for c in adapter.review_comments(1)] == ["1", "2"]


def test_too_many_pages_is_an_error() -> None:
    def endless(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        return httpx.Response(200, json=[{"id": page}])

    adapter = ForgejoAdapter(
        Options(url=URL, repo=REPO),
        SecretStr(TOKEN),
        httpx.MockTransport(endless),
    )
    with pytest.raises(AdapterError, match="more than 100 pages"):
        adapter.find_pr("x")


def test_errors_never_contain_the_token() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"refused {request.headers['Authorization']}")

    adapter = ForgejoAdapter(
        Options(url=URL, repo=REPO), SecretStr(TOKEN), httpx.MockTransport(down)
    )
    with pytest.raises(AdapterError) as failure:
        adapter.create_pr(DRAFT)
    assert TOKEN not in str(failure.value)
    assert failure.value.__suppress_context__
    assert str(failure.value) == f"POST {PULLS} failed: ConnectError"


@pytest.mark.parametrize("status", [401, 403])
def test_auth_errors_are_short(status: int) -> None:
    server = Server()
    server.failures[PULLS] = status
    with pytest.raises(AdapterError) as failure:
        server.adapter().find_pr("x")
    assert (
        str(failure.value)
        == f"GET {PULLS}: invalid token or missing permission"
    )


def test_server_error_and_non_json() -> None:
    server = Server()
    server.failures[PULLS] = 500
    with pytest.raises(AdapterError, match="returned 500: nope"):
        server.adapter().find_pr("x")

    adapter = ForgejoAdapter(
        Options(url=URL, repo=REPO),
        SecretStr(TOKEN),
        httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")),
    )
    with pytest.raises(AdapterError, match="not JSON"):
        adapter.get_pr(1)


def test_malformed_pull_request() -> None:
    adapter = ForgejoAdapter(
        Options(url=URL, repo=REPO),
        SecretStr(TOKEN),
        httpx.MockTransport(lambda r: httpx.Response(200, json={"number": 1})),
    )
    with pytest.raises(AdapterError, match="unexpected pull request"):
        adapter.get_pr(1)


def test_options_are_strict() -> None:
    with pytest.raises(ValidationError):
        Options(url="http://user:pass@git.lab.local/", repo=REPO)
    with pytest.raises(ValidationError):
        Options(url=URL, repo="no-slash")
    with pytest.raises(ValidationError):
        Options(url=URL, repo="a/b/c")
