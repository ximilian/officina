"""Text helpers shared by the tracker adapters."""

from __future__ import annotations

import re

_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_LABEL = re.compile(r"^[*_ ]*acceptance criteria[*_ ]*:?[*_ ]*$", re.IGNORECASE)
_ITEM = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.*\S)\s*$")
_BDD = re.compile(r"^(given|when|then)\b", re.IGNORECASE)
_BDD_CONTINUE = re.compile(r"^(and|but)\b", re.IGNORECASE)
_MARKER = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
_FENCE = re.compile(r"^\s*(```|~~~)")


def acceptance_criteria(body: str) -> tuple[str, ...]:
    """Items under an "Acceptance criteria" heading, then BDD step lines."""
    found: list[str] = []
    section = 0
    """Heading level of the open section; 7 for a plain label; 0 outside."""
    item = -1
    previous_bdd = False
    fenced = False
    for raw in body.replace("\r\n", "\n").split("\n"):
        if _FENCE.match(raw):
            fenced = not fenced
            continue
        if fenced:
            continue
        line = raw.strip()
        heading = _HEADING.match(raw)
        if heading:
            title = heading[2].strip("*_ :")
            level = len(heading[1])
            if title.lower() == "acceptance criteria":
                section, item = level, -1
            elif level <= section:
                section = 0
            previous_bdd = False
            continue
        if _LABEL.match(line):
            section, item = 7, -1
            previous_bdd = False
            continue
        bare = _MARKER.sub("", line)
        if _BDD.match(bare) or (previous_bdd and _BDD_CONTINUE.match(bare)):
            previous_bdd = True
            if bare not in found:
                found.append(bare)
            item = -1
            continue
        previous_bdd = False
        if not section or not line:
            continue
        match = _ITEM.match(raw)
        if match and not match[1]:
            found.append(match[2])
            item = len(found) - 1
        elif item >= 0 and raw[:1] in " \t":
            # Wrapped lines and nested items belong to their top-level item.
            nested = _MARKER.sub("", line)
            found[item] = f"{found[item]} {nested}"
        elif section == 7 and item >= 0:
            section = 0
    return tuple(found)
