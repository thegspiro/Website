"""A department's history: everything that happened with it in one dated list.

Nothing is copied to make the list. It is read from the inquiries, quotes,
tickets, follow-ups, bought hours and notes themselves, so it cannot disagree
with them. Dates are whole days in UTC.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import DateTime, and_, cast, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    NOTE_KINDS,
    ContactMessage,
    CustomerUser,
    DepartmentNote,
    FollowUp,
    HourBlock,
    Quote,
    QuoteRequest,
    Ticket,
)
from app.quotes import QUOTE_STATUS_LABELS, money
from app.support import hours_text

NOTE_KIND_LABELS = {"call": "Call", "meeting": "Meeting", "email": "Email", "note": "Note"}
MAX_NOTE = 5000
OLDEST = date(2000, 1, 1)


def parse_note(values: dict[str, str], today: date) -> tuple[dict[str, Any], dict[str, str]]:
    """The note typed in the form, and what is wrong with it by field."""
    errors: dict[str, str] = {}
    body = values.get("body", "").replace("\r\n", "\n").strip()
    if not body:
        errors["body"] = "Write what happened"
    elif len(body) > MAX_NOTE:
        errors["body"] = f"Use {MAX_NOTE:,} characters or fewer"
    if values.get("kind") not in NOTE_KINDS:
        errors["kind"] = "Choose what it was"
    day = None
    try:
        day = date.fromisoformat(values.get("happened_on", "").strip())
    except ValueError:
        errors["happened_on"] = "Enter a date as YYYY-MM-DD"
    # Tomorrow in UTC can already be today where the admin is.
    if day and day > today + timedelta(days=1):
        errors["happened_on"] = "Choose today or an earlier date"
    elif day and day < OLDEST:
        errors["happened_on"] = "Choose a date after 1999"
    return {"kind": values.get("kind"), "happened_on": day, "body": body}, errors


def _belongs(model: Any, dept_id: int) -> Any:
    """Whether an inquiry is this department's. Inquiries carry no department
    of their own: the ticket it became decides, then the quotes that answer
    it, and only without either the address it was sent from."""
    ticket_dept = (
        select(Ticket.department_id)
        .where(Ticket.id == model.ticket_id)
        .correlate(model)
        .scalar_subquery()
    )
    from_contact = (
        select(CustomerUser.id)
        .where(CustomerUser.department_id == dept_id, CustomerUser.email == model.email)
        .correlate(model)
        .exists()
    )
    if model is ContactMessage:
        return or_(ticket_dept == dept_id, and_(model.ticket_id.is_(None), from_contact))
    quoted = select(Quote.id).where(Quote.quote_request_id == model.id).correlate(model)
    return or_(
        ticket_dept == dept_id,
        and_(
            model.ticket_id.is_(None),
            or_(
                quoted.where(Quote.department_id == dept_id).exists(),
                and_(~quoted.exists(), from_contact),
            ),
        ),
    )


def _events(dept_id: int) -> Any:
    """Kind, id, day and the moment that orders events within a day, for
    everything in the department's history."""

    def part(kind: str, model: Any, at: Any, *where: Any, recorded: Any = None) -> Any:
        return select(
            literal(kind).label("kind"),
            model.id.label("id"),
            cast(at, DateTime).label("day_at"),
            (at if recorded is None else recorded).label("at"),
        ).where(*where)

    quotes = Quote.department_id == dept_id
    follow_up = or_(
        FollowUp.department_id == dept_id,
        FollowUp.quote_id.in_(select(Quote.id).where(quotes)),
        FollowUp.quote_request_id.in_(
            select(QuoteRequest.id).where(_belongs(QuoteRequest, dept_id))
        ),
        FollowUp.contact_message_id.in_(
            select(ContactMessage.id).where(_belongs(ContactMessage, dept_id))
        ),
    )
    parts = union_all(
        part("request", QuoteRequest, QuoteRequest.created_at, _belongs(QuoteRequest, dept_id)),
        part(
            "message", ContactMessage, ContactMessage.created_at, _belongs(ContactMessage, dept_id)
        ),
        part("draft", Quote, Quote.created_at, quotes, Quote.sent_at.is_(None)),
        part("sent", Quote, Quote.sent_at, quotes, Quote.sent_at.is_not(None)),
        part("decided", Quote, Quote.decided_at, quotes, Quote.decided_at.is_not(None)),
        part("ticket", Ticket, Ticket.created_at, Ticket.department_id == dept_id),
        part("follow_up", FollowUp, FollowUp.done_at, follow_up, FollowUp.done_at.is_not(None)),
        part(
            "hours",
            HourBlock,
            HourBlock.purchased_on,
            HourBlock.department_id == dept_id,
            recorded=HourBlock.created_at,
        ),
        part(
            "note",
            DepartmentNote,
            DepartmentNote.happened_on,
            DepartmentNote.department_id == dept_id,
            recorded=DepartmentNote.created_at,
        ),
    ).subquery()
    return parts


