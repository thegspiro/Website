"""Break The Logbook's one long Videos page into playlist pages.

The Logbook keeps every published video on one page,
docs-site/content/videos.md: a "## Playlist" heading, then a line for each
video ("!youtube ID Title", or "!youtube-short ID Title" for a vertical one).
split_videos() rewrites that page in the build's clone, before MkDocs runs:

- videos.md (/help/videos/) becomes a page of cards, one for each playlist.
  Its headings are unchanged, so links to a section of the old page still land
  on that playlist's card.
- videos/<playlist>.md holds that playlist's players, each under its title.
  A playlist longer than PAGE_SIZE continues on further pages.
- The Videos tab lists the pages.

Playlists, and the videos in each, are shown in chapter order. The page
itself lists playlists by name; the chapter is the number that starts a
video's file name in the list of uploads, video-production/youtube-links.csv
("12-elections-03-voters.mp4" is chapter 12). Videos missing from that list
go last.

The player lines are copied as they are, for the docs-site's own hook to
turn into players. A page in a layout this does not recognise is left alone,
so a change to it upstream shows the long page again and loses no video.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path

PAGE_SIZE = 24
# Titles listed on a playlist's card before "and N more".
CARD_TITLES = 4
OVERVIEW_TAB = "All playlists"

LINKS_FILE = Path("video-production") / "youtube-links.csv"

_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_HEADING_RE = re.compile(r"^##\s+(\S.*?)\s*$")
_VIDEO_RE = re.compile(r"^!youtube(-short)?\s+([A-Za-z0-9_-]{11})\s+(\S.*?)\s*$")
_CHAPTER_RE = re.compile(r"^\s*(\d+)")
# A bare video id or a common YouTube address, as The Logbook's own
# place_videos.py reads them.
_UPLOAD_RE = re.compile(
    r"(?:^|[?&]v=|youtu\.be/|/(?:shorts|embed|live)/)([A-Za-z0-9_-]{11})(?=$|[?&#/])"
)
_NAV_RE = re.compile(r"^(\s*)-\s*([^:\n]+?)\s*:\s*videos\.md[ \t]*$", re.MULTILINE)


@dataclass(frozen=True)
class Video:
    youtube_id: str
    title: str
    short: bool
    line: str

    @property
    def anchor(self) -> str:
        return f"v-{self.youtube_id}"


@dataclass(frozen=True)
class Page:
    path: str  # under docs-site/content/
    title: str
    videos: tuple[Video, ...]


@dataclass(frozen=True)
class Playlist:
    name: str
    pages: tuple[Page, ...]

    @property
    def videos(self) -> list[Video]:
        return [video for page in self.pages for video in page.videos]


def upload_id(value: str) -> str:
    """The YouTube id in a row of the list of uploads, or ""."""
    found = _UPLOAD_RE.search(value.strip())
    return found.group(1) if found else ""


def _text(value: str) -> str:
    """Plain text as Markdown that shows exactly that text."""
    return re.sub(r"[^\w\s,.'’?-]", lambda m: f"&#{ord(m.group())};", value)


def chapters(source_repo: Path) -> dict[str, int]:
    """YouTube id -> chapter, from the list of uploads. Empty without one."""
    path = source_repo / LINKS_FILE
    if not path.is_file():
        return {}
    found = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            chapter = _CHAPTER_RE.match(row.get("file") or "")
            upload = upload_id(row.get("youtube") or "")
            if chapter and upload:
                found[upload] = int(chapter.group(1))
    return found


def _slug(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower().replace("'", "")).strip("-") or "playlist"
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    taken.add(slug)
    return slug


def parse(text: str, chapter_of: dict[str, int] | None = None) -> list[Playlist] | None:
    """The page's playlists, or None if it holds anything else.

    Playlists go by their first chapter, and the videos in each by chapter;
    ties, and videos of no known chapter, keep the page's order.
    """
    groups: list[tuple[str, list[Video]]] = []
    for line in _COMMENT_RE.sub("", text).splitlines():
        heading, video = _HEADING_RE.match(line), _VIDEO_RE.match(line)
        if heading:
            groups.append((heading.group(1), []))
        elif video and groups:
            groups[-1][1].append(
                Video(video.group(2), video.group(3), bool(video.group(1)), line.strip())
            )
        elif line.strip() and (groups or line.startswith("!youtube")):
            return None

    def chapter(video: Video) -> float:
        return (chapter_of or {}).get(video.youtube_id, float("inf"))

    for _, videos in groups:
        videos.sort(key=chapter)
    groups.sort(key=lambda group: min(map(chapter, group[1]), default=float("inf")))

    playlists = []
    taken: set[str] = set()
    for name, videos in groups:
        if not videos:
            return None
        pages = []
        for start in range(0, len(videos), PAGE_SIZE):
            title = f"{name}, page {start // PAGE_SIZE + 1}" if start else name
            pages.append(
                Page(
                    f"videos/{_slug(title, taken)}.md",
                    title,
                    tuple(videos[start : start + PAGE_SIZE]),
                )
            )
        playlists.append(Playlist(name, tuple(pages)))
    return playlists or None


# The titles are on the page itself, so the outline beside it gives its room
# to the cards and players.
_FRONT_MATTER = "---\nhide:\n  - toc\n---"


def overview(playlists: list[Playlist]) -> str:
    out = [
        _FRONT_MATTER,
        "# Videos",
        "Short walkthroughs of The Logbook, grouped into playlists. Pick the one for "
        "your role or the job in front of you. Prefer to read? The "
        "[training guides](../../docs/training/README.md) cover the same tasks step by step.",
        '<div class="lb-playlists" markdown>',
    ]
    for playlist in playlists:
        videos = playlist.videos
        count = "1 video" if len(videos) == 1 else f"{len(videos)} videos"
        out += [
            '<div class="lb-playlist" markdown>',
            f"## [{_text(playlist.name)}]({playlist.pages[0].path})",
            f"{count}\n{{ .lb-playlist__count }}",
        ]
        shown = playlist.pages[0].videos[:CARD_TITLES]
        out.append(
            "\n".join(f"- [{_text(v.title)}]({playlist.pages[0].path}#{v.anchor})" for v in shown)
        )
        if len(videos) > len(shown):
            out.append(f"[and {len(videos) - len(shown)} more]({playlist.pages[0].path})")
        if len(playlist.pages) > 1:
            links = " ".join(
                f"[{number}]({page.path})" for number, page in enumerate(playlist.pages, start=1)
            )
            out.append(f"Pages: {links}")
        out.append("</div>")
    out.append("</div>")
    return "\n\n".join(out) + "\n"


def playlist_page(page: Page) -> str:
    out = [_FRONT_MATTER, f"# {_text(page.title)}", "[All playlists](../videos.md)"]
    out.append('<div class="lb-videos" markdown>')
    for video in page.videos:
        css = "lb-video lb-video--short" if video.short else "lb-video"
        out += [
            f'<div class="{css}" markdown>',
            f"## {_text(video.title)} {{ #{video.anchor} }}",
            video.line,
            "</div>",
        ]
    out.append("</div>")
    return "\n\n".join(out) + "\n"


def split_videos(docs_site: Path) -> bool:
    """Split the clone's Videos page. False if it was left as it is."""
    source = docs_site / "content" / "videos.md"
    nav = docs_site / "nav" / "root.nav.yml"
    folder = docs_site / "content" / "videos"
    if not source.is_file() or not nav.is_file() or folder.exists():
        return False
    playlists = parse(source.read_text("utf-8"), chapters(docs_site.parent))
    nav_text = nav.read_text("utf-8")
    entry = _NAV_RE.search(nav_text)
    if playlists is None or entry is None:
        return False

    pages = [page for playlist in playlists for page in playlist.pages]
    folder.mkdir()
    for page in pages:
        (docs_site / "content" / page.path).write_text(playlist_page(page), "utf-8")
    source.write_text(overview(playlists), "utf-8")

    indent, tab = entry.groups()
    lines = [f"{indent}- {tab}:", f"{indent}    - {OVERVIEW_TAB}: videos.md"]
    lines += [f"{indent}    - {page.path}" for page in pages]
    nav.write_text(nav_text[: entry.start()] + "\n".join(lines) + nav_text[entry.end() :], "utf-8")
    return True
