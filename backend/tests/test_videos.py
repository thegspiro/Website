"""The short videos on the home page and the list they come from."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import videos
from app.routes import public
from app.videos import COVERS_DIR, Video, home_videos, read_videos, youtube_id

ID = "abcDEF123_-"
MAX_COVER_BYTES = 200 * 1024


@pytest.fixture(autouse=True)
def _fresh_list():  # noqa: ANN202
    home_videos.cache_clear()
    yield
    home_videos.cache_clear()


def _write(folder: Path, text: str) -> Path:
    path = folder / "videos.toml"
    path.write_text(text, "utf-8")
    return path


def _entry(title: str = "One", youtube: str = ID, words: str = "Hello", more: str = "") -> str:
    return (
        f'[[video]]\ntitle = "{title}"\ndescription = "About {title}"\n'
        f'youtube = "{youtube}"\nwords = "{words}"\n{more}\n'
    )


def test_the_list_is_ready_to_publish() -> None:
    """Every video given an ID also has its words, and every cover named is
    there, upright-page sized and small enough to keep the page fast."""
    listed = read_videos()
    ids = [video.youtube_id for video in listed if video.youtube_id]
    assert len(ids) == len(set(ids)), "two videos have the same YouTube ID"
    for video in listed:
        if video.youtube_id:
            assert video.words, f"{video.title}: fill in the words shown on screen"
        if video.cover:
            cover = COVERS_DIR / video.cover
            assert cover.is_file(), f"{video.title}: {video.cover} is not in {COVERS_DIR}"
            assert cover.stat().st_size <= MAX_COVER_BYTES, f"{video.cover} is over 200 KB"


def test_the_list_keeps_to_the_wording_rules() -> None:
    text = " ".join(
        " ".join((video.title, video.description, *video.words)) for video in read_videos()
    ).lower()
    for phrase in ("hipaa", "incident report", "testimonial", "\u2014"):
        assert phrase not in text


@pytest.mark.parametrize(
    "value",
    [
        ID,
        f"  {ID} ",
        f"https://youtu.be/{ID}?si=x1",
        f"https://www.youtube.com/shorts/{ID}",
        f"https://youtube.com/shorts/{ID}?feature=share",
        f"https://www.youtube.com/watch?app=desktop&v={ID}&t=3s",
        f"https://m.youtube.com/watch?v={ID}",
    ],
)
def test_an_id_or_a_link_works(value: str) -> None:
    assert youtube_id(value) == ID


@pytest.mark.parametrize(
    "value",
    [
        "abc",
        ID + "x",
        f"https://example.com/watch?v={ID}",
        f"https://youtube.com.example.com/shorts/{ID}",
        f"https://www.youtube.com/shorts/{ID}x",
        '"><script>',
    ],
)
def test_anything_else_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="not a YouTube ID or link"):
        youtube_id(value)


@pytest.mark.parametrize(
    "text",
    [
        '[[video]]\ntitle = "No description"',
        _entry(more='titel = "x"'),
        _entry(more='cover = "../../secret.png"'),
        _entry(more="cover = 3"),
        "[[video]\n",
    ],
)
def test_a_mistake_in_the_list_is_an_error(tmp_path: Path, text: str) -> None:
    with pytest.raises(ValueError):
        read_videos(_write(tmp_path, text))


def test_a_mistake_never_takes_the_page_down(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    path = _write(tmp_path, "[[video]\n")
    monkeypatch.setattr(videos.read_videos, "__defaults__", (path,))
    assert home_videos() == ()


def test_only_finished_videos_are_shown_in_order(
    tmp_path: Path, monkeypatch
) -> None:  # noqa: ANN001
    path = _write(
        tmp_path,
        _entry("B")
        + _entry("No id", youtube="")
        + _entry("No words", words=" ")
        + _entry("A", youtube="zzzzzzzzzzz", more='cover = "not-there.webp"'),
    )
    monkeypatch.setattr(videos.read_videos, "__defaults__", (path,))
    shown = home_videos()
    assert [video.title for video in shown] == ["B", "A"]
    assert shown[1].cover == ""  # a missing picture falls back to the title


async def test_home_leaves_the_section_out_without_videos(  # noqa: ANN001
    client, monkeypatch
) -> None:
    monkeypatch.setattr(public, "home_videos", lambda: ())
    html = (await client.get("/")).text
    assert "shorts-list" not in html


async def test_home_shows_the_videos_without_calling_youtube(  # noqa: ANN001
    client, monkeypatch
) -> None:
    listed = (
        Video("What's <new>?", "First", ID, "one.webp", ("Line one", "Line <two>")),
        Video("Second", "Next", "zzzzzzzzzzz", "", ("Only line",)),
    )
    monkeypatch.setattr(public, "home_videos", lambda: listed)
    response = await client.get("/")
    section = re.search(r'<section class="band shorts".*?</section>', response.text, re.S).group(0)
    # Links do nothing until pressed; anything with a src or srcset loads.
    assert "<iframe" not in section
    assert re.findall(r'\bsrc(?:set)?="([^"]+)"', section) == ["/static/img/videos/one.webp"]
    assert f'href="https://www.youtube.com/watch?v={ID}"' in section
    assert section.index(ID) < section.index("zzzzzzzzzzz")
    # Escaped, named for screen readers, and with its words on the page.
    assert "<new>" not in section and "<two>" not in section
    assert "Play video: What&#39;s &lt;new&gt;?" in section
    assert "<p>Line one</p><p>Line &lt;two&gt;</p>" in section
