"""Suggest /help guides that match what a department is about to ask.

The /help build (MkDocs with the Material theme) writes its own search index,
site/search/search_index.json, with one entry per page and per section:
{"docs": [{"location": "install/#docker", "title": "...", "text": "<p>..."}]}.
This reads that file from the published build, so suggestions always match
the guides being served, and nothing is fetched or stored elsewhere.

Matching is a small keyword score, not a search engine: words from the
question are compared with each page's title and text, and the best few
pages are returned. A missing, unreadable or oversized index gives no
suggestions rather than an error.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from loguru import logger

from app.config import Settings
from app.help_site import current_release

INDEX_PATH = Path("search") / "search_index.json"
# The docs index is a few megabytes at most; anything far larger is not one.
MAX_INDEX_BYTES = 25 * 1024 * 1024
MAX_SUGGESTIONS = 3
MAX_QUERY_WORDS = 40
SNIPPET_CHARS = 160

TAG_RE = re.compile(r"<[^>]+>")
WORD_RE = re.compile(r"[a-z0-9][a-z0-9'+-]*[a-z0-9]|[a-z0-9]")
# Common words that say nothing about what a guide covers.
STOP_WORDS = frozenset("""
    a about after again all also am an and any are as at be because been before
    being but by can cannot could did do does doing done for from get gets got
    had has have having he her here hi him his how i if in into is it its just
    me more most my need needs no not now of off on once only or other our out
    over please same she should so some such than thank thanks that the their
    them then there these they this those through to too try trying under until
    up us very want was we were what when where which while who why will with
    would you your yours logbook help question issue problem hello
    """.split())


@dataclass(frozen=True)
class HelpPage:
    url: str
    title: str
    words: frozenset[str]
    title_words: frozenset[str]
    snippet: str


@dataclass(frozen=True)
class Suggestion:
    url: str
    title: str
    snippet: str


def words_of(text: str) -> list[str]:
    return [w for w in WORD_RE.findall(text.lower()) if len(w) > 2 and w not in STOP_WORDS]


def _plain(text: str) -> str:
    return " ".join(html.unescape(TAG_RE.sub(" ", text)).split())


def _snippet(text: str) -> str:
    if len(text) <= SNIPPET_CHARS:
        return text
    cut = text[:SNIPPET_CHARS].rsplit(" ", 1)[0]
    return cut + "…"


@dataclass
class _Draft:
    title: str = ""
    text: str = ""
    words: set[str] = field(default_factory=set)
    title_words: set[str] = field(default_factory=set)


def parse_index(raw: bytes) -> list[HelpPage]:
    """One HelpPage per guide page. Section entries ("page/#anchor") add
    their words to their page, so a match in any section finds the page."""
    data = json.loads(raw)
    docs = data.get("docs") if isinstance(data, dict) else None
    if not isinstance(docs, list):
        raise ValueError("no docs list")
    drafts: dict[str, _Draft] = {}
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        location, title, text = doc.get("location"), doc.get("title"), doc.get("text")
        if not isinstance(location, str) or not isinstance(title, str):
            continue
        # Only paths inside /help: no absolute, external or parent links.
        if location.startswith(("/", "http:", "https:", "//")) or ".." in location:
            continue
        page_url, _, anchor = location.partition("#")
        plain = _plain(text) if isinstance(text, str) else ""
        title = _plain(title)
        draft = drafts.setdefault(page_url, _Draft())
        draft.words.update(words_of(plain))
        draft.words.update(words_of(title))
        if not anchor:
            draft.title = title
            draft.text = plain
            draft.title_words.update(words_of(title))
    # The home page, and sections whose page has no entry, are not guides.
    return [
        HelpPage(
            url=url,
            title=d.title,
            words=frozenset(d.words),
            title_words=frozenset(d.title_words),
            snippet=_snippet(d.text),
        )
        for url, d in drafts.items()
        if url and d.title
    ]


@lru_cache(maxsize=2)
def _load(path: str, mtime_ns: int, size: int) -> tuple[HelpPage, ...]:
    # Keyed by the file's identity, so a new /help build is picked up.
    return tuple(parse_index(Path(path).read_bytes()))


def help_pages(settings: Settings) -> tuple[HelpPage, ...]:
    release = current_release(settings)
    if release is None:
        return ()
    path = release.site / INDEX_PATH
    try:
        stat = path.stat()
        if stat.st_size > MAX_INDEX_BYTES:
            logger.warning("help search index is {} bytes; not used", stat.st_size)
            return ()
        return _load(str(path), stat.st_mtime_ns, stat.st_size)
    except FileNotFoundError:
        return ()
    except (OSError, ValueError) as exc:
        logger.warning("help search index unreadable: {}", exc)
        return ()


def suggest(pages: tuple[HelpPage, ...] | list[HelpPage], query: str) -> list[Suggestion]:
    terms = list(dict.fromkeys(words_of(query)))[:MAX_QUERY_WORDS]
    if not terms:
        return []
    scored = []
    for page in pages:
        in_text = sum(1 for term in terms if term in page.words)
        if not in_text:
            continue
        in_title = sum(1 for term in terms if term in page.title_words)
        scored.append((in_title * 3 + in_text, page.title, page))
    # Two shared words at least, unless one is in the title: a single common
    # word in the body is noise.
    scored = [s for s in scored if s[0] >= 2]
    scored.sort(key=lambda s: (-s[0], s[1]))
    return [
        Suggestion(url=f"/help/{page.url}", title=page.title, snippet=page.snippet)
        for _, _, page in scored[:MAX_SUGGESTIONS]
    ]
