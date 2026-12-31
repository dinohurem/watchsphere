"""Headings without content below a watch. Pure; shared by the generator and the parser audit."""
from __future__ import annotations

import re

_CONDITION_HEADING_RE = re.compile(
    r"^[\W_]*(?:brand\s*new|like\s*new|new|unworn|nos|used|pre-?owned|second[\s-]?hand)\s*[:：][\W_]*$", re.I)
_URL_RE = re.compile(r"https?://\S+", re.I)
_AMOUNT_RE = re.compile(r"\d[\d.,]{3,}|\d\s?[km](?![a-z])", re.I)


def drop_empty_condition_headings(text: str) -> str:
    """The text without a "Used:" / "New:" heading that has no amount below it: an empty section of the dealer's
    template ("pam01539 64800 n12 -38 / Pp: / Used: / Welcome to offer"), not the condition of the watch above.
    A heading with an amount below it stays: the price may be this watch's."""
    lines = text.split("\n")
    out: list[str] = []
    for i, line in enumerate(lines):
        if i and _CONDITION_HEADING_RE.match(line) and not _AMOUNT_RE.search(
                _URL_RE.sub(" ", "\n".join(lines[i + 1:]))) and _AMOUNT_RE.search("\n".join(lines[:i])):
            continue
        out.append(line)
    return "\n".join(out)
