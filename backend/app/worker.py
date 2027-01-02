"""Background jobs: content refresh from GitHub, the /help build, the daily look
for new YouTube videos, email and ticket follow-up.

Run with `celery -A app.worker worker --beat --concurrency 1`. One process is
enough for this site; --beat in the same process keeps it to one container.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import TypeVar

import httpx
from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_ready
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.admin_auth import utcnow
from app.config import get_settings
from app.github_sync import SyncError, record_job, sync_content
from app.help_site import HelpBuildError, build_help, current_release
from app.mail import mail_enabled, reading_enabled, send_pending
from app.mailbox import READ_EVERY_SECONDS, read_mailbox
from app.ticket_followup import FollowUpRun, follow_up_tickets, followup_enabled
from app.youtube import YouTubeError, check_youtube
from app.youtube import due as youtube_due
from app.youtube import enabled as youtube_enabled

T = TypeVar("T")

_settings = get_settings()

VIDEOS_JOB = "youtube"  # its row in sync_state

celery_app = Celery("logbook_website", broker=_settings.redis_url)
celery_app.conf.update(
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
    broker_connection_retry_on_startup=True,
    timezone="UTC",
    beat_schedule={
        "sync-content": {
            "task": "app.worker.sync_content_task",
            "schedule": _settings.content_sync_minutes * 60,
        },
        "send-email": {
            "task": "app.worker.send_email_task",
            "schedule": 60,
        },
        "read-email": {
            "task": "app.worker.read_email_task",
            "schedule": READ_EVERY_SECONDS,
            # A run that waited behind a long job is dropped, not piled up.
            "options": {"expires": READ_EVERY_SECONDS},
        },
        "ticket-follow-up": {
            "task": "app.worker.ticket_followup_task",
            "schedule": 3600,
        },
        "build-help": {
            "task": "app.worker.build_help_task",
            "schedule": _settings.content_sync_minutes * 60,
        },
        # On the hour; app.youtube.due() lets one good check a day through, at
        # YOUTUBE_CHECK_HOUR, and retries one that failed.
        "check-videos": {
            "task": "app.worker.check_videos_task",
            "schedule": crontab(minute=0),
        },
    },
)


async def _with_session(job: Callable[[AsyncSession], Awaitable[T]]) -> T:
    # Each run gets its own engine: asyncio.run() makes a new event loop per
    # task, and pooled aiomysql connections cannot cross loops.
    engine = create_async_engine(_settings.database_url, pool_pre_ping=True)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            return await job(session)
    finally:
        await engine.dispose()


async def run_content_sync() -> str:
    async def job(session: AsyncSession) -> str:
        async with httpx.AsyncClient(timeout=30) as client:
            return await sync_content(_settings, session, client)

    return await _with_session(job)


async def run_help_build(force: bool = False) -> str | None:
    try:
        sha = await asyncio.to_thread(build_help, _settings, force=force)
    except (HelpBuildError, OSError) as exc:
        message = str(exc)
        logger.error("help build failed: {}", message)

        async def failed(session: AsyncSession) -> None:
            await record_job(session, "help", sha=None, error=message)

        await _with_session(failed)
        raise

    async def ok(session: AsyncSession) -> None:
        release = current_release(_settings)
        await record_job(session, "help", sha=release.sha if release else sha, error=None)

    await _with_session(ok)
    return sha


async def run_video_check() -> int:
    """Save the channel's list of videos. The next /help build uses it."""
    try:
        uploads = await asyncio.to_thread(check_youtube, _settings, datetime.now(UTC))
    except (YouTubeError, OSError) as exc:
        message = str(exc)
        logger.error("youtube check failed: {}", message)

        async def failed(session: AsyncSession) -> None:
            await record_job(session, VIDEOS_JOB, sha=None, error=message)

        await _with_session(failed)
        raise

    async def ok(session: AsyncSession) -> None:
        await record_job(session, VIDEOS_JOB, sha=None, error=None)

    await _with_session(ok)
    return len(uploads)


@celery_app.task(name="app.worker.check_videos_task")
def check_videos_task(force: bool = False) -> None:
    if not youtube_enabled(_settings):
        return
    if not force and not youtube_due(_settings, datetime.now(UTC)):
        return
    try:
        asyncio.run(run_video_check())
    except (YouTubeError, OSError):
        # Already logged and recorded; the next hour tries again.
        return
    build_help_task.delay()


@celery_app.task(name="app.worker.sync_content_task")
def sync_content_task() -> None:
    try:
        asyncio.run(run_content_sync())
    except SyncError:
        # Already logged and recorded; the next scheduled run tries again.
        return


@celery_app.task(name="app.worker.build_help_task")
def build_help_task() -> None:
    try:
        asyncio.run(run_help_build())
    except (HelpBuildError, OSError):
        return


async def run_send_email() -> tuple[int, int]:
    async def job(session: AsyncSession) -> tuple[int, int]:
        return await send_pending(session, _settings, utcnow())

    return await _with_session(job)


@celery_app.task(name="app.worker.send_email_task")
def send_email_task() -> None:
    if mail_enabled(_settings):
        asyncio.run(run_send_email())


async def run_read_email() -> int:
    async def job(session: AsyncSession) -> int:
        return await read_mailbox(session, _settings)

    return await _with_session(job)


@celery_app.task(name="app.worker.read_email_task")
def read_email_task() -> None:
    if reading_enabled(_settings):
        asyncio.run(run_read_email())


async def run_ticket_followup() -> FollowUpRun:
    async def job(session: AsyncSession) -> FollowUpRun:
        return await follow_up_tickets(session, _settings, utcnow())

    return await _with_session(job)


@celery_app.task(name="app.worker.ticket_followup_task")
def ticket_followup_task() -> None:
    if followup_enabled(_settings):
        asyncio.run(run_ticket_followup())


@worker_ready.connect
def _run_on_start(**_: object) -> None:
    # Beat waits a full interval before its first run; a fresh install should
    # not wait an hour for its content and /help.
    sync_content_task.delay()
    check_videos_task.delay()
    build_help_task.delay()
