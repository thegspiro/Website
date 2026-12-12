"""Shared rules for the ticket tools: response clocks and purchased hours.

Kept apart from the route modules so the portal API, the admin ticket pages
and the dashboard all apply the same rule.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import (
    TICKET_AWAITING_SUPPORT,
    AdminUser,
    CannedReply,
    CustomerUser,
    Department,
    HourBlock,
    ResponseTarget,
    Ticket,
    TicketCategory,
    TicketNote,
    TicketRating,
    TimeEntry,
)

PRIORITY_LABELS = {
    "P1": "P1 · Urgent",
    "P2": "P2 · High",
    "P3": "P3 · Normal",
    "P4": "P4 · Low",
}


TICKET_CLOSED = ("resolved", "closed")

# Ticket ratings, best first. 4 and 5 count as satisfied, the usual CSAT
# measure.
RATING_LABELS = {5: "Excellent", 4: "Good", 3: "Okay", 2: "Poor", 1: "Very poor"}
SATISFIED_FROM = 4
SATISFACTION_DAYS = 90


def form_version(*parts: object) -> str:
    """A token for "the values this form was opened with". Saving compares it
    with the record as it is now, so a page opened before someone else's save
    is refused instead of quietly undoing that save."""
    raw = "\0".join("" if p is None else str(p) for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def details_version(ticket: Ticket) -> str:
    return form_version(ticket.priority, ticket.category, ticket.assignee_id)


def plan_version(dept: Department) -> str:
    return form_version(dept.plan_name, dept.plan_renews_on, dept.logbook_version)


def canned_version(reply: CannedReply) -> str:
    return form_version(reply.title, reply.body)


def targets_version(targets: dict[str, int]) -> str:
    return form_version(*(f"{p}={targets.get(p, '')}" for p in PRIORITY_LABELS))


def unassigned_clause() -> ColumnElement[bool]:
    """Nobody can act on it: no assignee, or one whose account is disabled."""
    # An alias, so this also works in queries that already join AdminUser.
    owner = aliased(AdminUser)
    active_owner = (
        exists().where(owner.id == Ticket.assignee_id, owner.is_active.is_(True)).correlate(Ticket)
    )
    return or_(Ticket.assignee_id.is_(None), ~active_owner)


def mark_waiting(ticket: Ticket, now: datetime, *, answered: bool = False) -> None:
    """Keep waiting_since in step with the ticket's status.

    Call after setting the status. While the department waits on support
    the clock runs from the first unanswered moment; a support reply that
    leaves the ticket waiting restarts it, and any other status stops it.
    """
    if ticket.status not in TICKET_AWAITING_SUPPORT:
        ticket.waiting_since = None
    elif answered or ticket.waiting_since is None:
        ticket.waiting_since = now


async def categories(session: AsyncSession) -> list[TicketCategory]:
    """Every category, hidden ones too, in the order admins see them."""
    query = select(TicketCategory).order_by(TicketCategory.sort_order, TicketCategory.label)
    return list((await session.execute(query)).scalars())


async def category_labels(session: AsyncSession) -> dict[str, str]:
    return {c.key: c.label for c in await categories(session)}


async def response_targets(session: AsyncSession) -> dict[str, int]:
    rows = (await session.execute(select(ResponseTarget))).scalars()
    return {row.priority: row.hours for row in rows}


def due_at(ticket: Ticket, targets: dict[str, int]) -> datetime | None:
    hours = targets.get(ticket.priority)
    if ticket.waiting_since is None or hours is None:
        return None
    return ticket.waiting_since + timedelta(hours=hours)


def overdue_clause(now: datetime) -> ColumnElement[bool]:
    """SQL for "waiting on support past its target". Use with a join on
    ResponseTarget.priority == Ticket.priority."""
    deadline = func.timestampadd(text("HOUR"), ResponseTarget.hours, Ticket.waiting_since)
    return and_(Ticket.waiting_since.is_not(None), deadline < now)


async def hours_by_department(
    session: AsyncSession, department_ids: list[int] | None = None
) -> dict[int, tuple[int, int]]:
    """Minutes bought and billable minutes used, per department."""
    bought_q = select(HourBlock.department_id, func.sum(HourBlock.minutes)).group_by(
        HourBlock.department_id
    )
    used_q = (
        select(Ticket.department_id, func.sum(TimeEntry.minutes))
        .join(Ticket, Ticket.id == TimeEntry.ticket_id)
        .where(TimeEntry.billable.is_(True))
        .group_by(Ticket.department_id)
    )
    if department_ids is not None:
        bought_q = bought_q.where(HourBlock.department_id.in_(department_ids))
        used_q = used_q.where(Ticket.department_id.in_(department_ids))
    result: dict[int, list[int]] = {}
    for dept_id, minutes in (await session.execute(bought_q)).all():
        result.setdefault(dept_id, [0, 0])[0] = int(minutes or 0)
    for dept_id, minutes in (await session.execute(used_q)).all():
        result.setdefault(dept_id, [0, 0])[1] = int(minutes or 0)
    return {k: (v[0], v[1]) for k, v in result.items()}


def hours_text(minutes: int) -> str:
    """Minutes as hours for people: 90 -> "1.5 h", 60 -> "1 h"."""
    hours = minutes / 60
    return f"{hours:.2f}".rstrip("0").rstrip(".") + " h"


async def ticket_tools(session: AsyncSession, ticket: Ticket) -> dict[str, object]:
    """What the admin ticket page shows beside the conversation."""
    notes = (
        await session.execute(
            select(TicketNote, AdminUser.email)
            .outerjoin(AdminUser, AdminUser.id == TicketNote.admin_user_id)
            .where(TicketNote.ticket_id == ticket.id)
            .order_by(TicketNote.id)
        )
    ).all()
    entries = (
        await session.execute(
            select(TimeEntry, AdminUser.email)
            .outerjoin(AdminUser, AdminUser.id == TimeEntry.admin_user_id)
            .where(TimeEntry.ticket_id == ticket.id)
            .order_by(TimeEntry.work_date, TimeEntry.id)
        )
    ).all()
    # Active admins, plus the ticket's owner if they were disabled since, so
    # saving other details keeps the assignment.
    admins = list(
        (
            await session.execute(
                select(AdminUser)
                .where(or_(AdminUser.is_active.is_(True), AdminUser.id == ticket.assignee_id))
                .order_by(AdminUser.email)
            )
        ).scalars()
    )
    canned = list(
        (await session.execute(select(CannedReply).order_by(CannedReply.title))).scalars()
    )
    targets = await response_targets(session)
    all_categories = await categories(session)
    # The picker offers active categories, plus the ticket's own if it was
    # hidden since, so saving other details does not drop it.
    choices = {c.key: c.label for c in all_categories if c.is_active or c.key == ticket.category}
    rating = (
        await session.execute(
            select(TicketRating, CustomerUser.name)
            .outerjoin(CustomerUser, CustomerUser.id == TicketRating.customer_user_id)
            .where(TicketRating.ticket_id == ticket.id)
        )
    ).first()
    return {
        "rating": rating,
        "rating_labels": RATING_LABELS,
        "notes": notes,
        "time_entries": entries,
        "minutes_total": sum(e.minutes for e, _ in entries),
        "minutes_billable": sum(e.minutes for e, _ in entries if e.billable),
        "admins": admins,
        "canned": canned,
        "due": due_at(ticket, targets),
        "details_version": details_version(ticket),
        "priorities": PRIORITY_LABELS,
        "categories": choices,
        "category_labels": {c.key: c.label for c in all_categories},
    }


async def support_overview(session: AsyncSession, now: datetime) -> dict[str, object]:
    """Numbers for the admin dashboard's "Support at a glance" panel."""
    waiting = dict(
        (
            await session.execute(
                select(Ticket.priority, func.count())
                .where(Ticket.status.in_(TICKET_AWAITING_SUPPORT))
                .group_by(Ticket.priority)
            )
        ).all()
    )
    overdue = (
        await session.execute(
            select(func.count())
            .select_from(Ticket)
            .join(ResponseTarget, ResponseTarget.priority == Ticket.priority)
            .where(overdue_clause(now))
        )
    ).scalar_one()
    unassigned = (
        await session.execute(
            select(func.count())
            .select_from(Ticket)
            .where(unassigned_clause(), Ticket.status.not_in(TICKET_CLOSED))
        )
    ).scalar_one()
    balances = await hours_by_department(session)
    names = (
        dict(
            (
                await session.execute(
                    select(Department.id, Department.name).where(Department.id.in_(list(balances)))
                )
            ).all()
        )
        if balances
        else {}
    )
    hours = sorted(
        (
            {"id": d, "name": names.get(d, ""), "bought": b, "used": u, "left": b - u}
            for d, (b, u) in balances.items()
            if b > 0
        ),
        key=lambda row: row["left"],
    )
    most = max((waiting.get(p, 0) for p in PRIORITY_LABELS), default=0)
    return {
        "waiting": [(p, waiting.get(p, 0)) for p in PRIORITY_LABELS],
        "waiting_max": most,
        "overdue": overdue,
        "unassigned": unassigned,
        "hours": hours[:8],
        "satisfaction": await satisfaction(session, now),
    }


async def satisfaction(session: AsyncSession, now: datetime) -> dict[str, object]:
    """Ratings given or changed in the last SATISFACTION_DAYS: how many of
    each score, and the share that were 4 or 5."""
    counts = dict(
        (
            await session.execute(
                select(TicketRating.score, func.count())
                .where(TicketRating.updated_at >= now - timedelta(days=SATISFACTION_DAYS))
                .group_by(TicketRating.score)
            )
        ).all()
    )
    total = sum(counts.values())
    satisfied = sum(n for score, n in counts.items() if score >= SATISFIED_FROM)
    return {
        "days": SATISFACTION_DAYS,
        "total": total,
        "percent": round(100 * satisfied / total) if total else None,
        "scores": [(score, label, counts.get(score, 0)) for score, label in RATING_LABELS.items()],
        "most": max(counts.values(), default=0),
    }
