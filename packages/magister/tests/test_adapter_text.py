from __future__ import annotations

import pytest

from magister.adapters import html
from magister.adapters.text import acceptance_criteria


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Nothing here\n- not a criterion", ()),
        (
            "Intro\n\n## Acceptance criteria\n\n- one\n  wrapped\n- **two**\n"
            "  - nested\n\n## Notes\n\n- not one",
            ("one wrapped", "**two** nested"),
        ),
        (
            "### Acceptance Criteria:\n1. a\n2) b\n- [ ] c\n- [x] d",
            ("a", "b", "c", "d"),
        ),
        (
            "**Acceptance criteria:**\n\n- a\n- b\n\nSome closing text\n- c",
            ("a", "b"),
        ),
        ("Acceptance criteria\n* a\n* b", ("a", "b")),
        (
            "Context\n\nGiven a user\nWhen they log in\n"
            "Then they see home\nAnd a banner\n",
            (
                "Given a user",
                "When they log in",
                "Then they see home",
                "And a banner",
            ),
        ),
        (
            "## Acceptance criteria\n- Given x\n- When y\n- Then z\n\n"
            "And unrelated",
            ("Given x", "When y", "Then z"),
        ),
        ("And alone is not BDD\nBut neither is this", ()),
        (
            "```\n## Acceptance criteria\n- fenced\nGiven fenced\n```\n- plain",
            (),
        ),
        ("# Acceptance criteria\r\n- a\r\n# Next\r\n- b", ("a",)),
    ],
)
def test_acceptance_criteria(body: str, expected: tuple[str, ...]) -> None:
    assert acceptance_criteria(body) == expected


def test_html_round_trip_of_the_bot_markdown() -> None:
    markdown = "# Title\n\nline <b>1</b>\nline 2\n\n- a **b** `c <d>`\n- [x](https://e.example/?a=1&b=2)\n\n```\n<x>\n```"
    assert html.from_markdown(markdown) == (
        "<h1>Title</h1>"
        "<p>line &lt;b&gt;1&lt;/b&gt;<br>line 2</p>"
        "<ul><li><p>a <strong>b</strong> <code>c &lt;d&gt;</code></p></li>"
        '<li><p><a href="https://e.example/?a=1&amp;b=2">x</a></p></li></ul>'
        "<pre><code>&lt;x&gt;</code></pre>"
    )


def test_html_links_only_with_http_urls() -> None:
    assert "<a" not in html.from_markdown("[x](javascript:alert(1))")


def test_html_to_markdown_keeps_plain_text() -> None:
    assert html.to_markdown("just *text*") == "just *text*"
    assert (
        html.to_markdown("<h2>Hi</h2><ul><li><p>a</p></li></ul>")
        == "## Hi\n\n- a"
    )
