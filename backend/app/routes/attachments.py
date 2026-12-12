"""Ticket attachment uploads and downloads.

Portal contacts add files to a message they just posted (one file per
request, right after the message is created); admins attach files with
their reply on the ticket page (see admin_customers.ticket_reply). Either
side downloads through a route that checks who may see the ticket.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from app.admin_auth import require_admin, utcnow
from app.attachments import (
    MAX_FILES_PER_MESSAGE,
    AttachmentError,
    download_response,
    remove_stored,
    storage_path,
    store_upload,
)
from app.config import Settings, get_settings
from app.db import get_session
from app.models import Ticket, TicketAttachment, TicketMessage
from app.portal_auth import (
    Customer,
    audit,
    portal_request,
    require_customer,
    require_customer_link,
    still_signed_in,
)
from app.ratelimit import get_redis, hit

# A contact can add files to their own message for this long after posting
# it; the portal uploads them straight after the message is sent.
UPLOAD_WINDOW = timedelta(minutes=30)
UPLOADS_PER_HOUR = 50

portal_router = APIRouter(prefix="/api/portal", dependencies=[Depends(portal_request)])
download_router = APIRouter()


@portal_router.post("/tickets/{ticket_id}/messages/{message_id}/attachments", status_code=201)
async def portal_upload(
    ticket_id: int,
    message_id: int,
    request: Request,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    if not await hit(get_redis(), f"upload:{customer.user.id}", UPLOADS_PER_HOUR, 3600):
        raise HTTPException(status_code=429, detail="Too many files. Try again in an hour.")
    # Parsed here, after sign-in is checked, rather than as a parameter. End
    # the sign-in read first so no database connection is held while a slow
    # client sends the file.
    await session.commit()
    form = await request.form(max_files=1, max_fields=1)
    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not upload.filename:
        raise HTTPException(status_code=422, detail="Choose a file to attach.")
    if not await still_signed_in(session, customer):
        await session.rollback()
        raise HTTPException(status_code=401, detail="Sign in to continue")
    message = (
        await session.execute(
            select(TicketMessage)
            .join(Ticket, Ticket.id == TicketMessage.ticket_id)
            .where(
                TicketMessage.id == message_id,
                TicketMessage.ticket_id == ticket_id,
                Ticket.department_id == customer.department.id,
            )
            .with_for_update(of=TicketMessage)
        )
    ).scalar_one_or_none()
    if message is None:
        raise HTTPException(status_code=404, detail="Message not found")
    if (
        message.author_type != "customer"
        or message.customer_user_id != customer.user.id
        or utcnow() - message.created_at > UPLOAD_WINDOW
    ):
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="Files can only be added to your own message right after you send it.",
        )
    count = (
        await session.execute(
            select(func.count())
            .select_from(TicketAttachment)
            .where(TicketAttachment.message_id == message.id)
        )
    ).scalar_one()
    if count >= MAX_FILES_PER_MESSAGE:
        await session.rollback()
        raise HTTPException(
            status_code=409, detail=f"A message can have up to {MAX_FILES_PER_MESSAGE} files."
        )
    try:
        stored = await store_upload(settings, upload)
    except AttachmentError as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row = TicketAttachment(
        ticket_id=ticket_id,
        message_id=message.id,
        storage_key=stored.key,
        filename=stored.filename,
        content_type=stored.content_type,
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
        created_at=utcnow(),
    )
    session.add(row)
    await audit(
        session, request, settings, "ticket_attachment", customer.user.id, f"ticket:{ticket_id}"
    )
    try:
        await session.commit()
    except BaseException:
        remove_stored(settings, [stored.key])
        raise
    logger.info("attachment {} stored for ticket {}", row.id, ticket_id)
    return {"id": row.id, "filename": row.filename, "size": row.size_bytes}


async def _download(
    session: AsyncSession, settings: Settings, attachment_id: int, department_id: int | None
) -> Response:
    query = select(TicketAttachment).where(TicketAttachment.id == attachment_id)
    if department_id is not None:
        query = query.join(Ticket, Ticket.id == TicketAttachment.ticket_id).where(
            Ticket.department_id == department_id
        )
    row = (await session.execute(query)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="File not found")
    if not storage_path(settings, row.storage_key).is_file():
        logger.warning("attachment {} is missing from the attachments volume", row.id)
        raise HTTPException(status_code=404, detail="File not found")
    return download_response(settings, row.storage_key, row.filename, row.content_type)


@download_router.get("/api/portal/attachments/{attachment_id}")
async def portal_download(
    attachment_id: int,
    customer: Customer = Depends(require_customer_link),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _download(session, settings, attachment_id, customer.department.id)


@download_router.get("/admin/attachments/{attachment_id}")
async def admin_download(
    attachment_id: int,
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _download(session, settings, attachment_id, None)
