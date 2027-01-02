"""The daily check of the YouTube channel, and adding its videos to /help."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app import help_site, worker, youtube
from app.config import Settings, get_settings
from app.help_site import build_help, current_release, video_report
from app.help_videos import CatalogVideo, VideoReport, catalog, link_uploads, match, new_rows
from app.youtube import Upload, YouTubeError
from tests.helpers import SHA_A, clear_help, make_release
from tests.test_help_site import BUILD_SH, _git

CHANNEL = "UCMNJacGMXHzFb0J211eKjAA"
NOON = datetime(2027, 1, 2, 17, 0, tzinfo=UTC)  # 12:00 in New York


def vid(n: int) -> str:
    return f"video{n:06d}"


def upload(n: int, title: str, **changes: object) -> Upload:
    values = {"embeddable": True, "in_playlist": False, "published_at": "2027-01-01T00:00:00Z"}
    return Upload(youtube_id=vid(n), title=title, **{**values, **changes})


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return get_settings().model_copy(
        update={"youtube_api_key": "test-key", "help_dir": str(tmp_path / "help")}
    )


class FakeYouTube:
    """Answers like the Data API, 50 to a page."""

    def __init__(self, videos: dict[str, dict], playlists: dict[str, list[str]]) -> None:
        self.videos = videos
        self.playlists = playlists
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        params = request.url.params
        resource = request.url.path.rsplit("/", 1)[1]
        if resource == "channels":
            related = {"relatedPlaylists": {"uploads": "UU"}}
            return httpx.Response(200, json={"items": [{"contentDetails": related}]})
        if resource == "videos":
            ids = params["id"].split(",")
            assert len(ids) <= 50
            return httpx.Response(
                200, json={"items": [self.videos[i] for i in ids if i in self.videos]}
            )
        if resource == "playlists":
            rows = [{"id": name} for name in self.playlists if name != "UU"]
        else:
            rows = [
                {"contentDetails": {"videoId": i}} for i in self.playlists[params["playlistId"]]
            ]
        start = int(params.get("pageToken", 0))
        data: dict = {"items": rows[start : start + 50]}
        if start + 50 < len(rows):
            data["nextPageToken"] = str(start + 50)
        return httpx.Response(200, json=data)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def video(n: int, title: str = "T", **changes: str | bool) -> dict:
    status = {"privacyStatus": "public", "uploadStatus": "processed", "embeddable": True}
    status.update({k: v for k, v in changes.items() if k != "channelId"})
    return {
        "id": vid(n),
        "snippet": {
            "title": title,
            "channelId": changes.get("channelId", CHANNEL),
            "publishedAt": "2027-01-01T00:00:00Z",
        },
        "status": status,
    }


def test_fetch_reads_every_page_and_the_playlists(settings: Settings) -> None:
    videos = {vid(n): video(n, f"Title {n}") for n in range(125)}
    fake = FakeYouTube(videos, {"UU": [vid(n) for n in range(120)], "P1": [vid(3), vid(124)]})
    found = {u.youtube_id: u for u in youtube.fetch_uploads(settings, fake.client())}
    # 124 is only in a playlist, the way an unlisted video is.
    assert set(found) == {vid(n) for n in [*range(120), 124]}
    assert found[vid(3)].in_playlist and found[vid(124)].in_playlist
    assert not found[vid(4)].in_playlist


def test_fetch_keeps_only_the_channels_own_watchable_videos(settings: Settings) -> None:
    videos = {
        vid(1): video(1, privacyStatus="unlisted", embeddable=False),
        vid(2): video(2, privacyStatus="private"),
        vid(3): video(3, uploadStatus="uploaded"),
        vid(4): video(4, channelId="UC" + "x" * 22),
    }
    fake = FakeYouTube(videos, {"UU": [vid(1), vid(2), vid(3)], "P1": [vid(4), "bad id"]})
    found = youtube.fetch_uploads(settings, fake.client())
    assert [(u.youtube_id, u.embeddable) for u in found] == [(vid(1), False)]


def test_the_key_goes_in_a_header_never_in_an_address(settings: Settings) -> None:
    fake = FakeYouTube({vid(1): video(1)}, {"UU": [vid(1)]})
    youtube.fetch_uploads(settings, fake.client())
    assert all(r.headers["X-Goog-Api-Key"] == "test-key" for r in fake.requests)
    assert not any("test-key" in str(r.url) for r in fake.requests)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (
            httpx.Response(400, json={"error": {"message": "API key not valid."}}),
            "YouTube answered 400 for channels: API key not valid.",
        ),
        (httpx.Response(503, text="<html>"), "YouTube answered 503 for channels"),
        (httpx.Response(200, text="<html>"), "unexpected shape"),
        (httpx.Response(200, json={"items": []}), "no channel"),
        (httpx.Response(200, json={"items": [{}]}), "unexpected shape"),
    ],
)
def test_a_bad_answer_is_one_clear_error(
    settings: Settings, response: httpx.Response, message: str
) -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda _: response))
    with pytest.raises(YouTubeError, match=message.replace(".", r"\.")):
        youtube.fetch_uploads(settings, client)


def test_a_repeating_page_token_ends(settings: Settings) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("channels"):
            related = {"relatedPlaylists": {"uploads": "UU"}}
            return httpx.Response(200, json={"items": [{"contentDetails": related}]})
        return httpx.Response(200, json={"items": [], "nextPageToken": "again"})

    with pytest.raises(YouTubeError, match="pages"):
        youtube.fetch_uploads(settings, httpx.Client(transport=httpx.MockTransport(answer)))


def test_a_failed_check_keeps_the_last_list(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = [upload(1, "Kept")]
    monkeypatch.setattr(youtube, "fetch_uploads", lambda *_: good)
    youtube.check_youtube(settings, NOON)
    assert youtube.saved_uploads(settings) == good

    def fail(*_: object) -> list[Upload]:
        raise YouTubeError("down")

    for broken in (fail, lambda *_: []):
        monkeypatch.setattr(youtube, "fetch_uploads", broken)
        with pytest.raises(YouTubeError):
            youtube.check_youtube(settings, NOON + timedelta(days=1))
        assert youtube.saved_uploads(settings) == good
    # Turned off, or pointed at another channel, the list is not used.
    assert youtube.saved_uploads(settings.model_copy(update={"youtube_api_key": ""})) == []
    other = settings.model_copy(update={"youtube_channel_id": "UC" + "x" * 22})
    assert youtube.saved_uploads(other) == []


def test_a_damaged_list_is_ignored_and_checked_again(settings: Settings) -> None:
    Path(settings.help_dir).mkdir()
    (Path(settings.help_dir) / youtube.UPLOADS_FILE).write_text('{"channel"')
    assert youtube.saved_uploads(settings) == []
    assert youtube.due(settings, NOON)


@pytest.mark.parametrize(
    ("checked", "now", "due"),
    [
        # Winter: 5 AM in New York is 10:00 UTC.
        ("2027-01-01T10:00:05", "2027-01-02T09:00:00", False),
        ("2027-01-01T10:00:05", "2027-01-02T10:00:00", True),
        ("2027-01-02T10:00:05", "2027-01-02T11:00:00", False),
        # Summer: it is 09:00 UTC.
        ("2027-07-01T09:00:05", "2027-07-02T08:00:00", False),
        ("2027-07-01T09:00:05", "2027-07-02T09:00:00", True),
        # The days the clocks change, 14 March and 7 November 2027.
        ("2027-03-13T10:00:05", "2027-03-14T09:00:00", True),
        ("2027-11-06T09:00:05", "2027-11-07T09:00:00", False),
        ("2027-11-06T09:00:05", "2027-11-07T10:00:00", True),
        # Off at 5 AM, started at noon.
        ("2027-01-01T10:00:05", "2027-01-02T17:00:00", True),
    ],
)
def test_due_once_a_day_at_five_in_new_york(
    settings: Settings, checked: str, now: str, due: bool
) -> None:
    youtube.save_uploads(settings, [], datetime.fromisoformat(checked).replace(tzinfo=UTC))
    assert youtube.due(settings, datetime.fromisoformat(now).replace(tzinfo=UTC)) is due


def test_due_at_once_when_new_and_never_when_off(settings: Settings) -> None:
    assert youtube.due(settings, NOON)
    assert not youtube.due(settings.model_copy(update={"youtube_api_key": ""}), NOON)


@pytest.mark.parametrize(
    "bad",
    [
        {"youtube_api_key": "two words"},
        {"youtube_check_timezone": "New York"},
        {"youtube_check_timezone": "../etc/passwd"},
        {"youtube_check_hour": 24},
        {"youtube_channel_id": "@TheLogbook-US"},
    ],
)
def test_settings_are_checked(bad: dict) -> None:
    with pytest.raises(ValidationError):
        Settings(**{**get_settings().model_dump(), **bad})


# --- the worker -----------------------------------------------------------


@pytest.fixture
def task(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> dict:
    calls: dict = {"checked": 0, "built": 0, "error": None}

    async def check() -> int:
        calls["checked"] += 1
        if calls["error"]:
            raise calls["error"]
        return 1

    monkeypatch.setattr(worker, "_settings", settings)
    monkeypatch.setattr(worker, "run_video_check", check)
    monkeypatch.setattr(
        worker.build_help_task, "delay", lambda: calls.update(built=calls["built"] + 1)
    )
    return calls


def test_task_checks_when_due_or_asked_then_builds(task: dict, settings: Settings) -> None:
    worker.check_videos_task()
    assert (task["checked"], task["built"]) == (1, 1)
    youtube.save_uploads(settings, [], datetime.now(UTC))
    worker.check_videos_task()
    assert (task["checked"], task["built"]) == (1, 1)
    worker.check_videos_task(force=True)
    assert (task["checked"], task["built"]) == (2, 2)


def test_task_survives_a_failure_and_does_nothing_when_off(
    task: dict, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    task["error"] = YouTubeError("down")
    worker.check_videos_task()
    assert (task["checked"], task["built"]) == (1, 0)
    monkeypatch.setattr(worker, "_settings", settings.model_copy(update={"youtube_api_key": ""}))
    worker.check_videos_task(force=True)
    assert (task["checked"], task["built"]) == (1, 0)


# --- matching -------------------------------------------------------------

STATIONS = CatalogVideo(
    "02-setup-04-stations", "02-setup-04-stations.mp4", "Stations and Apparatus", "First-Time Setup"
)
RESULTS = CatalogVideo(
    "12-elections-06-results", "12-elections-06-results.mp4", "Closing, Results", "Elections"
)
ROUTINE = "Your Weekly, Monthly and Yearly Routine"
HISTORIAN = CatalogVideo("18-h", "18-h.mp4", ROUTINE, "The Historian's Guide")
TREASURER = CatalogVideo("17-t", "17-t.mp4", ROUTINE, "Treasurer Guide")
EXCUSED = CatalogVideo(
    "8en", "8en-vertical.mp4", "Can't Make Training? Ask to Be Excused", "Quick Tips"
)
VIDEOS = [STATIONS, RESULTS, HISTORIAN, TREASURER, EXCUSED]


@pytest.mark.parametrize(
    ("title", "found"),
    [
        ("Stations and Apparatus | First-Time Setup, Part 4 of 6", STATIONS),
        ("Can’t Make Training? Ask to be excused | The Logbook", EXCUSED),
        ("12 elections 06 results", RESULTS),
        (f"{ROUTINE} | Historian Guide, Ch. 14 | The Logbook", HISTORIAN),
        (f"{ROUTINE} | Treasurer Guide, Ch. 14", TREASURER),
        # Two videos have this title and nothing says which.
        (f"{ROUTINE} | The Logbook", None),
        (ROUTINE, None),
        ("Stations", None),
        ("", None),
    ],
)
def test_match_by_title(title: str, found: CatalogVideo | None) -> None:
    assert match(title, VIDEOS) is found


def test_new_rows_respect_the_list_and_report_the_rest() -> None:
    uploads = [
        upload(1, "Closing, Results | Elections"),  # its video is linked already
        upload(2, "Stations and Apparatus"),
        upload(3, "Stations and Apparatus", in_playlist=True),
        upload(4, "Can't Make Training? Ask to Be Excused", embeddable=False),
        upload(5, "Station Tour"),
        upload(6, "Renamed since"),  # linked by hand under another title
    ]
    linked = [("12-elections-06-results", vid(9)), ("ad-30-seconds.mp4", vid(6))]
    rows, report = new_rows(linked, uploads, VIDEOS)
    assert rows == [("02-setup-04-stations.mp4", vid(3))]
    assert report.added == ["Stations and Apparatus"]
    assert report.blocked == ["Can't Make Training? Ask to Be Excused"]
    assert report.unmatched == ["Station Tour"]


def test_a_playable_copy_beats_a_blocked_one_in_a_playlist() -> None:
    uploads = [
        upload(1, "Stations and Apparatus", in_playlist=True, embeddable=False),
        upload(2, "Stations and Apparatus", published_at="2026-12-01T00:00:00Z"),
        upload(3, "Stations and Apparatus", published_at="2027-01-01T00:00:00Z"),
    ]
    rows, report = new_rows([], uploads, VIDEOS)
    assert rows == [("02-setup-04-stations.mp4", vid(3))] and not report.blocked


# --- in a build -----------------------------------------------------------

# Stands in for The Logbook's place_videos.py: it copies the list it is given.
PLACE = """import pathlib, sys
here = pathlib.Path(__file__).resolve().parent
text = (here / "youtube-links.csv").read_text()
if "FAIL" in (here / "mode").read_text():
    (here.parent / "docs-site" / "placed.txt").write_text("half")
    (here / "mode").write_text("half written")
    sys.exit(2)
