"""Atlassian Document Format to Markdown, and back for plain comments."""

from __future__ import annotations

import re
from typing import Any

_INLINE_TYPES = frozenset(
    {
        "text",
        "hardBreak",
        "mention",
        "emoji",
        "inlineCard",
        "status",
        "date",
        "mediaInline",
    }
)
_FENCE = re.compile(r"^\s*```")


def to_markdown(document: Any) -> str:
    """Markdown for an ADF document; unknown nodes contribute their text."""
    if not isinstance(document, dict):
        return ""
    return _blocks(_children(document)).strip()


def from_markdown(markdown: str) -> dict[str, Any]:
    """An ADF document: a paragraph per block, fenced code as code blocks."""
    content: list[dict[str, Any]] = []
    block: list[str] = []
    code: list[str] | None = None

    def flush() -> None:
        if block:
            nodes: list[dict[str, Any]] = []
            for line in block:
                if nodes:
                    nodes.append({"type": "hardBreak"})
                if line:
                    nodes.append({"type": "text", "text": line})
            content.append({"type": "paragraph", "content": nodes})
            block.clear()

    for line in markdown.replace("\r\n", "\n").split("\n"):
        if _FENCE.match(line):
            if code is None:
                flush()
                code = []
            else:
                content.append(_code_block(code))
                code = None
        elif code is not None:
            code.append(line)
        elif line.strip():
            block.append(line.rstrip())
        else:
            flush()
    if code is not None:
        content.append(_code_block(code))
    flush()
    return {"version": 1, "type": "doc", "content": content}


def _code_block(lines: list[str]) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "codeBlock"}
    if lines:
        node["content"] = [{"type": "text", "text": "\n".join(lines)}]
    return node


def _children(node: dict[str, Any]) -> list[dict[str, Any]]:
    content = node.get("content")
    if not isinstance(content, list):
        return []
    return [child for child in content if isinstance(child, dict)]


def _attrs(node: dict[str, Any]) -> dict[str, Any]:
    attrs = node.get("attrs")
    return attrs if isinstance(attrs, dict) else {}


def _blocks(nodes: list[dict[str, Any]]) -> str:
    return "\n\n".join(text for node in nodes if (text := _block(node)))


def _block(node: dict[str, Any]) -> str:
    kind = node.get("type")
    children = _children(node)
    if kind == "paragraph":
        return _inline(children)
    if kind == "heading":
        level = min(max(int(_attrs(node).get("level") or 1), 1), 6)
        return f"{'#' * level} {_inline(children)}"
    if kind in ("bulletList", "orderedList"):
        return _list(node)
    if kind == "codeBlock":
        text = "".join(str(c.get("text", "")) for c in children)
        language = str(_attrs(node).get("language") or "")
        return f"```{language}\n{text}\n```"
    if kind == "blockquote":
        quoted = _blocks(children)
        return "\n".join(
            f"> {line}" if line else ">" for line in quoted.split("\n")
        )
    if kind == "rule":
        return "---"
    if kind == "table":
        return "\n".join(_row(row) for row in children)
    if kind in _INLINE_TYPES:
        return _inline([node])
    if children:
        return _blocks(children)
    return str(_attrs(node).get("text") or node.get("text") or "")


def _row(row: dict[str, Any]) -> str:
    cells = [
        _blocks(_children(cell)).replace("\n", " ") for cell in _children(row)
    ]
    return " | ".join(cells)


def _list(node: dict[str, Any]) -> str:
    ordered = node.get("type") == "orderedList"
    number = int(_attrs(node).get("order") or 1)
    lines: list[str] = []
    for item in _children(node):
        marker = f"{number}. " if ordered else "- "
        number += 1
        body = "\n".join(
            text for child in _children(item) if (text := _block(child))
        )
        indent = " " * len(marker)
        first, *rest = body.split("\n") or [""]
        lines.append(marker + first)
        lines.extend(f"{indent}{line}" if line else "" for line in rest)
    return "\n".join(lines)


def _inline(nodes: list[dict[str, Any]]) -> str:
    return "".join(_inline_node(node) for node in nodes)


def _inline_node(node: dict[str, Any]) -> str:
    kind = node.get("type")
    attrs = _attrs(node)
    if kind == "text":
        return _marked(str(node.get("text", "")), node.get("marks"))
    if kind == "hardBreak":
        return "\n"
    if kind == "inlineCard":
        return str(attrs.get("url") or "")
    if kind == "emoji":
        return str(attrs.get("text") or attrs.get("shortName") or "")
    if kind == "date":
        return str(attrs.get("timestamp") or "")
    if kind in ("mention", "status"):
        return str(attrs.get("text") or "")
    children = _children(node)
    if children:
        return _inline(children)
    return str(attrs.get("text") or node.get("text") or "")


def _marked(text: str, marks: Any) -> str:
    if not isinstance(marks, list):
        return text
    kinds = {m.get("type"): m for m in marks if isinstance(m, dict)}
    if "code" in kinds and text:
        text = f"`{text}`"
    link = kinds.get("link")
    if link is not None:
        href = _attrs(link).get("href")
        if isinstance(href, str) and href and href != text:
            return f"[{text}]({href})"
    return text
