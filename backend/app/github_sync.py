"""Refresh the public site's content from The Logbook's GitHub repository.

Everything is fetched first and written in one transaction afterwards, so a
GitHub outage or rate limit leaves the last good copy of every page in place.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.help_site import current_release, help_page_exists
from app.markdown import plain_heading, render_markdown, section, split_sections
from app.models import ContentItem, Release, SyncState

README = "README.md"
INSTALL = "unraid/QUICK-START.md"
FAQ = "docs-site/content/faq.md"
SOURCE_FILES = (README, INSTALL, FAQ)
MAX_RELEASES = 20


class SyncError(RuntimeError):
    pass


@dataclass
class FetchedContent:
    head_sha: str
    files: dict[str, str]
    repo: dict[str, Any]
    releases: list[dict[str, Any]]


@dataclass
class RenderedContent:
    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    releases: list[dict[str, Any]] = field(default_factory=list)


def _headers(settings: Settings, accept: str) -> dict[str, str]:
    headers = {
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "logbook-website-content-sync",
    }
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return headers


async def fetch_content(settings: Settings, client: httpx.AsyncClient) -> FetchedContent:
    base = f"{settings.github_api_url.rstrip('/')}/repos/{settings.source_repo}"
    json_accept = "application/vnd.github+json"

    async def get(url: str, accept: str, params: dict[str, Any] | None = None) -> httpx.Response:
        try:
            response = await client.get(url, headers=_headers(settings, accept), params=params)
        except httpx.HTTPError as exc:
            raise SyncError(f"GitHub request failed: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise SyncError(f"GitHub answered {response.status_code} for {url}")
        return response

    head = (
        await get(f"{base}/commits/{settings.source_branch}", "application/vnd.github.sha")
    ).text
    head = head.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        raise SyncError("GitHub returned an unexpected commit id")

    files: dict[str, str] = {}
    for path in SOURCE_FILES:
        response = await get(
            f"{base}/contents/{path}", "application/vnd.github.raw+json", {"ref": head}
        )
        files[path] = response.text

    repo = (await get(base, json_accept)).json()
    releases = (await get(f"{base}/releases", json_accept, {"per_page": MAX_RELEASES})).json()
    if not isinstance(repo, dict) or not isinstance(releases, list):
        raise SyncError("GitHub returned an unexpected shape")
    return FetchedContent(head_sha=head, files=files, repo=repo, releases=releases)


def _strip_title(text: str) -> str:
    """Drop a leading '# Title' and the maintainer note blockquote after it.

    The site's templates supply their own page titles.
    """
    lines = text.splitlines()
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and lines[i].startswith("# "):
        i += 1
        while i < len(lines) and not lines[i].strip():
            i += 1
        while i < len(lines) and lines[i].startswith(">"):
            i += 1
    return "\n".join(lines[i:]).strip()


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC).replace(tzinfo=None)


def render_content(settings: Settings, fetched: FetchedContent) -> RenderedContent:
    release = current_release(settings)

    def render(text: str, path: str) -> str:
        return render_markdown(
            text,
            path,
            settings.source_repo,
            settings.source_branch,
            help_exists=lambda url: help_page_exists(release, url),
        )

    out = RenderedContent()
    readme = fetched.files[README]

    features = section(readme, "Features")
    if features is None:
        raise SyncError("README has no '## Features' section")
    out.items["features_summary"] = {
        "source_path": README,
        "title": "Features",
        "body_html": render(features, README),
    }

    modules_text = section(readme, "Modules")
    if modules_text is None:
        raise SyncError("README has no '## Modules' section")
    modules = [
        {"title": plain_heading(title), "html": render(body, README)}
        for title, body in split_sections(modules_text, 3)
    ]
    core = section(readme, "Core Modules") or ""
    out.items["modules"] = {
        "source_path": README,
        "title": "Modules",
        "body_html": render(core, README),
        "data": {"modules": modules},
    }

    out.items["install"] = {
        "source_path": INSTALL,
        "title": "Install on Unraid",
        "body_html": render(_strip_title(fetched.files[INSTALL]), INSTALL),
    }
    out.items["faq"] = {
        "source_path": FAQ,
        "title": "Frequently asked questions",
        "body_html": render(_strip_title(fetched.files[FAQ]), FAQ),
    }

    repo = fetched.repo
    out.items["repo_stats"] = {
        "source_path": "",
        "title": "Repository",
        "body_html": "",
        "data": {
            "stars": int(repo.get("stargazers_count") or 0),
            "forks": int(repo.get("forks_count") or 0),
            "open_issues": int(repo.get("open_issues_count") or 0),
            "pushed_at": repo.get("pushed_at") or "",
            "html_url": str(repo.get("html_url") or f"https://github.com/{settings.source_repo}"),
            "license": ((repo.get("license") or {}).get("spdx_id") or ""),
        },
    }

    for rel in fetched.releases[:MAX_RELEASES]:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        tag = str(rel.get("tag_name") or "")[:128]
        if not tag:
            continue
        html_url = str(rel.get("html_url") or "")
        if not html_url.startswith("https://github.com/"):
            html_url = f"https://github.com/{settings.source_repo}/releases"
        out.releases.append(
            {
                "tag_name": tag,
                "name": str(rel.get("name") or tag)[:255],
                "published_at": _parse_time(rel.get("published_at")),
                "prerelease": bool(rel.get("prerelease")),
                "html_url": html_url[:512],
                "body_html": render(str(rel.get("body") or ""), "CHANGELOG.md"),
            }
        )
    return out


async def _record(session: AsyncSession, job: str, *, sha: str | None, error: str | None) -> None:
    state = (
        await session.execute(select(SyncState).where(SyncState.job == job))
    ).scalar_one_or_none()
    if state is None:
        state = SyncState(job=job)
        session.add(state)
    now = datetime.now(UTC).replace(tzinfo=None)
    state.last_attempt_at = now
    if error is None:
        state.last_success_at = now
        state.last_sha = sha
        state.last_error = None
    else:
        state.last_error = error[:4000]


async def record_job(
    session: AsyncSession, job: str, *, sha: str | None, error: str | None
) -> None:
    await _record(session, job, sha=sha, error=error)
    await session.commit()


async def store_content(session: AsyncSession, sha: str, rendered: RenderedContent) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    existing = {item.key: item for item in (await session.execute(select(ContentItem))).scalars()}
    for key, values in rendered.items.items():
        item = existing.get(key) or ContentItem(key=key)
        item.source_path = values["source_path"]
        item.source_sha = sha
        item.title = values["title"]
        item.body_html = values["body_html"]
        item.data = values.get("data")
        item.fetched_at = now
        session.add(item)

    known = {rel.tag_name: rel for rel in (await session.execute(select(Release))).scalars()}
    keep = {values["tag_name"] for values in rendered.releases}
    for values in rendered.releases:
        rel = known.get(values["tag_name"]) or Release(tag_name=values["tag_name"])
        rel.name = values["name"]
        rel.published_at = values["published_at"]
        rel.prerelease = values["prerelease"]
        rel.html_url = values["html_url"]
        rel.body_html = values["body_html"]
        session.add(rel)
    # A release deleted on GitHub disappears here too.
    for tag, rel in known.items():
        if tag not in keep:
            await session.delete(rel)
    await _record(session, "content", sha=sha, error=None)
    await session.commit()


async def sync_content(settings: Settings, session: AsyncSession, client: httpx.AsyncClient) -> str:
    try:
        fetched = await fetch_content(settings, client)
        rendered = render_content(settings, fetched)
    except SyncError as exc:
        logger.warning("content sync failed: {}", exc)
        await session.rollback()
        await record_job(session, "content", sha=None, error=str(exc))
        raise
    await store_content(session, fetched.head_sha, rendered)
    logger.info(
        "content sync stored {} items and {} releases at {}",
        len(rendered.items),
        len(rendered.releases),
        fetched.head_sha[:12],
    )
    return fetched.head_sha
