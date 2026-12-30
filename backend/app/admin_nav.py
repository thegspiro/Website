"""Counts shown beside the admin sidebar's links.

A router dependency on every admin router: it runs before the route, and only
for a GET that carries a valid, fully signed-in admin session, so sign-in
pages, form posts and made-up cookies cost at most one indexed session lookup.
The counts are only shown by pages that render for a signed-in admin (the
sidebar needs `user`).
"""

from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import cookie_name, load_session, utcnow
from app.config import Settings, get_settings
from app.db import get_session
from app.follow_ups import due_clause
from app.models import ContactMessage, FollowUp, QuoteRequest, Ticket


async def admin_nav(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> None:
    if request.method != "GET" or cookie_name(settings) not in request.cookies:
        return
    if await load_session(session, request, settings, "full") is None:
        return

    async def count(stmt) -> int:  # noqa: ANN001
        return int((await session.execute(stmt)).scalar_one())

    new_requests = await count(
        select(func.count()).select_from(QuoteRequest).where(QuoteRequest.status == "new")
    ) + await count(
        select(func.count()).select_from(ContactMessage).where(ContactMessage.status == "new")
    )
    waiting = await count(
        select(func.count()).select_from(Ticket).where(Ticket.status.in_(("new", "waiting_on_us")))
    )
    follow_ups = await count(select(func.count()).select_from(FollowUp).where(due_clause(utcnow())))
    request.state.admin_nav = {
        "requests": new_requests,
        "tickets": waiting,
        "follow_ups": follow_ups,
    }
