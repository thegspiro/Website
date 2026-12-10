"""Render Markdown from The Logbook's repository into safe HTML.

The repository's Markdown is written to read correctly on GitHub, so its
relative links point at files in the repository. Here they are pointed at
the same page under /help when the help site publishes it, and at GitHub
otherwise. Output goes through an allow-list sanitiser before it is stored,
so nothing in the repository can put a script on the site.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable
from urllib.parse import urlsplit

import nh3
from markdown_it import MarkdownIt

ALLOWED_TAGS = {
    "a", "blockquote", "br", "code", "del", "details", "em", "h1", "h2", "h3",
    "h4", "h5", "h6", "hr", "img", "li", "ol", "p", "pre", "strong", "summary",
    "table", "tbody", "td", "th", "thead", "tr", "ul",
}  # fmt: skip
ALLOWED_ATTRIBUTES = {"a": {"href", "title"}, "img": {"src", "alt", "title"}}
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")
HELP_ROOTS = ("docs/", "wiki/")
HELP_SITE_CONTENT = "docs-site/content/"

HelpExists = Callable[[str], bool]


def _md() -> MarkdownIt:
    # html=False: raw HTML in the source is escaped, not passed through.
    return MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")


def help_path_for(repo_path: str) -> str | None:
    """The /help address MkDocs gives a repository Markdown file, if any."""
    if not repo_path.endswith(".md"):
        return None
    if repo_path.startswith(HELP_SITE_CONTENT):
        page = repo_path[len(HELP_SITE_CONTENT) : -3]
    elif repo_path.startswith(HELP_ROOTS):
        page = repo_path[:-3]
    else:
        return None
    if page == "index":
        return "/help/"
    if page.endswith("/index"):
        page = page[: -len("/index")]
    return f"/help/{page}/"


def rewrite_url(
    url: str,
    source_path: str,
    repo: str,
    branch: str,
    *,
    image: bool = False,
    help_exists: HelpExists | None = None,
) -> str:
    parts = urlsplit(url)
    if parts.scheme or url.startswith("//"):
        return url
    if not parts.path:
        return url  # a same-page "#anchor"
    anchor = f"#{parts.fragment}" if parts.fragment else ""
    if parts.path.startswith("/"):
        target = parts.path.lstrip("/")
    else:
        target = posixpath.normpath(posixpath.join(posixpath.dirname(source_path), parts.path))
    if target.startswith("..") or target == ".":
        return f"https://github.com/{repo}"
    if source_path.startswith("wiki/") and target.startswith("wiki/"):
        if not posixpath.splitext(target)[1]:
            target += ".md"
    if image or target.lower().endswith(IMAGE_EXTENSIONS):
        return f"https://raw.githubusercontent.com/{repo}/{branch}/{target}"
    help_url = help_path_for(target)
    if help_url and (help_exists is None or help_exists(help_url)):
        return help_url + anchor
    return f"https://github.com/{repo}/blob/{branch}/{target}{anchor}"


def render_markdown(
    text: str,
    source_path: str,
    repo: str,
    branch: str,
    help_exists: HelpExists | None = None,
) -> str:
    md = _md()
    tokens = md.parse(text)
    for token in tokens:
        for child in token.children or []:
            if child.type == "link_open":
                href = str(child.attrGet("href") or "")
                child.attrSet(
                    "href",
                    rewrite_url(href, source_path, repo, branch, help_exists=help_exists),
                )
            elif child.type == "image":
                src = str(child.attrGet("src") or "")
                child.attrSet(
                    "src",
                    rewrite_url(
                        src, source_path, repo, branch, image=True, help_exists=help_exists
                    ),
                )
    html = md.renderer.render(tokens, md.options, {})
    return sanitize_html(html)


def sanitize_html(html: str) -> str:
    return nh3.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer",
    )


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def split_sections(text: str, level: int) -> list[tuple[str, str]]:
    """Split Markdown into (heading, body) pairs at the given heading level.

    Lines inside fenced code blocks are never taken for headings. Text before
    the first heading is dropped.
    """
    sections: list[tuple[str, str]] = []
    current: str | None = None
    body: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        match = None if in_fence else _HEADING_RE.match(line)
        if match and len(match.group(1)) <= level:
            if current is not None:
                sections.append((current, "\n".join(body).strip()))
            current = match.group(2) if len(match.group(1)) == level else None
            body = []
            continue
        if current is not None:
            body.append(line)
    if current is not None:
        sections.append((current, "\n".join(body).strip()))
    return sections


def section(text: str, heading: str, level: int = 2) -> str | None:
    for title, body in split_sections(text, level):
        if title.strip().lower() == heading.strip().lower():
            return body
    return None


_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")


def plain_heading(title: str) -> str:
    """'Training ([Guide](docs/x.md))' -> 'Training'."""
    stripped = _MD_LINK_RE.sub("", title)
    stripped = re.sub(r"\(\s*\)", "", stripped)
    return re.sub(r"\s+", " ", stripped).strip(" -:")
