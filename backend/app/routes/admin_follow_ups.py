"""Admin pages for follow-ups: set a date to get back to someone, tick it off,
and see everything that is open or has gone quiet."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import audit, check_csrf, require_admin, utcnow
from app.admin_nav import admin_nav
from app.config import Settings, get_settings
from app.db import get_session
from app.follow_ups import (
    MAX_NOTE,
    QUIET_DAYS,
    RENEWAL_DAYS,
    TARGETS,
    gone_quiet,
    open_follow_ups,
    parse_due,
    renewals,
    target_of,
)
from app.models import FollowUp
from app.routes.admin_customers import NO_STORE, Auth, _base_context, _form_dict
from app.web import render

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])

LIST_SIZE = 200


@router.get("/follow-ups", response_class=HTMLResponse)
async def follow_up_list(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    now = utcnow()
    return render(
        request,
        "admin/follow_ups.html",
        {
            **_base_context(auth),
            "open": await open_follow_ups(session, now, LIST_SIZE),
            "quiet": await gone_quiet(session, now, LIST_SIZE),
            "renewals": await renewals(session, now, LIST_SIZE),
            "quiet_days": QUIET_DAYS,
            "renewal_days": RENEWAL_DAYS,
        },
        headers=NO_STORE,
    )


@router.post("/follow-ups", response_class=HTMLResponse)
async def add_follow_up(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _form_dict(request)
    target = TARGETS.get(values.get("target", ""))
    raw_id = values.get("target_id", "")
    if target is None or not re.fullmatch(r"[0-9]{1,9}", raw_id):
        raise HTTPException(status_code=404)
    # Locked so it cannot be deleted, or become a ticket, before this is saved.
    item = (
        await session.execute(
            select(target.model).where(target.model.id == int(raw_id)).with_for_update()
        )
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404)
    if getattr(item, "ticket_id", None) is not None:
        await session.rollback()
        raise HTTPException(
            status_code=409, detail="This is a ticket now. Set the follow-up on its department."
        )
    errors: dict[str, str] = {}
    note = " ".join(values.get("note", "").split())
    if len(note) > MAX_NOTE:
        errors["note"] = f"Keep the note under {MAX_NOTE} characters"
    due_on = None
    try:
        due_on = parse_due(values.get("due_on", "").strip(), utcnow())
    except ValueError as exc:
        errors["due_on"] = str(exc)
    back = target.path(int(raw_id))
    if errors or due_on is None:
        return render(
            request,
            "admin/follow_up.html",
            {**_base_context(auth), "values": values, "errors": errors, "back": back},
            status_code=422,
            headers=NO_STORE,
        )
    session.add(
        FollowUp(**{target.link: int(raw_id)}, due_on=due_on, note=note, created_by=auth[1].id)
    )
    await audit(
        session, request, settings, "follow_up_set", auth[1].id, f"{target.name}:{raw_id}:{due_on}"
    )
    await session.commit()
    return RedirectResponse(f"{back}#follow-up", status_code=303)


@router.post("/follow-ups/{follow_up_id}/done")
async def finish_follow_up(
    follow_up_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    follow_up = (
        await session.execute(
            select(FollowUp)
            .where(FollowUp.id == follow_up_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if follow_up is None:
        raise HTTPException(status_code=404)
    target, item_id = target_of(follow_up)
    # Pressed twice, or done in another tab: the first time stands.
    if follow_up.done_at is None:
        follow_up.done_at = utcnow()
        await audit(
            session, request, settings, "follow_up_done", auth[1].id, f"{target.name}:{item_id}"
        )
        await session.commit()
    values = await _form_dict(request)
    if values.get("from") == "list":
        return RedirectResponse("/admin/follow-ups", status_code=303)
    return RedirectResponse(f"{target.path(item_id)}#follow-up", status_code=303)
