"""Convert between the HTML a web editor stores and Markdown or plain text."""

from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser

_HTML = re.compile(
    r"<(p|h[1-6]|ul|ol|blockquote|pre|div|table|hr|br)\b[^>]*>", re.IGNORECASE
)
_HEADING = re.compile(r"h[1-6]")
_SPACE = re.compile(r"[ \t\r\n\f]+")
_INLINE = {"strong": "**", "b": "**", "em": "*", "i": "*", "code": "`"}
_BLOCKS = frozenset({"p", "div", "table", "tr"})


def to_markdown(text: str) -> str:
    """Return `text` as Markdown; text that is not HTML is unchanged."""
    return _convert(text, plain=False)


def to_text(text: str) -> str:
    """Return `text` without markup; quotes keep their `>`."""
    return _convert(text, plain=True)


def _convert(text: str, *, plain: bool) -> str:
    if not _HTML.match(text.lstrip()):
        return text
    converter = _Converter(plain)
    converter.feed(text)
    converter.close()
    return converter.result()


class _Converter(HTMLParser):
    def __init__(self, plain: bool) -> None:
        super().__init__()
        self.plain = plain
        self._out: list[str] = []
        self._breaks = 0
        """Newlines owed before the next text."""
        self._space = False
        self._prefix = ""
        """List marker or heading hashes owed before the next text."""
        self._lists: list[int | None] = []
        """Next number of each open list; `None` for bullets."""
        self._quotes = 0
        self._pre = False
        self._opening = ""
        self._links: list[str] = []

    def result(self) -> str:
        return "".join(self._out).strip()

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        attributes = dict(attrs)
        if tag in ("ul", "ol"):
            self._break(1 if self._lists else 2)
            self._lists.append(1 if tag == "ol" else None)
        elif tag == "li":
            self._break(1)
            number = self._lists[-1] if self._lists else None
            if number is not None:
                self._lists[-1] = number + 1
            if not self.plain:
                # Nesting needs the width of each parent's marker.
                indent = "".join(
                    "  " if n is None else "   " for n in self._lists[:-1]
                )
                self._prefix = (
                    f"{indent}{'-' if number is None else f'{number}.'} "
                )
        elif _HEADING.fullmatch(tag):
            self._break(2)
            self._prefix = "" if self.plain else f"{'#' * int(tag[1])} "
        elif tag == "br":
            self._out.append("\n")
            self._space = False
        elif tag == "blockquote":
            self._break(2)
            self._quotes += 1
        elif tag == "pre":
            self._break(2)
            if not self.plain:
                self._write("```")
                self._break(1)
            self._pre = True
        elif tag == "hr":
            self._break(2)
            self._write("" if self.plain else "---")
            self._break(2)
        elif tag in _BLOCKS:
            # A list item's own paragraph stays on the marker's line.
            if not self._prefix:
                self._break(1 if self._lists or tag == "tr" else 2)
        elif tag in ("td", "th"):
            self._space = True
        elif tag == "img":
            alt, source = (
                attributes.get("alt") or "",
                attributes.get("src") or "",
            )
            self._write(alt if self.plain else f"![{alt}]({source})")
        elif not self.plain and not self._pre:
            if tag in _INLINE:
                self._opening += _INLINE[tag]
            elif tag == "a":
                self._links.append(attributes.get("href") or "")
                self._opening += "["

    def handle_endtag(self, tag: str) -> None:
        if tag in ("ul", "ol"):
            if self._lists:
                self._lists.pop()
            self._break(1 if self._lists else 2)
        elif tag == "li":
            self._prefix = ""
            self._break(1)
        elif _HEADING.fullmatch(tag):
            self._prefix = ""
            self._break(2)
        elif tag == "blockquote":
            self._quotes = max(self._quotes - 1, 0)
            self._break(2)
        elif tag == "pre":
            self._pre = False
            if not self.plain:
                self._break(1)
                self._write("```")
            self._break(2)
        elif tag in _BLOCKS:
            self._break(1 if self._lists or tag == "tr" else 2)
        elif not self.plain and not self._pre:
            if tag in _INLINE:
                self._close(_INLINE[tag])
            elif tag == "a" and self._links:
                self._close(f"]({self._links.pop()})")

    def handle_data(self, data: str) -> None:
        if self._pre:
            self._write(data)
            return
        text = _SPACE.sub(" ", data)
        if text.startswith(" "):
            self._space = True
        if stripped := text.strip(" "):
            self._write(stripped)
            self._space = text.endswith(" ")

    def _break(self, count: int) -> None:
        self._breaks = max(self._breaks, count)
        self._space = False

    def _close(self, mark: str) -> None:
        if self._opening:  # Nothing was written inside the element.
            self._opening = ""
        else:
            self._out.append(mark)

    def _write(self, text: str) -> None:
        if not text:
            return
        quote = "> " * self._quotes
        if self._breaks and self._out:
            self._out.append("\n" * self._breaks)
        start = not self._out or self._out[-1].endswith("\n")
        if start:
            self._out.append(quote + self._prefix)
        elif self._space:
            self._out.append(" ")
        self._out.append(self._opening + text.replace("\n", f"\n{quote}"))
        self._breaks, self._space, self._prefix, self._opening = (
            0,
            False,
            "",
            "",
        )


_CODE = re.compile(r"(`+)(.+?)\1")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_TITLE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")


def from_markdown(markdown: str) -> str:
    """Render the Markdown subset the bot posts as HTML.

    Everything is escaped first, so the result never carries raw markup from
    the input. Supported: paragraphs, headings, bullets, fenced code, inline
    code, bold and http(s) links.
    """
    out: list[str] = []
    paragraph: list[str] = []
    bullets: list[str] = []
    code: list[str] | None = None

    def flush() -> None:
        if paragraph:
            out.append("<p>" + "<br>".join(paragraph) + "</p>")
            paragraph.clear()
        if bullets:
            items = "".join(f"<li><p>{b}</p></li>" for b in bullets)
            out.append(f"<ul>{items}</ul>")
            bullets.clear()

    for line in markdown.replace("\r\n", "\n").split("\n"):
        if line.strip().startswith("```"):
            if code is None:
                flush()
                code = []
            else:
                body = escape("\n".join(code))
                out.append(f"<pre><code>{body}</code></pre>")
                code = None
        elif code is not None:
            code.append(line)
        elif not line.strip():
            flush()
        elif title := _TITLE.match(line):
            flush()
            level = len(title[1])
            out.append(f"<h{level}>{_inline_html(title[2])}</h{level}>")
        elif bullet := _BULLET.match(line):
            if paragraph:
                flush()
            bullets.append(_inline_html(bullet[1]))
        else:
            if bullets:
                flush()
            paragraph.append(_inline_html(line.strip()))
    if code is not None:
        out.append(f"<pre><code>{escape(chr(10).join(code))}</code></pre>")
    flush()
    return "".join(out)


def _inline_html(text: str) -> str:
    parts = []
    last = 0
    for match in _CODE.finditer(text):
        parts.append(_marks(text[last : match.start()]))
        parts.append(f"<code>{escape(match[2])}</code>")
        last = match.end()
    parts.append(_marks(text[last:]))
    return "".join(parts)


def _marks(text: str) -> str:
    safe = escape(text)
    safe = _LINK.sub(r'<a href="\2">\1</a>', safe)
    return _BOLD.sub(r"<strong>\1</strong>", safe)
