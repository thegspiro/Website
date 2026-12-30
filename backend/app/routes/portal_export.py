"""Portal API: the department's primary contact downloads everything the
portal holds for the department, as one JSON file.

What the department can already see in the portal is what goes in: its
details and plan totals, contacts, tickets with their conversations,
attachment names and checksums, ratings, and quotes that were sent to it.
Admin-only data (internal notes, time-entry notes, admin notes on the
department, draft quotes, who on the support side replied) never does.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import utcnow
from app.config import Settings, get_settings
from app.db import get_session
from app.models import (
    CustomerUser,
    Department,
    Quote,
    QuoteItem,
    Ticket,
    TicketAttachment,
    TicketMessage,
    TicketRating,
)
from app.portal_auth import Customer, audit, portal_request, require_customer
from app.ratelimit import get_redis, hit
from app.routes.portal_api import SUPPORT_NAME
from app.routes.portal_quotes import VISIBLE
from app.support import hours_by_department

router = APIRouter(prefix="/api/portal", dependencies=[Depends(portal_request)])

# Bump when a field is renamed or removed, so scripts reading old files can tell.
EXPORT_FORMAT = 1
EXPORTS_PER_HOUR = 10


def _when(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _day(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _department(dept: Department, bought: int, used: int) -> dict[str, Any]:
    return {
        "name": dept.name,
        "department_type": dept.department_type,
        "location": dept.location,
        "hosting": dept.hosting,
        "logbook_version": dept.logbook_version,
        "plan": {
            "name": dept.plan_name,
            "renews_on": _day(dept.plan_renews_on),
            "minutes_bought": bought,
            "minutes_used": used,
        },
        "created_at": _when(dept.created_at),
    }


async def _contacts(session: AsyncSession, dept_id: int) -> list[CustomerUser]:
    return list(
        (
            await session.execute(
                select(CustomerUser)
                .where(CustomerUser.department_id == dept_id)
                .order_by(CustomerUser.id)
            )
        ).scalars()
    )


async def _tickets(
    session: AsyncSession, dept_id: int, names: dict[int, str]
) -> list[dict[str, Any]]:
    tickets = list(
        (
            await session.execute(
                select(Ticket).where(Ticket.department_id == dept_id).order_by(Ticket.id)
            )
        ).scalars()
    )
    ids = [t.id for t in tickets]
    if not ids:
        return []
    messages: dict[int, list[TicketMessage]] = defaultdict(list)
    for message in (
        await session.execute(
            select(TicketMessage)
            .where(TicketMessage.ticket_id.in_(ids))
            .order_by(TicketMessage.ticket_id, TicketMessage.id)
        )
    ).scalars():
        messages[message.ticket_id].append(message)
    files: dict[int, list[TicketAttachment]] = defaultdict(list)
    for attachment in (
        await session.execute(
            select(TicketAttachment)
            .where(TicketAttachment.ticket_id.in_(ids))
            .order_by(TicketAttachment.id)
        )
    ).scalars():
        files[attachment.message_id].append(attachment)
    ratings = {
        r.ticket_id: r
        for r in (
            await session.execute(select(TicketRating).where(TicketRating.ticket_id.in_(ids)))
        ).scalars()
    }

    def author(message: TicketMessage) -> str:
        if message.author_type == "admin":
            return SUPPORT_NAME
        if message.customer_user_id is None:
            return "Former contact"
        return names.get(message.customer_user_id, "Former contact")

    result = []
    for ticket in tickets:
        rating = ratings.get(ticket.id)
        result.append(
            {
                "id": ticket.id,
                "subject": ticket.subject,
                "status": ticket.status,
                "created_at": _when(ticket.created_at),
                "last_activity_at": _when(ticket.last_activity_at),
                "rating": ({"score": rating.score, "comment": rating.comment} if rating else None),
                "messages": [
                    {
                        "author_type": m.author_type,
                        "author_name": author(m),
                        "body": m.body,
                        "created_at": _when(m.created_at),
                        "attachments": [
                            {
                                "filename": a.filename,
                                "content_type": a.content_type,
                                "size_bytes": a.size_bytes,
                                "sha256": a.sha256,
                            }
                            for a in files.get(m.id, [])
                        ],
                    }
                    for m in messages.get(ticket.id, [])
                ],
            }
        )
    return result


async def _quotes(session: AsyncSession, dept_id: int) -> list[dict[str, Any]]:
    quotes = list(
        (
            await session.execute(
                select(Quote)
                .where(Quote.department_id == dept_id, Quote.status.in_(VISIBLE))
                .order_by(Quote.id)
            )
        ).scalars()
    )
    if not quotes:
        return []
    items: dict[int, list[QuoteItem]] = defaultdict(list)
    for item in (
        await session.execute(
            select(QuoteItem)
            .where(QuoteItem.quote_id.in_([q.id for q in quotes]))
            .order_by(QuoteItem.quote_id, QuoteItem.position)
        )
    ).scalars():
        items[item.quote_id].append(item)
    return [
        {
            "id": q.id,
            "title": q.title,
            "status": q.status,
            "note": q.note,
            "total_cents": q.total_cents,
            "valid_until": _day(q.valid_until),
            "sent_at": _when(q.sent_at),
            "decided_at": _when(q.decided_at),
            "items": [
                {
                    "description": i.description,
                    "kind": i.kind,
                    "billing": i.billing,
                    "quantity": f"{i.quantity.normalize():f}",
                    "unit_cents": i.unit_cents,
                    "line_cents": i.line_cents,
                }
                for i in items.get(q.id, [])
            ],
        }
        for q in quotes
    ]


async def build_export(session: AsyncSession, dept: Department) -> dict[str, Any]:
    """Everything the portal shows for one department, in one document."""
    bought, used = (await hours_by_department(session, [dept.id])).get(dept.id, (0, 0))
    contacts = await _contacts(session, dept.id)
    names = {c.id: c.name for c in contacts}
    return {
        "format": EXPORT_FORMAT,
        "exported_at": _when(utcnow()),
        "department": _department(dept, bought, used),
        "contacts": [
            {
                "name": c.name,
                "email": c.email,
                "role": c.role,
                "phone": c.phone,
                "is_primary": c.is_primary,
                "is_active": c.is_active,
                "created_at": _when(c.created_at),
            }
            for c in contacts
        ],
        "tickets": await _tickets(session, dept.id, names),
        "quotes": await _quotes(session, dept.id),
    }


@router.post("/department/export")
async def export_department(
    request: Request,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """A POST, so it carries the CSRF token and is never prefetched or
    cached. Only the primary contact may download, since the file holds
    every contact's details and every conversation."""
    if not customer.user.is_primary:
        raise HTTPException(
            status_code=403, detail="Only your department's primary contact can download this."
        )
    if not await hit(get_redis(), f"export:{customer.user.id}", EXPORTS_PER_HOUR, 3600):
        raise HTTPException(status_code=429, detail="Too many requests. Try again later.")
    document = await build_export(session, customer.department)
    await audit(session, request, settings, "department_exported", customer.user.id)
    await session.commit()
    filename = f"department-export-{utcnow().date().isoformat()}.json"
    return Response(
        content=json.dumps(document, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
