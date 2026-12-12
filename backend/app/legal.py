"""Terms of Service and Privacy Policy pages.

The text is Markdown in backend/content/legal/. A page goes live only when
LEGAL_PAGES_ENABLED is on *and* its text has no fill-in fields left, such as
[BUSINESS NAME]. Until then the address answers 404 and the footer has no
link, and admins can read a preview at /admin/legal.
"""

from __future__ import annotations

import re
from functools import lru_cache

from markdown_it import MarkdownIt
from markupsafe import Markup

from app.config import Settings
from app.markdown import sanitize_html
from app.web import CONTENT_DIR, trusted_html

PAGES = {"terms": "Terms of Service", "privacy": "Privacy Policy"}
# A bracketed field starting with capital letters: [STATE], [BUSINESS NAME],
# [RETENTION PERIOD, e.g. 3 years], [IF ANALYTICS ARE USED: ...]. Not a
# Markdown link label such as [ACME Fire Systems](https://...), which is
# followed by "(", "[" or ":".
PLACEHOLDER_RE = re.compile(r"\[[A-Z][A-Z0-9 /]{2,}[^\]\n]*\](?![(\[:])")


@lru_cache(maxsize=len(PAGES))
def legal_text(name: str) -> str:
    if name not in PAGES:
        raise KeyError(name)
    return (CONTENT_DIR / "legal" / f"{name}.md").read_text("utf-8")


def placeholders(text: str) -> list[str]:
    """Fill-in fields still in the text, each once, in order."""
    return list(dict.fromkeys(PLACEHOLDER_RE.findall(text)))


def is_live(settings: Settings, name: str) -> bool:
    return settings.legal_pages_enabled and not placeholders(legal_text(name))


def live_pages(settings: Settings) -> list[tuple[str, str]]:
    """(address, title) of the pages that are live, for the footer."""
    if not settings.legal_pages_enabled:
        return []
    return [(f"/{name}", title) for name, title in PAGES.items() if is_live(settings, name)]


def legal_html(name: str) -> Markup:
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    return trusted_html(sanitize_html(md.render(legal_text(name))))
