"""Follow-up on tickets that wait on the department.

A ticket in "waiting_on_customer" with no new message for
TICKET_REMINDER_DAYS gets one reminder email. If the department still has
not replied after TICKET_AUTO_RESOLVE_DAYS, and at least the difference
between the two settings has passed since the reminder reached them (the
email was sent or, with no email to send, the reminder was recorded),
support marks the ticket resolved with a short note in the conversation. A
reply from the department reopens a resolved ticket, so nothing is lost.

The quiet spell is counted from last_activity_at (the last message), and a
reminder counts only for the spell it was sent in. A reminder email the
mail worker gave up on stops the automatic resolve for that spell. The
worker runs this hourly; each ticket is locked and checked again before it
changes, so an admin or customer acting at the same moment always wins.

Tickets answered by email are left alone. The person's answers land in the
support mailbox and are added to the ticket by hand, so a quiet ticket here
does not mean that they have not replied.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.mail import email_only_contact, notify_ticket_auto_resolved, notify_ticket_reminder
from app.models import AdminAuditLog, EmailOutbox, Ticket, TicketMessage
from app.support import mark_waiting

WAITING = "waiting_on_customer"
BATCH = 100


@dataclass(frozen=True)
class FollowUpRun:
    reminded: int = 0
    resolved: int = 0


@dataclass(frozen=True)
class _Cutoffs:
    remind_before: datetime
    grace: timedelta


def followup_enabled(settings: Settings) -> bool:
    return settings.ticket_auto_resolve_days > 0


def _cutoffs(settings: Settings, now: datetime) -> _Cutoffs:
    grace = timedelta(days=settings.ticket_auto_resolve_days - settings.ticket_reminder_days)
    return _Cutoffs(
        remind_before=now - timedelta(days=settings.ticket_reminder_days),
        grace=grace,
    )


def _reminder_this_spell(ticket: Ticket) -> datetime | None:
    """The reminder sent since the last message, if there was one."""
    if ticket.reminded_at is None or ticket.reminded_at < ticket.last_activity_at:
        return None
    return ticket.reminded_at


def resolve_note(settings: Settings) -> str:
    return (
        f"We have not heard back on this ticket for {settings.ticket_auto_resolve_days} days, "
        "so we marked it resolved. If you still need help, reply here and the ticket "
        "will reopen."
    )


@dataclass(frozen=True)
class FollowUpState:
    """Where a ticket stands, for the worker and the admin ticket page.

    reminder is "" (none this spell), "queued" (email not sent yet), "sent",
    "failed" (the mail worker gave up), or "not_emailed" (email off or no
    contact who can sign in; the portal note is the only notice)."""

    reminder: str = ""
    reminded_at: datetime | None = None
    resolves_on: datetime | None = None


async def follow_up_state(
    session: AsyncSession, settings: Settings, ticket: Ticket
) -> FollowUpState:
    """None of resolves_on means it will not be resolved automatically as
    things stand: not waiting on the department, follow-up off, answered by
    email, or its reminder email failed."""
    if not followup_enabled(settings) or ticket.status != WAITING:
        return FollowUpState()
    if await email_only_contact(session, ticket) is not None:
        return FollowUpState()
    by_quiet = ticket.last_activity_at + timedelta(days=settings.ticket_auto_resolve_days)
    reminded = _reminder_this_spell(ticket)
    if reminded is None:
        return FollowUpState(resolves_on=by_quiet)
    grace = timedelta(days=settings.ticket_auto_resolve_days - settings.ticket_reminder_days)
    email = (
        await session.get(EmailOutbox, ticket.reminder_email_id, populate_existing=True)
        if ticket.reminder_email_id is not None
        else None
    )
    if email is None:
        return FollowUpState("not_emailed", reminded, max(by_quiet, reminded + grace))
    if email.sent_at is not None:
        return FollowUpState("sent", reminded, max(by_quiet, email.sent_at + grace))
    if email.gave_up_at is not None:
        return FollowUpState("failed", reminded, None)
    # Not sent yet: the earliest it could be, once the email goes out.
    return FollowUpState("queued", reminded, max(by_quiet, reminded + grace))


async def _candidates(session: AsyncSession, remind_before: datetime, after: int) -> list[int]:
    query = (
        select(Ticket.id)
        .where(
            Ticket.status == WAITING, Ticket.last_activity_at <= remind_before, Ticket.id > after
        )
        .order_by(Ticket.id)
        .limit(BATCH)
    )
    return list((await session.execute(query)).scalars())


async def _follow_up_one(
    session: AsyncSession, settings: Settings, ticket_id: int, now: datetime, cut: _Cutoffs
) -> str | None:
    ticket = (
        await session.execute(
            select(Ticket)
            .where(Ticket.id == ticket_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if ticket is None or ticket.status != WAITING or ticket.last_activity_at > cut.remind_before:
        return None
    if await email_only_contact(session, ticket) is not None:
        return None
    if _reminder_this_spell(ticket) is None:
        ticket.reminded_at = now
        session.add(
            AdminAuditLog(user_id=None, action="ticket_reminded", target=f"ticket:{ticket.id}")
        )
        resolve_on = max(
            ticket.last_activity_at + timedelta(days=settings.ticket_auto_resolve_days),
            now + cut.grace,
        )
        email = await notify_ticket_reminder(session, settings, ticket, resolve_on)
        if email is not None:
            await session.flush()
        ticket.reminder_email_id = email.id if email is not None else None
        return "reminded"
    state = await follow_up_state(session, settings, ticket)
    # A queued email has not reached the department yet, and a failed one
    # never will: either way the promised week has not started.
    if state.reminder not in ("sent", "not_emailed") or state.resolves_on is None:
        return None
    if state.resolves_on > now:
        return None
    session.add(
        TicketMessage(
            ticket_id=ticket.id,
            author_type="admin",
            admin_user_id=None,
            body=resolve_note(settings),
            created_at=now,
        )
    )
    ticket.status = "resolved"
    ticket.last_activity_at = now
    mark_waiting(ticket, now)
    session.add(
        AdminAuditLog(user_id=None, action="ticket_auto_resolved", target=f"ticket:{ticket.id}")
    )
    await notify_ticket_auto_resolved(session, settings, ticket)
    return "resolved"


async def follow_up_tickets(
    session: AsyncSession, settings: Settings, now: datetime
) -> FollowUpRun:
    """Send due reminders and resolve tickets past their time. Commits after
    each ticket, so one failure leaves the others done."""
    if not followup_enabled(settings):
        return FollowUpRun()
    now = now.replace(microsecond=0)
    cut = _cutoffs(settings, now)
    reminded = resolved = 0
    after = 0
    while True:
        ids = await _candidates(session, cut.remind_before, after)
        await session.commit()
        for ticket_id in ids:
            try:
                outcome = await _follow_up_one(session, settings, ticket_id, now, cut)
                await session.commit()
            except Exception:
                await session.rollback()
                logger.exception("ticket follow-up failed for ticket {}", ticket_id)
                continue
            if outcome == "reminded":
                reminded += 1
            elif outcome == "resolved":
                resolved += 1
        if len(ids) < BATCH:
            break
        after = ids[-1]
    if reminded or resolved:
        logger.info("ticket follow-up: {} reminded, {} resolved", reminded, resolved)
    return FollowUpRun(reminded=reminded, resolved=resolved)
