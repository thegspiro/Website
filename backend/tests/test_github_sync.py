from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import get_sessionmaker
from app.github_sync import SyncError, fetch_content, render_content, sync_content
from app.models import ContentItem, Release, SyncState
from tests.github_fixtures import HEAD, handler
from tests.helpers import SHA_A, clear_help, make_release


def _client(**kwargs) -> httpx.AsyncClient:  # noqa: ANN003
    return httpx.AsyncClient(transport=httpx.MockTransport(handler(**kwargs)))


@pytest.fixture(autouse=True)
def _no_help(help_dir: Path):  # noqa: ANN202
    clear_help(help_dir)
    yield
    clear_help(help_dir)


async def test_fetch_and_render() -> None:
    settings = get_settings()
    async with _client() as client:
        fetched = await fetch_content(settings, client)
    assert fetched.head_sha == HEAD
    rendered = render_content(settings, fetched)

    features = rendered.items["features_summary"]["body_html"]
    assert "Modular Architecture" in features
    assert 'href="/help/docs/AUDIT/"' in features

    modules = rendered.items["modules"]["data"]["modules"]
    assert [m["title"] for m in modules] == [
        "Event Management",
        "Training & Certification Tracking",
    ]
    assert "<script" not in modules[0]["html"]
    assert "Dashboard" in rendered.items["modules"]["body_html"]

    install = rendered.items["install"]["body_html"]
    assert "Maintainer note" not in install
    assert "Unraid Quick Start" not in install
    assert "https://github.com/thegspiro/the-logbook/blob/main/unraid/unraid-setup.sh" in install

    faq = rendered.items["faq"]["body_html"]
    assert 'href="/help/docs/training/00-getting-started/#getting-help"' in faq

    assert [r["tag_name"] for r in rendered.releases] == ["v1.0.0"]
    assert "<strong>stable</strong>" in rendered.releases[0]["body_html"]
    assert rendered.items["repo_stats"]["data"]["stars"] == 12


async def test_links_to_unpublished_pages_go_to_github(help_dir: Path) -> None:
    make_release(help_dir, SHA_A, {"index.html": "x"})
    settings = get_settings()
    async with _client() as client:
        rendered = render_content(settings, await fetch_content(settings, client))
    assert (
        "https://github.com/thegspiro/the-logbook/blob/main/docs/AUDIT.md"
        in rendered.items["features_summary"]["body_html"]
    )


async def test_fetch_failure_raises() -> None:
    async with _client(fail="/releases") as client:
        with pytest.raises(SyncError):
            await fetch_content(get_settings(), client)


async def test_readme_without_features_section_is_an_error() -> None:
    settings = get_settings()
    async with _client(files={"README.md": "# Nothing here"}) as client:
        fetched = await fetch_content(settings, client)
    with pytest.raises(SyncError):
        render_content(settings, fetched)


@pytest.mark.integration
async def test_sync_stores_and_keeps_last_good_copy(db: None) -> None:
    settings = get_settings()
    async with get_sessionmaker()() as session, _client() as client:
        assert await sync_content(settings, session, client) == HEAD

    async with get_sessionmaker()() as session:
        keys = {i.key for i in (await session.execute(select(ContentItem))).scalars()}
        assert keys == {"features_summary", "modules", "install", "faq", "repo_stats"}
        assert len(list((await session.execute(select(Release))).scalars())) == 1

    async with get_sessionmaker()() as session, _client(fail="/contents/") as client:
        with pytest.raises(SyncError):
            await sync_content(settings, session, client)

    async with get_sessionmaker()() as session:
        faq = (
            await session.execute(select(ContentItem).where(ContentItem.key == "faq"))
        ).scalar_one()
        assert "Getting Help" in faq.body_html
        state = (
            await session.execute(select(SyncState).where(SyncState.job == "content"))
        ).scalar_one()
        assert state.last_sha == HEAD
        assert state.last_error and "503" in state.last_error
        assert state.last_success_at is not None


@pytest.mark.integration
async def test_sync_removes_deleted_releases(db: None) -> None:
    settings = get_settings()
    async with get_sessionmaker()() as session:
        session.add(
            Release(tag_name="v0.1", name="old", prerelease=False, html_url="", body_html="")
        )
        await session.commit()
    async with get_sessionmaker()() as session, _client() as client:
        await sync_content(settings, session, client)
    async with get_sessionmaker()() as session:
        tags = [r.tag_name for r in (await session.execute(select(Release))).scalars()]
    assert tags == ["v1.0.0"]
