"""Portal API for quotes: a department reads the quotes sent to it and
accepts or declines them. Drafts are never shown here."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import utcnow
from app.config import Settings, get_settings
from app.db import get_session
from app.models import Quote, QuoteItem
from app.portal_auth import Customer, audit, portal_request, require_customer
from app.quotes import (
    MAX_LOST_NOTE,
    credit_hours,
    decided_now,
    is_expired,
    notify_quote_decided,
    quote_items,
)
from app.security import same_text
from app.support import form_version

router = APIRouter(prefix="/api/portal", dependencies=[Depends(portal_request)])

VISIBLE = ("sent", "accepted", "declined", "withdrawn")


class Decision(BaseModel):
    decision: Literal["accept", "decline"]
    version: str = Field(max_length=64)
    # Only read when declining, and both optional.
    reason: Literal["", "price", "timing", "approval", "elsewhere", "ourselves", "other"] = ""
    comment: str = Field(default="", max_length=MAX_LOST_NOTE)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def portal_quote_version(quote: Quote, items: list[QuoteItem]) -> str:
    """What the department was shown. Accepting checks it, so an answer is
    always to the quote as it stood on their screen."""
    return form_version(
        quote.id,
        quote.status,
        quote.total_cents,
        quote.valid_until,
        *(
            f"{i.description}|{i.quantity}|{i.unit_cents}"
            + ("" if i.billing == "once" else f"|{i.billing}")
            for i in items
        ),
    )


def _summary(quote: Quote, today_expired: bool) -> dict[str, Any]:
    return {
        "id": quote.id,
        "title": quote.title,
        "status": quote.status,
        "total_cents": quote.total_cents,
        "valid_until": quote.valid_until.isoformat() if quote.valid_until else None,
        "expired": today_expired,
        "sent_at": quote.sent_at.isoformat() + "Z" if quote.sent_at else None,
        "decided_at": quote.decided_at.isoformat() + "Z" if quote.decided_at else None,
    }


async def _department_quote(
    session: AsyncSession, customer: Customer, quote_id: int, lock: bool = False
) -> Quote:
    query = select(Quote).where(
        Quote.id == quote_id,
        Quote.department_id == customer.department.id,
        Quote.status.in_(VISIBLE),
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    quote = (await session.execute(query)).scalar_one_or_none()
    if quote is None:
        raise HTTPException(status_code=404, detail="Quote not found")
    return quote


@router.get("/quotes")
async def list_quotes(
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _no_store(response)
    today = utcnow().date()
    quotes = (
        await session.execute(
            select(Quote)
            .where(Quote.department_id == customer.department.id, Quote.status.in_(VISIBLE))
            .order_by(Quote.id.desc())
            .limit(100)
        )
    ).scalars()
    return {"quotes": [_summary(q, is_expired(q, today)) for q in quotes]}


@router.get("/quotes/{quote_id}")
async def get_quote(
    quote_id: int,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _no_store(response)
    quote = await _department_quote(session, customer, quote_id)
    items = await quote_items(session, quote.id)
    return {
        "quote": {
            **_summary(quote, is_expired(quote, utcnow().date())),
            "note": quote.note,
            "version": portal_quote_version(quote, items),
        },
        "items": [
            {
                "description": i.description,
                "kind": i.kind,
                "billing": i.billing,
                "quantity": f"{i.quantity.normalize():f}",
                "unit_cents": i.unit_cents,
                "line_cents": i.line_cents,
            }
            for i in items
        ],
    }


@router.post("/quotes/{quote_id}/decision")
async def decide_quote(
    quote_id: int,
    payload: Decision,
    request: Request,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _no_store(response)
    quote = await _department_quote(session, customer, quote_id, lock=True)
    items = await quote_items(session, quote.id, locking=True)
    now = utcnow()
    if quote.status != "sent":
        await session.rollback()
        raise HTTPException(status_code=409, detail="This quote has already been answered.")
    if not same_text(payload.version, portal_quote_version(quote, items)):
        await session.rollback()
        raise HTTPException(
            status_code=409, detail="This quote changed. Reload it before answering."
        )
    if is_expired(quote, now.date()):
        await session.rollback()
        raise HTTPException(
            status_code=409, detail="This quote has expired. Ask support for a new one."
        )
    status = "accepted" if payload.decision == "accept" else "declined"
    decided_now(quote, status, customer.user.id, now)
    minutes = 0
    if status == "accepted":
        minutes = await credit_hours(session, quote, items, now.date())
    else:
        quote.lost_reason = payload.reason
        quote.lost_note = " ".join(payload.comment.split())
    await audit(
        session, request, settings, f"quote_{status}", customer.user.id, f"quote:{quote.id}"
    )
    await notify_quote_decided(session, settings, quote, customer.department, customer.user.name)
    await session.commit()
    return {"status": status, "minutes_added": minutes}
