"""Shapes the synced install guide for the Install page.

The guide comes from The Logbook's repository as one long run of HTML, already
sanitised. This cuts it at its headings, so the page can list its sections, and
marks the ones a first install doesn't need so the page can fold them away. The
guide's words are unchanged; only its emoji and typed "[ ]" boxes are dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import unescape

# Headings of sections that are for later, or for when something went wrong. A
# section the guide gains under any other name is shown in full.
_LATER_RE = re.compile(
    r"conflict|clean-?up|included|command|updat|troubleshoot|community app|getting help"
    r"|quick reference",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(r"<h2[^>]*>(.*?)</h2>", re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_MARK_RE = re.compile(
    r"(<(?:li|p|h[2-6])\b[^>]*>\s*)"
    r"(?:(?:[\u2600-\u27bf\u2b00-\u2bff\U0001f000-\U0001faff][\ufe0f\u200d]*)+\s*|\[[ xX]\]\s+)"
)


@dataclass(frozen=True)
class Section:
    anchor: str
    title: str  # plain text; the template escapes it
    html: str
    folded: bool


def split_guide(html: str) -> tuple[str, list[Section]]:
    """The text above the first heading, and a section for each heading."""
    html = _MARK_RE.sub(r"\1", html)
    # Long commands scroll sideways; this lets the keyboard scroll them too.
    html = html.replace("<pre>", '<pre tabindex="0">')
    parts = _HEADING_RE.split(html)
    sections: list[Section] = []
    used: set[str] = set()
    for heading, body in zip(parts[1::2], parts[2::2]):
        title = " ".join(unescape(_TAG_RE.sub("", heading)).split())
        base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "section"
        anchor, n = base, 2
        # "main" is the page's own; the rest is for headings used twice.
        while anchor in used or anchor == "main":
            anchor, n = f"{base}-{n}", n + 1
        used.add(anchor)
        # The page draws its own line above each section.
        body = re.sub(r"\s*<hr\s*/?>\s*$", "", body.strip())
        sections.append(Section(anchor, title, body, bool(_LATER_RE.search(title))))
    return parts[0].strip(), sections
