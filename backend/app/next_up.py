"""The admin dashboard's "Next up" list: what needs an answer, soonest first.

Tickets waiting on support are grouped by how close their response target is.
Quote requests and messages have no target, so new ones are a group of their
own, longest wait first. Follow-ups that are due, sales that have gone quiet and
plans about to renew have their own groups too.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, not_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.follow_ups import gone_quiet, open_follow_ups, renewals
from app.models import (
    TICKET_AWAITING_SUPPORT,
    AdminUser,
    ContactMessage,
    Department,
    InquiryReply,
    QuoteRequest,
    ResponseTarget,
    Ticket,
)
from app.routes.admin_inquiries import CONTACT, QUOTE, SERVICE_LABELS, Kind
from app.support import due_at, overdue_clause, response_targets

# Rows shown per group; the heading counts all of them.
GROUP_SIZE = 10
SOON = timedelta(hours=24)
# For the summary line when a group has one row.
SINGULAR = {
    "inquiries": "inquiry",
    "tickets": "ticket",
    "follow-ups": "follow-up",
    "renewals": "renewal",
}


def span_text(delta: timedelta) -> str:
    """A length of time in at most two units: "40 min", "1 h 50 min", "2 d 4 h"."""
    minutes = max(1, int(abs(delta.total_seconds()) // 60))
    days, hours, rest = minutes // 1440, minutes % 1440 // 60, minutes % 60
    parts = [(days, "d"), (hours, "h")] if days else [(hours, "h"), (rest, "min")]
    return " ".join(f"{n} {unit}" for n, unit in parts if n)


async def _tickets(
    session: AsyncSession, now: datetime, targets: dict[str, int], user_id: int, *where: Any
) -> dict[str, Any]:
    joined = (
        select(Ticket)
        .join(Department, Department.id == Ticket.department_id)
        .outerjoin(ResponseTarget, ResponseTarget.priority == Ticket.priority)
        .outerjoin(
            AdminUser, and_(AdminUser.id == Ticket.assignee_id, AdminUser.is_active.is_(True))
        )
        .where(Ticket.status.in_(TICKET_AWAITING_SUPPORT), *where)
    )
    deadline = _deadline()
    rows = (
        await session.execute(
            joined.with_only_columns(Ticket, Department.name, AdminUser.id, AdminUser.email)
            # MySQL sorts NULL first, so tickets without a deadline go last.
            .order_by(deadline.is_(None), deadline, Ticket.priority, Ticket.id).limit(GROUP_SIZE)
        )
    ).all()
    total = (await session.execute(joined.with_only_columns(func.count(Ticket.id)))).scalar_one()
    shown = []
    for ticket, dept, admin_id, admin_email in rows:
        due = due_at(ticket, targets)
        shown.append(
            {
                "href": f"/admin/tickets/{ticket.id}",
                "title": ticket.subject,
                "about": f"{dept} · #{ticket.id}",
                "priority": ticket.priority,
                "owner": "You" if admin_id == user_id else admin_email,
                "at": due,
                "late": due is not None and due < now,
                "when": _due_text(due, now),
            }
        )
    return {"rows": shown, "total": total}


def _deadline() -> Any:
    return func.timestampadd(text("HOUR"), ResponseTarget.hours, Ticket.waiting_since)


def _due_text(due: datetime | None, now: datetime) -> str:
    if due is None:
        return "No target"
    return f"{span_text(now - due)} late" if due < now else f"Due in {span_text(due - now)}"


def _waiting_from(kind: Kind) -> Any:
    """SQL for when the person started waiting: their first message since
    support's last reply, or the day they wrote if there is none. An answer
    with no reply before it means support replied from its own mail program."""
    link = getattr(InquiryReply, kind.link)
    answered = aliased(InquiryReply)
    last_reply = (
        select(func.max(answered.id))
        .where(getattr(answered, kind.link) == kind.model.id, answered.author_type == "admin")
        .correlate(kind.model)
        .scalar_subquery()
    )
    first_answer = (
        select(func.min(InquiryReply.created_at))
        .where(
            link == kind.model.id,
            InquiryReply.author_type == "sender",
            InquiryReply.id > func.coalesce(last_reply, 0),
        )
        .correlate(kind.model)
        .scalar_subquery()
    )
    return func.coalesce(first_answer, kind.model.created_at)


async def _inquiries(session: AsyncSession, now: datetime) -> dict[str, Any]:
    rows = []
    total = 0
    for kind in (QUOTE, CONTACT):
        total += (
            await session.execute(
                select(func.count()).select_from(kind.model).where(kind.model.status == "new")
            )
        ).scalar_one()
        since = _waiting_from(kind)
        found = await session.execute(
            select(kind.model, since)
            .where(kind.model.status == "new")
            .order_by(since, kind.model.id)
            .limit(GROUP_SIZE)
        )
        for item, waiting_from in found.all():
            rows.append(
                {
                    "href": kind.path(item.id),
                    **_inquiry_text(item),
                    "at": waiting_from,
                    "late": False,
                    "when": f"{span_text(now - waiting_from)} ago",
                }
            )
    rows.sort(key=lambda row: row["at"])
    return {"rows": rows[:GROUP_SIZE], "total": total}


def _inquiry_text(item: QuoteRequest | ContactMessage) -> dict[str, str]:
    if isinstance(item, QuoteRequest):
        who = ", ".join(part for part in (item.contact_name, item.contact_role) if part)
        wants = ", ".join(SERVICE_LABELS.get(s, s) for s in item.services)
        return {
            "kind": "Quote request",
            "icon": "receipt",
            "title": item.department_name,
            "about": " · ".join(part for part in (who, wants) if part),
        }
    who = ", ".join(part for part in (item.name, item.organization) if part)
    return {"kind": "Message", "icon": "mail", "title": item.subject, "about": who}


async def next_up(session: AsyncSession, now: datetime, user_id: int) -> dict[str, Any]:
    """The groups that have something in them, in the order to work through
    them, and a one-line summary."""
    targets = await response_targets(session)
    late = overdue_clause(now)
    soon = and_(Ticket.waiting_since.is_not(None), _deadline() >= now, _deadline() < now + SOON)

    async def tickets(*where: Any) -> dict[str, Any]:
        return await _tickets(session, now, targets, user_id, *where)

    waiting = "/admin/tickets?status=waiting"
    inquiries = {
        "name": "New inquiries",
        "more": "/admin/inquiries?status=new",
        **await _inquiries(session, now),
    }
    follow_ups = {
        "name": "Follow-ups due",
        "more": "/admin/follow-ups",
        **await open_follow_ups(session, now, GROUP_SIZE, due_only=True),
    }
    quiet = {
        "name": "Gone quiet",
        "more": "/admin/follow-ups#quiet",
        **await gone_quiet(session, now, GROUP_SIZE),
    }
    renewing = {
        "name": "Renewals soon",
        "more": "/admin/follow-ups#renewals",
        **await renewals(session, now, GROUP_SIZE),
    }
    if targets:
        # NOT (NULL) is NULL, so tickets without a deadline are named here.
        rest = or_(_deadline().is_(None), and_(not_(late), not_(soon)))
        groups = [
            {"name": "Late", "more": "/admin/tickets?overdue=1", **await tickets(late)},
            {"name": "Due within a day", "more": waiting, **await tickets(soon)},
            follow_ups,
            inquiries,
            quiet,
            renewing,
            {"name": "Later", "more": waiting, **await tickets(rest)},
        ]
    else:
        groups = [
            {"name": "Tickets waiting on you", "more": waiting, **await tickets()},
            follow_ups,
            inquiries,
            quiet,
            renewing,
        ]
    groups = [group for group in groups if group["total"]]
    summary = []
    for group in groups:
        words = group["name"].lower()
        if group["total"] == 1:
            for many, one in SINGULAR.items():
                words = words.replace(many, one)
        if group["name"] != "Later":
            summary.append(f"{group['total']} {words}")
    return {
        "groups": groups,
        "summary": ", ".join(summary) or ("Nothing is due within a day" if groups else ""),
        "has_targets": bool(targets),
    }
