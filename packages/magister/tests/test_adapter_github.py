from __future__ import annotations

import httpx
import pytest
from pydantic import ValidationError

from magister.adapters.base import AdapterError, PullRequestDraft
from magister.adapters.github import Options
from tests.fakes_github import (
    REPO,
    TOKEN,
    Server,
    pull,
    thread,
    thread_comment,
)

DRAFT = PullRequestDraft(
    branch="feat/x", base="main", title="PROJ-1: x", body="Body"
)


def test_headers() -> None:
    server = Server()
    server.prs.append(pull(1, "feat/x"))
    server.adapter().get_pr(1)
    [headers] = server.headers
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert headers["Accept"] == "application/vnd.github+json"
    assert headers["X-GitHub-Api-Version"] == "2022-11-28"


def test_get_pr_states() -> None:
    server = Server()
    server.prs += [
        pull(1, "a"),
        pull(2, "b", state="closed"),
        pull(3, "c", state="closed", merged_at="2026-01-01T00:00:00Z"),
        pull(4, "d", state="closed", merged=True),
    ]
    adapter = server.adapter()
    states = [adapter.get_pr(n).state for n in (1, 2, 3, 4)]
    assert states == ["open", "closed", "merged", "merged"]
    found = adapter.get_pr(1)
    assert found.head_branch == "a"
    assert found.head_sha == f"{1:040x}"
    assert found.url == f"https://github.com/{REPO}/pull/1"


def test_find_pr_queries_the_head_and_ignores_forks() -> None:
    server = Server(page_size=1)
    server.prs += [
        pull(1, "feat/x", repo="eve/widgets"),
        pull(2, "other"),
        pull(3, "feat/x"),
    ]
    found = server.adapter().find_pr("feat/x")
    assert found is not None and found.number == 3
    first = server.requests[0][1]
    assert "head=acme%3Afeat%2Fx" in first and "state=open" in first
    assert server.adapter().find_pr("missing") is None


def test_find_pr_with_a_deleted_fork() -> None:
    server = Server()
    server.prs.append(
        pull(1, "feat/x")
        | {"head": {"ref": "feat/x", "sha": "a", "repo": None}}
    )
    assert server.adapter().find_pr("feat/x") is None


def test_create_pr_with_labels_and_reviewers() -> None:
    server = Server()
    draft = PullRequestDraft(
        **{**DRAFT.__dict__, "labels": ("bot",), "reviewers": ("alice", "bob")}
    )
    created = server.adapter().create_pr(draft)
    assert (created.number, created.state, created.head_branch) == (
        1,
        "open",
        "feat/x",
    )
    posts = {
        url.split("api.github.com")[1]: body
        for m, url, body in server.requests
        if m == "POST"
    }
    assert posts[f"/repos/{REPO}/pulls"] == {
        "title": "PROJ-1: x",
        "head": "feat/x",
        "base": "main",
        "body": "Body",
    }
    assert posts[f"/repos/{REPO}/issues/1/labels"] == {"labels": ["bot"]}
    assert posts[f"/repos/{REPO}/pulls/1/requested_reviewers"] == {
        "reviewers": ["alice", "bob"]
    }


def test_create_pr_without_extras_makes_one_request() -> None:
    server = Server()
    server.adapter().create_pr(DRAFT)
    assert len(server.requests) == 1


def test_update_pr() -> None:
    server = Server()
    adapter = server.adapter()
    created = adapter.create_pr(DRAFT)
    adapter.update_pr(
        created.number,
        PullRequestDraft(**{**DRAFT.__dict__, "title": "new", "body": "b2"}),
    )
    assert server.prs[0]["title"] == "new"
    patch = [r for r in server.requests if r[0] == "PATCH"]
    assert [r[2] for r in patch] == [{"title": "new", "body": "b2"}]


def test_comment_pr() -> None:
    server = Server()
    server.adapter().comment_pr(5, "hi")
    assert server.issue_comments == [(5, "hi")]


