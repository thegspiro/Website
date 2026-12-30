"""Follow-ups: dates an admin sets to get back to someone, and the sales that
have gone quiet without one.

Dates are whole days in UTC, the only time zone the server knows.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import (
    ContactMessage,
    Department,
    FollowUp,
    InquiryReply,
    Quote,
    QuoteRequest,
)

# Days without anything happening before an answered inquiry or a sent quote
# counts as quiet.
QUIET_DAYS = 7
# A sent quote is also listed this many days before it expires.
EXPIRY_DAYS = 2
RENEWAL_DAYS = 30
# A new follow-up's date until the admin changes it.
DEFAULT_DAYS = 7
MAX_AHEAD = timedelta(days=5 * 366)
MAX_NOTE = 200
# "Due 2026-12-30" turns late once that day is over everywhere, so an evening
# in the Americas, already tomorrow in UTC, is not called late.
LATE_AFTER = timedelta(hours=36)


@dataclass(frozen=True)
class Target:
    """Something a follow-up can be set on. Its name is the singular of its
    page's address and is used in forms and audit entries."""

    name: str
    model: Any
    # The column of follow_ups that points at it.
    link: str

    def path(self, item_id: int) -> str:
        return f"/admin/{self.name}s/{item_id}"

    @property
    def column(self) -> Any:
        return getattr(FollowUp, self.link)


TARGETS = {
    t.name: t
    for t in (
        Target("quote", QuoteRequest, "quote_request_id"),
        Target("contact", ContactMessage, "contact_message_id"),
        Target("quotation", Quote, "quote_id"),
        Target("department", Department, "department_id"),
    )
}


def target_of(follow_up: FollowUp) -> tuple[Target, int]:
    for target in TARGETS.values():
        item_id = getattr(follow_up, target.link)
        if item_id is not None:
            return target, item_id
    raise ValueError(f"follow-up {follow_up.id} has no target")


def is_late(day: date, now: datetime) -> bool:
    return now >= datetime(day.year, day.month, day.day) + LATE_AFTER


def parse_due(text: str, now: datetime) -> date:
    """The date typed in the form; ValueError says what is wrong with it."""
    try:
        day = date.fromisoformat(text)
    except ValueError:
        raise ValueError("Enter a date as YYYY-MM-DD") from None
    # Yesterday in UTC can still be today where the admin is.
    if day < now.date() - timedelta(days=1):
        raise ValueError("Choose today or a later date")
    if day > now.date() + MAX_AHEAD:
        raise ValueError("Choose a date within five years")
    return day


def _set_elsewhere(follow_up: FollowUp, shown_on: Target) -> dict[str, str] | None:
    """The page it was set on, if that is not the one showing it."""
    target, item_id = target_of(follow_up)
    if target is shown_on:
        return None
    label = "their request" if target.name == "quote" else f"quote #{item_id}"
    return {"href": target.path(item_id), "label": label}


async def panel(session: AsyncSession, name: str, item_id: int, now: datetime) -> dict[str, Any]:
    """What the Follow-up card on an item's page shows. A request and the
    quotes written for it are one sale, so each shows the others' too."""
    target = TARGETS[name]
    wanted = target.column == item_id
    if name == "quotation":
        request_id = select(Quote.quote_request_id).where(Quote.id == item_id).scalar_subquery()
        wanted = or_(wanted, FollowUp.quote_request_id == request_id)
    elif name == "quote":
        quotes = select(Quote.id).where(Quote.quote_request_id == item_id)
        wanted = or_(wanted, FollowUp.quote_id.in_(quotes))
    open_ones = (
        await session.execute(
            select(FollowUp)
            .where(wanted, FollowUp.done_at.is_(None))
            .order_by(FollowUp.due_on, FollowUp.id)
        )
    ).scalars()
    return {
        "target": name,
        "target_id": item_id,
        "open": [
            {"f": f, "late": is_late(f.due_on, now), "on": _set_elsewhere(f, target)}
            for f in open_ones
        ],
        "default_due": (now.date() + timedelta(days=DEFAULT_DAYS)).isoformat(),
    }


async def move_to_department(
    session: AsyncSession, name: str, item_id: int, department_id: int
) -> None:
    """Keep an inquiry's open follow-ups when it becomes a ticket: from then
    on its page is history, so they go to the department's."""
    target = TARGETS[name]
    await session.execute(
        update(FollowUp)
        .where(target.column == item_id, FollowUp.done_at.is_(None))
        .values({target.link: None, "department_id": department_id})
        .execution_options(synchronize_session=False)
    )


