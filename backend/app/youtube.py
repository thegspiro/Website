"""The list of videos on The Logbook's YouTube channel, kept for the /help build.

Once a day the worker asks the YouTube Data API for every video on the
channel and in its public playlists (playlists can hold unlisted videos that
the channel page does not show) and saves the list in HELP_DIR. The build
reads only that file (app.help_videos), so a YouTube outage never stops or
empties /help: the last good list stays in use.

Off until YOUTUBE_API_KEY is set. Only public information is read, so a plain
API key is enough and nobody signs in to YouTube.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from loguru import logger

from app.config import Settings

API_URL = "https://www.googleapis.com/youtube/v3"
UPLOADS_FILE = "youtube.json"
PAGE = 50  # the most the API returns, or takes, in one call
# Far above the channel's size; stops a repeating page token from looping.
MAX_PAGES = 200

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


class YouTubeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Upload:
    youtube_id: str
    title: str
    # False when the owner turned off playing it on other websites.
    embeddable: bool
    in_playlist: bool
    published_at: str


def enabled(settings: Settings) -> bool:
    return bool(settings.youtube_api_key)


def _get(
    client: httpx.Client, settings: Settings, resource: str, params: dict[str, str | int]
) -> dict[str, Any]:
    try:
        # In a header, so the key is never part of an address that gets logged.
        response = client.get(
            f"{API_URL}/{resource}",
            params=params,
            headers={"X-Goog-Api-Key": settings.youtube_api_key},
        )
    except httpx.HTTPError as exc:
        raise YouTubeError(f"YouTube request failed: {type(exc).__name__}") from exc
    try:
        data = response.json()
    except ValueError:
        data = None
    if response.status_code != 200:
        error = data.get("error") if isinstance(data, dict) else None
        reason = str(error.get("message", "")) if isinstance(error, dict) else ""
        raise YouTubeError(
            f"YouTube answered {response.status_code} for {resource}: {reason[:300]}".rstrip(": ")
        )
    if not isinstance(data, dict) or not isinstance(data.get("items", []), list):
        raise YouTubeError(f"YouTube returned an unexpected shape for {resource}")
    return data


def _items(
    client: httpx.Client, settings: Settings, resource: str, params: dict[str, str | int]
) -> Iterator[dict[str, Any]]:
    token = ""
    for _ in range(MAX_PAGES):
        page = {"pageToken": token} if token else {}
        data = _get(client, settings, resource, {**params, "maxResults": PAGE, **page})
        yield from data.get("items", [])
        token = data.get("nextPageToken") or ""
        if not token:
            return
    raise YouTubeError(f"YouTube returned more than {MAX_PAGES} pages for {resource}")


def fetch_uploads(settings: Settings, client: httpx.Client) -> list[Upload]:
    """Every public or unlisted video of the channel that YouTube will name."""
    channel = settings.youtube_channel_id
    try:
        found = _get(client, settings, "channels", {"part": "contentDetails", "id": channel})
        if not found.get("items"):
            raise YouTubeError(f"YouTube has no channel {channel}")
        uploads = found["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]

        def video_ids(playlist: str) -> list[str]:
            params: dict[str, str | int] = {"part": "contentDetails", "playlistId": playlist}
            return [
                item["contentDetails"]["videoId"]
                for item in _items(client, settings, "playlistItems", params)
            ]

        in_playlists: set[str] = set()
        for playlist in _items(client, settings, "playlists", {"part": "id", "channelId": channel}):
            in_playlists.update(video_ids(playlist["id"]))
        ids = list(dict.fromkeys([*video_ids(uploads), *sorted(in_playlists)]))
        ids = [i for i in ids if VIDEO_ID_RE.match(i)]

        out = []
        for start in range(0, len(ids), PAGE):
            params = {"part": "snippet,status", "id": ",".join(ids[start : start + PAGE])}
            for item in _get(client, settings, "videos", params).get("items", []):
                snippet, status = item["snippet"], item["status"]
                # A playlist can hold other channels' videos.
                if snippet["channelId"] != channel:
                    continue
                if status["privacyStatus"] not in ("public", "unlisted"):
                    continue
                if status["uploadStatus"] != "processed":
                    continue
                out.append(
                    Upload(
                        youtube_id=item["id"],
                        title=snippet["title"],
                        embeddable=bool(status["embeddable"]),
                        in_playlist=item["id"] in in_playlists,
                        published_at=snippet["publishedAt"],
                    )
                )
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise YouTubeError("YouTube returned an unexpected shape") from exc
    return sorted(out, key=lambda upload: upload.youtube_id)


# --- the saved list -------------------------------------------------------


def _file(settings: Settings) -> Path:
    return Path(settings.help_dir) / UPLOADS_FILE


def _load(settings: Settings) -> tuple[datetime, list[Upload]] | None:
    try:
        data = json.loads(_file(settings).read_text("utf-8"))
        if data["channel"] != settings.youtube_channel_id:
            return None
        checked = datetime.fromisoformat(data["checked_at"]).astimezone(UTC)
        return checked, [Upload(**row) for row in data["uploads"]]
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("youtube: the saved list cannot be read: {}", type(exc).__name__)
        return None


def saved_uploads(settings: Settings) -> list[Upload]:
    """The last good list; empty when the check is off or has not run yet."""
    loaded = _load(settings) if enabled(settings) else None
    return loaded[1] if loaded else []


def save_uploads(settings: Settings, uploads: list[Upload], now: datetime) -> None:
    path = _file(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "channel": settings.youtube_channel_id,
        "checked_at": now.astimezone(UTC).isoformat(),
        "uploads": [asdict(upload) for upload in uploads],
    }
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, path)


def fingerprint(uploads: list[Upload]) -> str:
    """Changes when the list does; empty for an empty list."""
    if not uploads:
        return ""
    rows = json.dumps(sorted(map(repr, uploads)))
    return hashlib.sha256(rows.encode("utf-8")).hexdigest()[:16]


def due(settings: Settings, now: datetime) -> bool:
    """Has today's check hour passed without a good check since?

    Asked every hour and when the worker starts, so a check that failed, or
    that the server was off for, is made up instead of waiting a day.
    """
    if not enabled(settings):
        return False
    loaded = _load(settings)
    if loaded is None:
        return True
    local = now.astimezone(ZoneInfo(settings.youtube_check_timezone))
    last_due = local.replace(hour=settings.youtube_check_hour, minute=0, second=0, microsecond=0)
    if last_due > local:
        last_due -= timedelta(days=1)
    return loaded[0] < last_due.astimezone(UTC)


def check_youtube(settings: Settings, now: datetime) -> list[Upload]:
    """Ask YouTube now and save the answer. Raises YouTubeError, changing nothing."""
    with httpx.Client(timeout=30) as client:
        uploads = fetch_uploads(settings, client)
    # A working channel never goes from videos to none; keep the good list.
    if not uploads and saved_uploads(settings):
        raise YouTubeError("YouTube listed no videos; keeping the last list")
    save_uploads(settings, uploads, now)
    blocked = sum(not upload.embeddable for upload in uploads)
    logger.info("youtube: {} videos, {} cannot play on other sites", len(uploads), blocked)
    return uploads