def test_review_comments_skip_resolved_and_outdated_threads() -> None:
    server = Server(thread_page=2)
    server.prs.append(pull(1, "feat/x"))
    server.threads = [
        thread(thread_comment(5), thread_comment(6, author=None, line=None)),
        thread(thread_comment(1), resolved=True),
        thread(thread_comment(2), outdated=True),
        thread(thread_comment(3, line=None, originalLine=8)),
        thread(thread_comment(4, commit=None, path=None)),
    ]
    comments = server.adapter().review_comments(1)
    assert [c.comment_id for c in comments] == ["3", "4", "5", "6"]
    third = comments[2]
    assert third.author == "alice"
    assert (third.path, third.line) == ("src/app.py", 12)
    assert third.commit_sha == "c" * 40
    assert third.diff_hunk.startswith("@@")
    assert third.body == "comment 5"
    assert comments[0].line == 8
    assert comments[1].commit_sha == "" and comments[1].path == ""
    assert comments[3].author == "ghost" and comments[3].line == 10
    graphql = [r for r in server.requests if r[1].endswith("/graphql")]
    assert len(graphql) == 3
    assert graphql[1][2]["variables"]["cursor"] == "2"


def test_review_comments_page_cap() -> None:
    server = Server(thread_page=1)
    server.prs.append(pull(1, "x"))
    server.threads = [thread(thread_comment(n)) for n in range(1, 40)]
    with pytest.raises(AdapterError, match="more than 20 pages"):
        server.adapter().review_comments(1)


def test_graphql_errors_and_missing_pr() -> None:
    server = Server()
    with pytest.raises(AdapterError, match="pull request 9 not found"):
        server.adapter().review_comments(9)
    server.prs.append(pull(1, "x"))
    server.graphql_errors = [{"message": "Something " + "bad " * 200}]
    with pytest.raises(AdapterError) as failure:
        server.adapter().review_comments(1)
    assert str(failure.value).startswith(
        "POST https://api.github.com/graphql: query failed"
    )
    assert len(str(failure.value)) < 400


def test_enterprise_graphql_endpoint() -> None:
    server = Server()
    server.prs.append(pull(1, "x"))
    adapter = server.adapter(url="https://ghe.example/api/v3")
    assert adapter.review_comments(1) == []
    assert server.requests[0][1] == "https://ghe.example/api/graphql"
    adapter.get_pr(1)
    assert (
        server.requests[1][1]
        == f"https://ghe.example/api/v3/repos/{REPO}/pulls/1"
    )


def test_errors_hide_the_token() -> None:
    server = Server()
    server.failures[f"/repos/{REPO}/pulls/1"] = 500
    with pytest.raises(AdapterError) as failure:
        server.adapter().get_pr(1)
    assert TOKEN not in str(failure.value)
    assert str(failure.value) == (
        f"GET /repos/{REPO}/pulls/1 returned 500: Bad credentials ***"
    )
    server.failures[f"/repos/{REPO}/pulls/1"] = 401
    with pytest.raises(
        AdapterError, match="invalid token or missing permission"
    ):
        server.adapter().get_pr(1)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(request.headers["Authorization"])

    from pydantic import SecretStr

    from magister.adapters.github import GitHubAdapter

    adapter = GitHubAdapter(
        Options(repo=REPO), SecretStr(TOKEN), httpx.MockTransport(down)
    )
    with pytest.raises(AdapterError) as failure:
        adapter.comment_pr(1, "x")
    assert (
        str(failure.value)
        == f"POST /repos/{REPO}/issues/1/comments failed: ReadTimeout"
    )


def test_options_are_strict() -> None:
    assert Options(repo=REPO).url == "https://api.github.com"
    with pytest.raises(ValidationError):
        Options(repo="no-slash")
    with pytest.raises(ValidationError):
        Options(repo=REPO, url="https://u:p@ghe.example")
