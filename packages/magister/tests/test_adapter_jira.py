from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from magister.adapters import adf
from magister.adapters.base import AdapterError
from magister.adapters.jira import JiraAdapter, Options
from tests.fakes_jira import EMAIL, TOKEN, URL, Server, doc, para


def test_get_ticket_converts_adf_and_extracts_criteria() -> None:
    ticket = Server().adapter().get_ticket("ENG-7")
    assert ticket.ticket_id == "ENG-7"
    assert ticket.title == "CSV export"
    assert ticket.status == "To Do"
    assert ticket.url == f"{URL}/browse/ENG-7"
    assert ticket.body == (
        "Export the report as CSV.\n\n## Acceptance criteria\n\n"
        "- The file has a header row\n- Dates are ISO 8601"
    )
    assert ticket.acceptance_criteria == (
        "The file has a header row",
        "Dates are ISO 8601",
    )


def test_ticket_without_description() -> None:
    ticket = Server().adapter().get_ticket("ENG-8")
    assert ticket.body == ""
    assert ticket.acceptance_criteria == ()


@pytest.mark.parametrize(
    "key", ["eng-7", "ENG7", "ENG-", "ENG-7/../x", "E-1", "ENG-7 "]
)
def test_invalid_keys_never_reach_the_network(key: str) -> None:
    server = Server()
    with pytest.raises(AdapterError, match="invalid ticket id"):
        server.adapter().get_ticket(key)
    assert server.requests == []


def test_key_must_belong_to_the_configured_project() -> None:
    server = Server()
    with pytest.raises(AdapterError, match="invalid ticket id"):
        server.adapter(project="OPS").get_ticket("ENG-7")
    assert (
        server.adapter(project="ENG").get_ticket("ENG-7").title == "CSV export"
    )


def test_comment_is_adf_paragraphs() -> None:
    server = Server()
    server.adapter().comment(
        "ENG-7",
        "Line one\nline two\n\nSee https://x.example/pr/1\n\n```\ncode\n```",
    )
    [(key, body)] = server.comments
    assert key == "ENG-7"
    assert body["type"] == "doc" and body["version"] == 1
    assert body["content"] == [
        {
            "type": "paragraph",
            "content": [
                {"type": "text", "text": "Line one"},
                {"type": "hardBreak"},
                {"type": "text", "text": "line two"},
            ],
        },
        para("See https://x.example/pr/1"),
        {"type": "codeBlock", "content": [{"type": "text", "text": "code"}]},
    ]


def test_attach_link_posts_a_remote_link() -> None:
    server = Server()
    server.adapter().attach_link("ENG-7", "https://git.example/pr/1", "PR 1")
    assert server.links == [
        ("ENG-7", {"url": "https://git.example/pr/1", "title": "PR 1"})
    ]


def test_transition_matches_the_name_case_insensitively() -> None:
    server = Server()
    adapter = server.adapter(
        transitions={"in_progress": "START PROGRESS", "done": "done"}
    )
    adapter.transition("ENG-7", "in_progress")
    adapter.transition("ENG-7", "done")
    assert server.transitioned == [("ENG-7", "11"), ("ENG-7", "21")]


def test_missing_transition_is_an_error() -> None:
    server = Server()
    with pytest.raises(
        AdapterError, match="no transition named 'Request review'"
    ):
        server.adapter().transition("ENG-7", "in_review")
    with pytest.raises(AdapterError, match="no Jira transition configured"):
        server.adapter().transition("ENG-7", "blocked")
    with pytest.raises(AdapterError, match="unknown ticket state"):
        server.adapter().transition("ENG-7", "later")
    assert server.transitioned == []


def test_error_reason_is_short_and_hides_the_token() -> None:
    server = Server()
    server.failures["/rest/api/3/issue/ENG-7"] = 400
    with pytest.raises(AdapterError) as failure:
        server.adapter().get_ticket("ENG-7")
    assert TOKEN not in str(failure.value)
    assert str(failure.value) == (
        "GET /rest/api/3/issue/ENG-7 returned 400: failed with ***"
    )


def test_long_reason_is_cut() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "x" * 1000})

    options = Options(url=URL, email=EMAIL)
    adapter = JiraAdapter(
        options, SecretStr(TOKEN), httpx.MockTransport(answer)
    )
    with pytest.raises(AdapterError) as failure:
        adapter.get_ticket("ENG-7")
    assert len(str(failure.value)) < 400


def test_not_found_and_auth_errors() -> None:
    server = Server()
    with pytest.raises(
        AdapterError, match="returned 404: Issue does not exist"
    ):
        server.adapter().get_ticket("ENG-99")
    server.failures["/rest/api/3/issue/ENG-7"] = 401
    with pytest.raises(
        AdapterError, match="invalid token or missing permission"
    ):
        server.adapter().get_ticket("ENG-7")


def test_options_are_strict() -> None:
    with pytest.raises(ValidationError):
        Options(url=URL, email="not-an-email")
    with pytest.raises(ValidationError):
        Options(url=URL, email=EMAIL, project="eng")
    with pytest.raises(ValidationError):
        Options(url=URL, email=EMAIL, transitions={"nope": "Done"})


def test_adf_to_markdown() -> None:
    document = doc(
        {
            "type": "heading",
            "attrs": {"level": 3},
            "content": [{"type": "text", "text": "Title"}],
        },
        {
            "type": "paragraph",
            "content": [
                {"type": "text", "text": "plain "},
                {"type": "text", "text": "bold", "marks": [{"type": "strong"}]},
                {"type": "text", "text": " "},
                {"type": "text", "text": "x()", "marks": [{"type": "code"}]},
                {"type": "hardBreak"},
                {
                    "type": "text",
                    "text": "site",
                    "marks": [
                        {"type": "link", "attrs": {"href": "https://a.example"}}
                    ],
                },
                {"type": "mention", "attrs": {"id": "1", "text": "@ann"}},
            ],
        },
        {
            "type": "orderedList",
            "attrs": {"order": 3},
            "content": [
                {
                    "type": "listItem",
                    "content": [
                        para("three"),
                        {
                            "type": "bulletList",
                            "content": [
                                {
                                    "type": "listItem",
                                    "content": [para("nested")],
                                }
                            ],
                        },
                    ],
                },
                {"type": "listItem", "content": [para("four")]},
            ],
        },
        {
            "type": "codeBlock",
            "attrs": {"language": "py"},
            "content": [{"type": "text", "text": "print(1)\nprint(2)"}],
        },
        {"type": "blockquote", "content": [para("quoted")]},
        {"type": "rule"},
        {
            "type": "panel",
            "attrs": {"panelType": "info"},
            "content": [para("inside a panel")],
        },
        {"type": "somethingNew", "attrs": {"text": "fallback"}},
        {
            "type": "table",
            "content": [
                {
                    "type": "tableRow",
                    "content": [
                        {"type": "tableCell", "content": [para("a")]},
                        {"type": "tableCell", "content": [para("b")]},
                    ],
                }
            ],
        },
    )
    assert adf.to_markdown(document) == (
        "### Title\n\n"
        "plain bold `x()`\n[site](https://a.example)@ann\n\n"
        "3. three\n   - nested\n4. four\n\n"
        "```py\nprint(1)\nprint(2)\n```\n\n"
        "> quoted\n\n---\n\ninside a panel\n\nfallback\n\na | b"
    )


@pytest.mark.parametrize("value", [None, "text", [], {"type": "doc"}])
def test_adf_tolerates_anything(value: object) -> None:
    assert adf.to_markdown(value) == ""