MODELS: dict[str, Any] = {
    "request": QuoteRequest,
    "message": ContactMessage,
    "draft": Quote,
    "sent": Quote,
    "decided": Quote,
    "ticket": Ticket,
    "follow_up": FollowUp,
    "hours": HourBlock,
    "note": DepartmentNote,
}


def _entry(kind: str, item: Any, ticket_labels: dict[str, str]) -> dict[str, str]:
    """What the list says about one event: `title` links to `href` if it has
    one, and `text` is shown as it was typed."""
    if kind == "request":
        label = "Quote request" if item.source == "website" else "Lead added"
        return {
            "label": label,
            "icon": "receipt",
            "title": f"From {item.contact_name}",
            "href": f"/admin/quotes/{item.id}",
            "text": item.message,
        }
    if kind == "message":
        return {
            "label": "Message",
            "icon": "mail",
            "title": item.subject,
            "href": f"/admin/contacts/{item.id}",
            "text": item.message,
        }
    if kind in ("draft", "sent", "decided"):
        state = QUOTE_STATUS_LABELS[item.status]
        label = {
            "draft": "Quote started",
            "sent": "Quote sent",
            "decided": f"Quote {state.lower()}",
        }
        # "Declined" is said by its own entry. Withdrawn has no date of its own.
        said = kind == "sent" and item.status in ("sent", "withdrawn")
        return {
            "label": label[kind],
            "icon": "receipt",
            "title": f"#{item.id} {item.title}",
            "href": f"/admin/quotations/{item.id}",
            "about": money(item.total_cents) + (f" · {state}" if said else ""),
            "text": item.lost_note if kind == "decided" else "",
        }
    if kind == "ticket":
        return {
            "label": "Ticket opened",
            "icon": "ticket",
            "title": item.subject,
            "href": f"/admin/tickets/{item.id}",
            "about": ticket_labels[item.status],
        }
    if kind == "follow_up":
        return {
            "label": "Follow-up done",
            "icon": "calendar-clock",
            "title": item.note or f"Due {item.due_on.isoformat()}",
        }
    if kind == "hours":
        return {
            "label": "Hours bought",
            "icon": "clock",
            "title": hours_text(item.minutes),
            "about": item.note,
        }
    return {
        "label": NOTE_KIND_LABELS[item.kind],
        "icon": {"call": "headset", "meeting": "users", "email": "mail"}.get(
            item.kind, "file-text"
        ),
        "text": item.body,
        "edit": f"/admin/notes/{item.id}",
    }


async def department_history(
    session: AsyncSession,
    dept_id: int,
    ticket_labels: dict[str, str],
    *,
    limit: int,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], bool]:
    """Entries newest first, and whether there are older ones."""
    events = _events(dept_id)
    found = (
        await session.execute(
            select(events.c.kind, events.c.id, events.c.day_at)
            .order_by(
                func.date(events.c.day_at).desc(),
                events.c.at.desc(),
                events.c.kind,
                events.c.id.desc(),
            )
            .limit(limit + 1)
            .offset(offset)
        )
    ).all()
    shown = found[:limit]
    items: dict[tuple[str, int], Any] = {}
    for kind in {row.kind for row in shown}:
        model = MODELS[kind]
        ids = [row.id for row in shown if row.kind == kind]
        for item in (await session.execute(select(model).where(model.id.in_(ids)))).scalars():
            items[kind, item.id] = item
    entries = [
        {
            "day": row.day_at.date().isoformat(),
            **_entry(row.kind, items[row.kind, row.id], ticket_labels),
        }
        for row in shown
        if (row.kind, row.id) in items  # deleted between the two reads
    ]
    return entries, len(found) > limit
