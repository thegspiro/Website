"""The short videos on the home page, listed in backend/content/videos.toml.

A video is shown once it has a YouTube ID and the words that appear in it.
The words are required because the videos have no narration: without them,
people who can't see the picture would get nothing.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from loguru import logger

from app.web import APP_DIR, CONTENT_DIR

VIDEOS_FILE = CONTENT_DIR / "videos.toml"
COVERS_DIR = APP_DIR / "static" / "img" / "videos"

_ID = r"[A-Za-z0-9_-]{11}"
ID_RE = re.compile(_ID)
# The links YouTube's own Share button and address bar give.
LINK_RE = re.compile(
    r"(?:https?://)?(?:(?:www|m)\.)?"
    r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:shorts/|embed/|watch\?(?:[^#\s]*&)?v=))"
    rf"({_ID})(?:[?&#/]\S*)?"
)
COVER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.(?:jpe?g|png|webp)")


@dataclass(frozen=True)
class Video:
    title: str
    description: str
    youtube_id: str
    cover: str
    words: tuple[str, ...]

    @property
    def is_shown(self) -> bool:
        return bool(self.youtube_id and self.words)


def youtube_id(value: str) -> str:
    """The ID in `value`, which is an ID, a YouTube link or empty."""
    value = value.strip()
    if not value or ID_RE.fullmatch(value):
        return value
    link = LINK_RE.fullmatch(value)
    if link is None:
        raise ValueError(f"not a YouTube ID or link: {value!r}")
    return link.group(1)


def read_videos(path: Path = VIDEOS_FILE) -> tuple[Video, ...]:
    """Every video in the list, shown or not. Raises ValueError on a mistake."""
    videos = []
    for number, entry in enumerate(tomllib.loads(path.read_text("utf-8")).get("video", []), 1):
        values = {}
        for name in ("title", "description", "youtube", "cover", "words"):
            value = entry.pop(name, "")
            if not isinstance(value, str):
                raise ValueError(f"video {number}: {name} has to be text in quotes")
            values[name] = value.strip()
        if entry:
            raise ValueError(f"video {number}: unknown setting {', '.join(entry)}")
        if not values["title"] or not values["description"]:
            raise ValueError(f"video {number}: title and description are required")
        if values["cover"] and not COVER_RE.fullmatch(values["cover"]):
            raise ValueError(f"video {number}: cover has to be a picture's file name")
        videos.append(
            Video(
                title=values["title"],
                description=values["description"],
                youtube_id=youtube_id(values["youtube"]),
                cover=values["cover"],
                words=tuple(line.strip() for line in values["words"].splitlines() if line.strip()),
            )
        )
    return tuple(videos)


@lru_cache(maxsize=1)
def home_videos() -> tuple[Video, ...]:
    """The videos to show, in order. A mistake in the list is logged and
    leaves the section out, so it can never take the home page down."""
    try:
        videos = read_videos()
    except (OSError, ValueError) as exc:
        logger.error("home page videos left out, {} can't be used: {}", VIDEOS_FILE.name, exc)
        return ()
    shown = []
    for video in videos:
        if video.youtube_id and not video.words:
            logger.warning("home page video left out, its words are missing: {}", video.title)
        if not video.is_shown:
            continue
        if video.cover and not (COVERS_DIR / video.cover).is_file():
            logger.warning("home page video has no cover, {} is missing", video.cover)
            video = replace(video, cover="")
        shown.append(video)
    return tuple(shown)
