from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from magister.adapters.base import AdapterError
from magister.adapters.vikunja import Options, VikunjaAdapter
from tests.fakes_vikunja import STATES, TOKEN, URL, Server


def test_get_ticket_by_key_converts_html_and_extracts_criteria() -> None:
    server = Server()
    ticket = server.adapter().get_ticket("HORT-2")
    assert ticket.ticket_id == "HORT-2"
    assert ticket.title == "Story 1: Design system theme"
    assert ticket.url == "http://board.lab.local/tasks/2"
    assert ticket.status == "open"
    assert ticket.body.startswith("Blocked by: nothing")
    assert "## Acceptance criteria" in ticket.body
    assert len(ticket.acceptance_criteria) == 4
    assert ticket.acceptance_criteria[1] == (
        "LocalExtendedColors provides the four success tokens for both themes"
    )


def test_get_ticket_by_numeric_id_and_key_prefix_check() -> None:
    adapter = Server().adapter()
    assert adapter.get_ticket("2").ticket_id == "HORT-2"
    with pytest.raises(AdapterError, match="invalid ticket id"):
        adapter.get_ticket("OTHER-2")
    with pytest.raises(AdapterError, match="no such task: HORT-99"):
        adapter.get_ticket("HORT-99")


def test_lookup_reads_every_page() -> None:
    server = Server(page_size=1)
    assert server.adapter().get_ticket("HORT-4").ticket_id == "HORT-4"
    pages = [r for r in server.requests if r[1] == "/tasks"]
    assert len(pages) >= 4


def test_task_of_another_project_is_refused() -> None:
    server = Server()
    server.tasks[2]["project_id"] = 9
    with pytest.raises(AdapterError, match="is not in Hortinomicon"):
        server.adapter().get_ticket("2")
    with pytest.raises(AdapterError, match="is not in Hortinomicon"):
        server.adapter().comment("2", "hi")


def test_attach_link_needs_an_http_url() -> None:
    with pytest.raises(AdapterError, match="http"):
        Server().adapter().attach_link("HORT-3", "javascript:alert(1)", "x")


def test_comment_is_sent_as_escaped_html() -> None:
    server = Server()
    server.adapter().comment(
        "HORT-2", "**hi** <script>x</script>\n\n- `a`\n- b"
    )
    [text] = server.comments[2]
    assert text == (
        "<p><strong>hi</strong> &lt;script&gt;x&lt;/script&gt;</p>"
        "<ul><li><p><code>a</code></p></li><li><p>b</p></li></ul>"
    )


def test_attach_link_posts_a_comment_with_the_link() -> None:
    server = Server()
    server.adapter().attach_link(
        "HORT-3", "https://git.example/pr/1?a=1&b=2", "PR <1>"
    )
    assert server.comments[3] == [
        '<p><a href="https://git.example/pr/1?a=1&amp;b=2">PR &lt;1&gt;</a></p>'
    ]


def test_transition_moves_bucket_and_sets_done_flag() -> None:
    server = Server()
    adapter = server.adapter()
    adapter.transition("HORT-3", "in_progress")
    assert server.bucket_title(3) == "In Progress"
    assert server.tasks[3]["done"] is False
    adapter.transition("HORT-3", "done")
    assert server.bucket_title(3) == "Done"
    assert server.tasks[3]["done"] is True
    adapter.transition("HORT-3", "in_review")
    assert server.bucket_title(3) == "In Review"
    assert server.tasks[3]["done"] is False


def test_done_without_a_bucket_only_sets_the_flag() -> None:
    server = Server()
    server.adapter(states={}).transition("HORT-3", "done")
    assert server.tasks[3]["done"] is True
    assert not any("buckets" in path for _, path, _ in server.requests)


def test_transition_errors() -> None:
    server = Server()
    with pytest.raises(AdapterError, match="no Vikunja bucket configured"):
        server.adapter(states={}).transition("HORT-3", "blocked")
    with pytest.raises(AdapterError, match="unknown ticket state"):
        server.adapter().transition("HORT-3", "finished")
    with pytest.raises(AdapterError, match="no bucket called 'Nowhere'"):
        server.adapter(states={"blocked": "Nowhere"}).transition(
            "HORT-3", "blocked"
        )


def test_errors_hide_the_token() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"refused {request.headers['Authorization']}")

    options = Options(url=URL, project="P", key_prefix="HORT", states=STATES)
    adapter = VikunjaAdapter(
        options, SecretStr(TOKEN), httpx.MockTransport(down)
    )
    with pytest.raises(AdapterError) as failure:
        adapter.get_ticket("5")
    assert TOKEN not in str(failure.value)
    assert str(failure.value) == "GET /tasks/5 failed: ConnectError"


def test_auth_failure_is_short() -> None:
    server = Server()
    server.failures["/tasks/2"] = 401
    with pytest.raises(
        AdapterError, match="invalid token or missing permission"
    ):
        server.adapter().get_ticket("2")


def test_options_are_strict() -> None:
    with pytest.raises(ValidationError):
        Options(url="http://u:p@board/", project="P", key_prefix="H")
    with pytest.raises(ValidationError):
        Options(url=URL, project="P", key_prefix="H", states={"nope": "x"})
    with pytest.raises(ValidationError):
        Options(url=URL, project="P", key_prefix="H", extra=1)  # type: ignore[call-arg]