(here.parent / "docs-site" / "placed.txt").write_text(text)
"""


def add_catalog(repo: Path, mode: str = "ok") -> None:
    folder = repo / "video-production"
    for kind, name, title in (
        ("guides", "01-a", "First"),
        ("guides", "02-b", "Second"),
        ("shorts", "8a-c", "Third"),
    ):
        (folder / kind / name).mkdir(parents=True)
        (folder / kind / name / "shots.json").write_text(json.dumps({"title": title}))
    (folder / "youtube-links.csv").write_text(f"file,youtube\n01-a.mp4,{vid(1)}")
    (folder / "place_videos.py").write_text(PLACE)
    (folder / "mode").write_text(mode)


@pytest.fixture
def source_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "source"
    (repo / "docs-site").mkdir(parents=True)
    (repo / "docs-site" / "build.sh").write_text(
        BUILD_SH
        + 'cp "$here/placed.txt" "$here/build/site/placed.txt" 2>/dev/null || true\n'
        + 'cp "$here/../video-production/mode" "$here/build/site/mode.txt"\n'
    )
    (repo / "docs-site" / "requirements.txt").write_text("# nothing to install\n")
    (repo / "docs-site" / "mkdocs.yml").write_text("site_name: Docs\n")
    add_catalog(repo)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.setattr(help_site, "_clone_url", lambda settings: str(repo))
    return repo


def test_catalog_names_each_kind_of_file(source_repo: Path) -> None:
    (source_repo / "video-production" / "guides" / "02-b" / "shots.json").write_text("{broken")
    assert [(v.file, v.title) for v in catalog(source_repo)] == [
        ("01-a.mp4", "First"),
        ("8a-c-vertical.mp4", "Third"),
    ]


def test_new_uploads_rebuild_help_once(source_repo: Path, settings: Settings) -> None:
    clear_help(Path(settings.help_dir))
    sha = build_help(settings)
    first = current_release(settings)
    assert first is not None and first.uploads == "" and video_report(settings) is None
    assert not (first.site / "placed.txt").exists()

    uploads = [upload(2, "Second | Guide"), upload(3, "Third | The Logbook"), upload(4, "Other")]
    youtube.save_uploads(settings, uploads, NOON)
    assert build_help(settings) == sha
    release = current_release(settings)
    assert release is not None and release.name != first.name
    assert (release.site / "placed.txt").read_text().splitlines() == [
        "file,youtube",
        f"01-a.mp4,{vid(1)}",
        f"02-b.mp4,{vid(2)}",
        f"8a-c-vertical.mp4,{vid(3)}",
    ]
    report = video_report(settings)
    assert report is not None and report.added == ["Second", "Third"]
    assert report.unmatched == ["Other"]

    youtube.save_uploads(settings, uploads, NOON + timedelta(days=1))
    assert build_help(settings) is None  # the same videos a day later

    # Turned off, the next build drops them.
    off = settings.model_copy(update={"youtube_api_key": ""})
    assert build_help(off) == sha
    release = current_release(off)
    assert release is not None and not (release.site / "placed.txt").exists()


def test_a_failing_script_costs_the_videos_not_the_build(
    source_repo: Path, settings: Settings
) -> None:
    (source_repo / "video-production" / "mode").write_text("FAIL")
    _git(source_repo, "commit", "-q", "-am", "fail")
    youtube.save_uploads(settings, [upload(2, "Second")], NOON)
    assert build_help(settings) is not None
    release = current_release(settings)
    assert release is not None and video_report(settings) is None
    # What the script had changed before it failed was put back.
    assert (release.site / "mode.txt").read_text() == "FAIL"


def test_the_list_gains_rows_after_a_last_line_without_an_end(source_repo: Path) -> None:
    def place() -> None:
        subprocess.run(
            [sys.executable, "video-production/place_videos.py"], cwd=source_repo, check=True
        )

    report = link_uploads(source_repo, [upload(2, "Second")], place, lambda: None)
    assert report is not None
    assert (
        (source_repo / "docs-site" / "placed.txt")
        .read_text()
        .endswith(f"01-a.mp4,{vid(1)}\n02-b.mp4,{vid(2)}\n")
    )


# --- the admin page -------------------------------------------------------


async def test_a_check_is_recorded_for_the_admin_page(
    db: None, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import select

    from app.db import get_sessionmaker
    from app.models import SyncState

    async def state() -> SyncState:
        async with get_sessionmaker()() as session:
            query = select(SyncState).where(SyncState.job == worker.VIDEOS_JOB)
            return (await session.execute(query)).scalar_one()

    def fail(*_: object) -> list[Upload]:
        raise YouTubeError("YouTube answered 403")

    monkeypatch.setattr(worker, "_settings", settings)
    monkeypatch.setattr(youtube, "fetch_uploads", lambda *_: [upload(1, "One")])
    assert await worker.run_video_check() == 1
    good = await state()
    assert good.last_success_at is not None and good.last_error is None
    monkeypatch.setattr(youtube, "fetch_uploads", fail)
    with pytest.raises(YouTubeError):
        await worker.run_video_check()
    assert (await state()).last_error == "YouTube answered 403"


@pytest.mark.parametrize("key", ["test-key", ""])
async def test_dashboard_lists_the_videos_left_out(
    client: httpx.AsyncClient,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    key: str,
) -> None:
    from app.main import app
    from app.models import SyncState
    from app.routes import admin
    from tests.test_next_up import _add, _admin

    await _admin(client)
    await _add(SyncState(job=worker.VIDEOS_JOB, last_error="YouTube answered 403"))
    root = Path(settings.help_dir)
    release = make_release(root, SHA_A, {"index.html": "x"})
    report = VideoReport(added=["One"], blocked=["Two"], unmatched=["<b>Three</b>"])
    (release / "videos.json").write_text(report.to_json())
    sent: list[tuple] = []
    monkeypatch.setattr(
        admin.celery_app, "send_task", lambda name, kwargs=None: sent.append((name, kwargs))
    )
    on = settings.model_copy(update={"youtube_api_key": key})
    app.dependency_overrides[get_settings] = lambda: on
    try:
        html = (await client.get("/admin")).text
        token = re.search(r'name="csrf_token" value="([^"]+)"', html)
        assert token is not None
        await client.post("/admin/sync", data={"csrf_token": token.group(1)})
    finally:
        del app.dependency_overrides[get_settings]
    for text in (
        "1 added to Help",
        "<li>Two</li>",
        "<li>&lt;b&gt;Three&lt;/b&gt;</li>",
        "YouTube answered 403",
    ):
        assert (text in html) is bool(key)
    assert ("app.worker.check_videos_task", {"force": True}) in sent