# Lists --------------------------------------------------------------------
#
# Each returns the rows to show, most pressing first, and how many there are.


def _row(target: str, item_id: int, kind: str, icon: str, **values: Any) -> dict[str, Any]:
    return {
        "href": TARGETS[target].path(item_id),
        "kind": kind,
        "icon": icon,
        "at": None,
        "late": False,
        **values,
    }


# Quotes that ended a sale without winning it, as the sales board counts them.
LOST = or_(Quote.status == "declined", and_(Quote.status == "withdrawn", Quote.lost_reason != ""))


def _joined(*parts: str) -> str:
    return " · ".join(part for part in parts if part)


async def _count(session: AsyncSession, query: Any) -> int:
    counted = query.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    return int((await session.execute(counted)).scalar_one())


def due_clause(now: datetime) -> Any:
    return and_(FollowUp.done_at.is_(None), FollowUp.due_on <= now.date())


async def open_follow_ups(
    session: AsyncSession, now: datetime, limit: int, *, due_only: bool = False
) -> dict[str, Any]:
    # A quote's department is joined through the quote.
    query = (
        select(FollowUp, QuoteRequest, ContactMessage, Quote, Department)
        .select_from(FollowUp)
        .outerjoin(QuoteRequest, QuoteRequest.id == FollowUp.quote_request_id)
        .outerjoin(ContactMessage, ContactMessage.id == FollowUp.contact_message_id)
        .outerjoin(Quote, Quote.id == FollowUp.quote_id)
        .outerjoin(
            Department,
            or_(Department.id == FollowUp.department_id, Department.id == Quote.department_id),
        )
        .where(due_clause(now) if due_only else FollowUp.done_at.is_(None))
        .order_by(FollowUp.due_on, FollowUp.id)
    )
    rows = []
    for follow_up, request, message, quote, dept in (
        await session.execute(query.limit(limit))
    ).all():
        target, item_id = target_of(follow_up)
        if request is not None:
            who, about = request.department_name, _joined("Quote request", request.contact_name)
        elif message is not None:
            who, about = message.name, _joined("Message", message.subject)
        elif quote is not None:
            who, about = dept.name, f"Quote #{quote.id} · {quote.title}"
        else:
            who, about = dept.name, "Department"
        rows.append(
            _row(
                target.name,
                item_id,
                "Follow-up",
                "calendar-clock",
                id=follow_up.id,
                title=follow_up.note or f"Follow up with {who}",
                about=f"{who} · {about}",
                late=is_late(follow_up.due_on, now),
                when=f"Due {follow_up.due_on.isoformat()}",
                day=follow_up.due_on.isoformat(),
            )
        )
    return {"rows": rows, "total": await _count(session, query)}


def _same_sale(target: Target) -> Any:
    """Follow-ups on the item, or on the other half of its sale: the request a
    quote answers, or the quotes written for a request."""
    own = target.column == target.model.id
    if target.model is Quote:
        # Never true for a quote without a request, whose link is NULL.
        return or_(own, FollowUp.quote_request_id == Quote.quote_request_id)
    if target.model is QuoteRequest:
        other = aliased(Quote)
        quotes = select(other.id).where(other.quote_request_id == QuoteRequest.id)
        return or_(own, FollowUp.quote_id.in_(quotes.correlate(QuoteRequest)))
    return own


def _no_open_follow_up(target: Target) -> Any:
    """One that has a date set is not quiet: it comes back on that date."""
    return (
        ~select(FollowUp.id)
        .where(_same_sale(target), FollowUp.done_at.is_(None))
        .correlate(target.model)
        .exists()
    )


def _last_done(target: Target) -> Any:
    return (
        select(func.max(FollowUp.done_at))
        .where(_same_sale(target))
        .correlate(target.model)
        .scalar_subquery()
    )


def _days_text(days: int) -> str:
    return "today" if days == 0 else "1 day" if days == 1 else f"{days} days"


