"""Stylesheets, scripts and icons are asked for by an address that changes with
them, so a browser never draws a new page with the last version's files."""

import re
from pathlib import Path

import pytest

from app.assets import STATIC_DIR, STATIC_URL, asset, static_version
from app.config import get_settings

TEMPLATES = STATIC_DIR.parent / "templates"


def test_the_version_follows_every_file(tmp_path: Path) -> None:
    (tmp_path / "css").mkdir()
    (tmp_path / "css" / "a.css").write_text("a")
    first = static_version(tmp_path)
    assert re.fullmatch(r"[0-9a-f]{12}", first)
    assert static_version(tmp_path) == first
    (tmp_path / "css" / "a.css").write_text("b")
    changed = static_version(tmp_path)
    (tmp_path / "css" / "a.css").rename(tmp_path / "css" / "b.css")
    assert len({first, changed, static_version(tmp_path)}) == 3


@pytest.mark.integration
async def test_any_version_and_none_get_the_current_file(client) -> None:  # noqa: ANN001
    want = (STATIC_DIR / "css" / "tokens.css").read_bytes()
    for address in (
        asset("css/tokens.css"),
        "/static/v-000000000000/css/tokens.css",
        "/static/css/tokens.css",
    ):
        response = await client.get(address)
        assert response.status_code == 200, address
        assert response.content == want, address


@pytest.mark.integration
@pytest.mark.parametrize(
    "address",
    [
        "/static/v-000000000000/css/none.css",
        "/static/v-1/css/tokens.css",
        "/static/v-000000000000/%2e%2e/main.py",
        "/static/v-000000000000/v-000000000000/css/tokens.css",
        "/static/v-000000000000//etc/passwd",
    ],
)
async def test_a_version_opens_nothing_else(client, address: str) -> None:  # noqa: ANN001
    assert (await client.get(address)).status_code == 404


@pytest.mark.integration
async def test_what_a_stylesheet_imports_has_the_version_too(client) -> None:  # noqa: ANN001
    """Imports are relative, so they stay in the version's folder."""
    seen, todo = set(), ["public.css", "site.css"]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        css = (await client.get(asset(f"css/{name}"))).text
        found = re.findall(r'@import url\("([^"]+)"\)', css)
        assert all(re.fullmatch(r"[a-z-]+\.css", f) for f in found), found
        assert "/static/" not in re.sub(r"/\*.*?\*/", "", css, flags=re.S), name
        todo += found
    assert {"tokens.css", "chrome.css", "station.css"} <= seen


def test_no_page_links_a_stylesheet_or_script_without_a_version() -> None:
    for path in TEMPLATES.rglob("*.html"):
        assert not re.findall(r'"/static/(?:css|js|fonts)/', path.read_text("utf-8")), path


@pytest.mark.integration
async def test_the_portal_page_uses_the_version(
    client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: ANN001
) -> None:
    source = Path(__file__).resolve().parents[2] / "frontend" / "index.html"
    (tmp_path / "index.html").write_text(source.read_text("utf-8"))
    monkeypatch.setattr(get_settings(), "portal_dir", str(tmp_path))
    response = await client.get("/portal/")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["content-type"].startswith("text/html")
    assert f'href="{STATIC_URL}/css/tokens.css"' in response.text
    assert not re.findall(r'="/static/(?!v-)', response.text)


@pytest.mark.integration
async def test_the_phone_picture_takes_no_room_beside_the_text(client) -> None:  # noqa: ANN001
    """<source> is a grid cell in .module-panel unless it is hidden, which put
    the picture below the text on wide screens."""
    css = (await client.get(asset("css/public.css"))).text
    assert ".crop-picture { display: contents; }" in css
    assert ".crop-picture source { display: none; }" in css
