"""Link new YouTube uploads to The Logbook's videos in a /help build's clone.

The Logbook names every video it has made in video-production/, and
video-production/youtube-links.csv says which are on YouTube, and where. Its
own place_videos.py turns that list into the players on the Videos page and
in the guides. link_uploads() adds the uploads the list does not have yet to
the clone's copy, matched by title, and runs that script. The source
repository is never changed, and a row already in the list always wins.

An upload is left out when its owner has turned off playing it on other
websites, because its player would only show an error, and when its title
does not name exactly one video. Both are reported, for the admin page.
"""

from __future__ import annotations

import csv
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from loguru import logger

from app.help_theme.videos import LINKS_FILE, upload_id
from app.youtube import Upload

SCRIPT = Path("video-production") / "place_videos.py"
# Folder -> what place_videos.py adds to a video's id to name its file.
FOLDERS = {"guides": ".mp4", "overviews": ".mp4", "shorts": "-vertical.mp4"}
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_FILE_END_RE = re.compile(r"(?:-vertical|-horizontal)?(?:\.mp4)?$")
# Words that do not tell one series from another.
_PLAIN_WORDS = {"the", "and", "of", "s", "guide", "part", "ch", "chapter", "logbook"}


@dataclass(frozen=True)
class CatalogVideo:
    id: str
    file: str
    title: str
    series: str


@dataclass
class VideoReport:
    """What a build did with the uploads, by title."""

    added: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=1)


def _key(text: str) -> str:
    """A title as lower-case words, so quotes, dashes and case do not matter."""
    text = re.sub(r"['’]", "", unicodedata.normalize("NFKC", text))
    return " ".join(re.findall(r"\w+", text.casefold().replace("_", " ")))


def _series_words(text: str) -> set[str]:
    words = re.findall(r"[^\W\d_]+", unicodedata.normalize("NFKC", text).casefold())
    return set(words) - _PLAIN_WORDS


def catalog(repo: Path) -> list[CatalogVideo]:
    videos = []
    for folder, ending in FOLDERS.items():
        for path in sorted((repo / "video-production" / folder).glob("*/shots.json")):
            name = path.parent.name
            try:
                data = json.loads(path.read_text("utf-8"))
                title, series = str(data.get("title") or name), str(data.get("series") or "")
            except (OSError, ValueError, AttributeError):
                continue
            if _NAME_RE.match(name):
                videos.append(CatalogVideo(name, f"{name}{ending}", title, series))
    return videos


def match(title: str, videos: list[CatalogVideo]) -> CatalogVideo | None:
    """The one video an upload's title names, or None.

    "Stations and Apparatus | First-Time Setup, Part 4 of 6" is the video with
    that title; the rest decides only between videos that share a title. An
    upload may also still be called by its file name, "12 elections 06 results".
    """
    name, _, rest = title.partition(" | ")
    found = [v for v in videos if _key(v.title) in (_key(name), _key(title))]
    found = found or [v for v in videos if _key(v.id.replace("-", " ")) == _key(title)]
    if len(found) < 2:
        return found[0] if found else None
    words = _series_words(rest)
    scores = [len(words & _series_words(v.series)) for v in found]
    best = max(scores)
    if not best or scores.count(best) > 1:
        return None
    return found[scores.index(best)]


def new_rows(
    linked: list[tuple[str, str]], uploads: list[Upload], videos: list[CatalogVideo]
) -> tuple[list[tuple[str, str]], VideoReport]:
    """Rows to add to the list of links, given the (file, YouTube id) it has."""
    report = VideoReport()
    linked_names = {_FILE_END_RE.sub("", file) for file, _ in linked}
    linked_ids = {youtube for _, youtube in linked}
    candidates: dict[CatalogVideo, list[Upload]] = defaultdict(list)
    for upload in uploads:
        if upload.youtube_id in linked_ids:
            continue
        video = match(upload.title, videos)
        if video is None:
            report.unmatched.append(upload.title)
        elif video.id not in linked_names:
            candidates[video].append(upload)
    rows = []
    for video, found in sorted(candidates.items(), key=lambda item: item[0].file):
        playable = [upload for upload in found if upload.embeddable]
        if not playable:
            report.blocked.append(video.title)
            continue
        # Uploaded twice: the one put in a playlist, or else the newest.
        pick = max(playable, key=lambda u: (u.in_playlist, u.published_at, u.youtube_id))
        rows.append((video.file, pick.youtube_id))
        report.added.append(video.title)
    return rows, report


def _read_links(path: Path) -> list[tuple[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = [
            ((row.get("file") or "").strip(), upload_id(row.get("youtube") or ""))
            for row in csv.DictReader(handle)
        ]
    return [(file, youtube) for file, youtube in rows if file and youtube]


def link_uploads(
    repo: Path, uploads: list[Upload], place: Callable[[], object], undo: Callable[[], object]
) -> VideoReport | None:
    """Add the uploads to the clone. None if it has no list of videos to add to.

    place() runs the clone's place_videos.py and undo() puts the clone back as
    it was; a script that fails costs the new videos, never the build.
    """
    links = repo / LINKS_FILE
    if not uploads or not links.is_file() or not (repo / SCRIPT).is_file():
        return None
    try:
        rows, report = new_rows(_read_links(links), uploads, catalog(repo))
        if rows:
            text = links.read_text("utf-8")
            lines = "".join(f"{file},{youtube}\n" for file, youtube in rows)
            links.write_text(text + ("" if text.endswith("\n") else "\n") + lines, "utf-8")
            place()
    except (OSError, ValueError, csv.Error, RuntimeError) as exc:
        logger.error("help build: new videos could not be added: {}", exc)
        undo()
        return None
    logger.info(
        "help build: {} new videos added, {} cannot play here, {} not recognised",
        len(report.added),
        len(report.blocked),
        len(report.unmatched),
    )
    return report