async def gone_quiet(session: AsyncSession, now: datetime, limit: int) -> dict[str, Any]:
    """Answered inquiries and sent quotes nobody has touched for QUIET_DAYS,
    and sent quotes that expired or are about to, longest quiet first."""
    before = now - timedelta(days=QUIET_DAYS)
    found: list[tuple[datetime, dict[str, Any]]] = []
    total = 0
    for name, answered in (("quote", ("reviewed", "quoted")), ("contact", ("replied",))):
        target = TARGETS[name]
        model = target.model
        last_reply = (
            select(func.max(InquiryReply.created_at))
            .where(getattr(InquiryReply, target.link) == model.id)
            .correlate(model)
            .scalar_subquery()
        )
        # updated_at moves when its status or private notes are saved.
        since = func.greatest(
            model.updated_at,
            func.coalesce(last_reply, model.updated_at),
            func.coalesce(_last_done(target), model.updated_at),
        )
        query = (
            select(model, since)
            .where(
                model.status.in_(answered),
                model.ticket_id.is_(None),
                since <= before,
                _no_open_follow_up(target),
            )
            .order_by(since, model.id)
        )
        if name == "quote":
            # Its quote is what to watch once one has been sent, and a declined
            # one ends the sale unless another is being written.
            quoted = select(Quote.id).where(Quote.quote_request_id == model.id).correlate(model)
            query = query.where(
                ~quoted.where(Quote.status.in_(("sent", "accepted"))).exists(),
                or_(quoted.where(Quote.status == "draft").exists(), ~quoted.where(LOST).exists()),
            )
        total += await _count(session, query)
        for item, quiet_since in (await session.execute(query.limit(limit))).all():
            if name == "quote":
                row = _row(
                    name,
                    item.id,
                    "Quote request",
                    "receipt",
                    title=item.department_name,
                    about=_joined(item.contact_name, item.status.capitalize()),
                )
            else:
                row = _row(
                    name,
                    item.id,
                    "Message",
                    "mail",
                    title=item.subject,
                    about=_joined(item.name, item.organization),
                )
            row["when"] = f"Quiet for {_days_text((now - quiet_since).days)}"
            found.append((quiet_since, row))

    target = TARGETS["quotation"]
    since = func.greatest(Quote.sent_at, func.coalesce(_last_done(target), Quote.sent_at))
    query = (
        select(Quote, Department.name, since)
        .join(Department, Department.id == Quote.department_id)
        .where(
            Quote.status == "sent",
            or_(since <= before, Quote.valid_until <= now.date() + timedelta(days=EXPIRY_DAYS)),
            _no_open_follow_up(target),
        )
        .order_by(since, Quote.id)
    )
    total += await _count(session, query)
    for quote, dept_name, quiet_since in (await session.execute(query.limit(limit))).all():
        left = (quote.valid_until - now.date()).days if quote.valid_until else None
        if left is not None and left < 0:
            when = f"Expired {quote.valid_until.isoformat()}"
        elif left is not None and left <= EXPIRY_DAYS:
            when = f"Expires {quote.valid_until.isoformat()}"
        else:
            when = f"Quiet for {_days_text((now - quiet_since).days)}"
        row = _row(
            "quotation",
            quote.id,
            "Sent quote",
            "receipt",
            title=quote.title,
            about=f"{dept_name} · Quote #{quote.id}",
            when=when,
        )
        found.append((quiet_since, row))
    found.sort(key=lambda pair: pair[0])
    return {"rows": [row for _, row in found[:limit]], "total": total}


async def renewals(session: AsyncSession, now: datetime, limit: int) -> dict[str, Any]:
    """Plans that renew within RENEWAL_DAYS, or whose date has passed without
    being moved on. A follow-up on the department may be about anything, so it
    does not hide these."""
    query = (
        select(Department)
        .where(Department.plan_renews_on <= now.date() + timedelta(days=RENEWAL_DAYS))
        .order_by(Department.plan_renews_on, Department.id)
    )
    rows = []
    for dept in (await session.execute(query.limit(limit))).scalars():
        assert dept.plan_renews_on is not None  # NULL is never <= a date
        late = is_late(dept.plan_renews_on, now)
        row = _row(
            "department",
            dept.id,
            "Renewal",
            "refresh-cw",
            title=dept.name,
            about=dept.plan_name or "No plan name recorded",
            late=late,
            when=f"Due {dept.plan_renews_on.isoformat()}",
        )
        row["href"] += "#plan"
        rows.append(row)
    return {"rows": rows, "total": await _count(session, query)}
