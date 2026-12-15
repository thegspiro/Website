from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import select, update

from app.admin_auth import utcnow
from app.config import Settings, get_settings
from app.db import get_sessionmaker
from app.models import AdminAuditLog, EmailOutbox, Ticket, TicketMessage
from app.ticket_followup import (
    FollowUpRun,
    FollowUpState,
    follow_up_state,
    follow_up_tickets,
    resolve_note,
)
from tests.test_mail import mail_on  # noqa: F401
from tests.test_portal import PORTAL, _signed_in_customer, _write
from tests.test_ticket_tools import _admin

pytestmark = pytest.mark.integration


async def _quiet_ticket(
    client, *, days: float, status: str = "waiting_on_customer"  # noqa: ANN001
) -> tuple[dict, int]:
    me, _ = await _signed_in_customer(client)
    opened = await client.post(
        "/api/portal/tickets",
        json={"subject": "Backups fail", "body": "They fail every night"},
        headers=_write(me),
    )
    assert opened.status_code == 201, opened.text
    ticket_id = opened.json()["id"]
    await _set(ticket_id, status=status, last_activity_at=_ago(days), waiting_since=None)
    return me, ticket_id


def _ago(days: float) -> datetime:
    return (utcnow() - timedelta(days=days)).replace(microsecond=0)


async def _set(ticket_id: int, **values: object) -> None:
    async with get_sessionmaker()() as session:
        await session.execute(update(Ticket).where(Ticket.id == ticket_id).values(**values))
        await session.commit()


async def _get(ticket_id: int) -> Ticket:
    async with get_sessionmaker()() as session:
        ticket = await session.get(Ticket, ticket_id)
        assert ticket is not None
        return ticket


async def _run(settings: Settings | None = None, now: datetime | None = None) -> FollowUpRun:
    async with get_sessionmaker()() as session:
        return await follow_up_tickets(session, settings or get_settings(), now or utcnow())


async def _emails(kind: str) -> list[EmailOutbox]:
    async with get_sessionmaker()() as session:
        query = select(EmailOutbox).where(EmailOutbox.kind == kind).order_by(EmailOutbox.id)
        return list((await session.execute(query)).scalars())


async def _state(ticket_id: int) -> FollowUpState:
    async with get_sessionmaker()() as session:
        ticket = await session.get(Ticket, ticket_id)
        assert ticket is not None
        return await follow_up_state(session, get_settings(), ticket)


async def _reminder_email(ticket_id: int, **values: object) -> None:
    ticket = await _get(ticket_id)
    assert ticket.reminder_email_id is not None
    async with get_sessionmaker()() as session:
        await session.execute(
            update(EmailOutbox).where(EmailOutbox.id == ticket.reminder_email_id).values(**values)
        )
        await session.commit()


async def _actions() -> list[str]:
    async with get_sessionmaker()() as session:
        query = select(AdminAuditLog.action).order_by(AdminAuditLog.id)
        return [a for a in (await session.execute(query)).scalars() if a.startswith("ticket_")]


# Settings -------------------------------------------------------------------


def test_resolving_must_come_after_the_reminder() -> None:
    with pytest.raises(ValidationError):
        Settings(ticket_reminder_days=7, ticket_auto_resolve_days=7)
    with pytest.raises(ValidationError):
        Settings(ticket_reminder_days=10, ticket_auto_resolve_days=5)
    assert (
        Settings(ticket_reminder_days=10, ticket_auto_resolve_days=0).ticket_auto_resolve_days == 0
    )
    defaults = Settings()
    assert (defaults.ticket_reminder_days, defaults.ticket_auto_resolve_days) == (7, 14)


# Reminders ------------------------------------------------------------------


@pytest.mark.usefixtures("mail_on")
async def test_a_quiet_ticket_gets_one_reminder(
    client,  # noqa: ANN001
) -> None:
    _, ticket_id = await _quiet_ticket(client, days=8)
    before = await _get(ticket_id)

    assert await _run() == FollowUpRun(reminded=1, resolved=0)
    ticket = await _get(ticket_id)
    assert ticket.reminded_at is not None
    assert ticket.status == "waiting_on_customer"
    # The reminder is not activity: the quiet spell keeps counting.
    assert ticket.last_activity_at == before.last_activity_at
    sent = await _emails("ticket_reminder")
    assert [e.to_addr for e in sent] == ["chief@example.org"]
    assert ticket.reminder_email_id == sent[0].id
    assert f"/portal/tickets/{ticket_id}" in sent[0].body_text
    assert "They fail every night" not in sent[0].body_text
    resolve_on = ticket.reminded_at + timedelta(days=7)
    assert f"{resolve_on:%B} {resolve_on.day}, {resolve_on.year}" in sent[0].body_text
    assert await _actions() == ["ticket_reminded"]

    assert await _run() == FollowUpRun()
    assert len(await _emails("ticket_reminder")) == 1


@pytest.mark.usefixtures("mail_on")
async def test_tickets_not_quiet_long_enough_or_not_waiting_are_left_alone(
    client,  # noqa: ANN001
) -> None:
    _, recent = await _quiet_ticket(client, days=6)
    async with get_sessionmaker()() as session:
        dept_id = (await session.get(Ticket, recent)).department_id  # type: ignore[union-attr]
    others = []
    for status in ("new", "waiting_on_us", "resolved", "closed"):
        async with get_sessionmaker()() as session:
            ticket = Ticket(
                department_id=dept_id, subject=status, status=status, last_activity_at=_ago(30)
            )
            session.add(ticket)
            await session.commit()
            others.append(ticket.id)

    assert await _run() == FollowUpRun()
    for ticket_id in [recent, *others]:
        assert (await _get(ticket_id)).reminded_at is None
    assert await _emails("ticket_reminder") == []


async def test_no_email_set_up_still_reminds_and_resolves(client) -> None:  # noqa: ANN001
    _, ticket_id = await _quiet_ticket(client, days=20)
    assert await _run() == FollowUpRun(reminded=1)
    assert await _run(now=utcnow() + timedelta(days=7, minutes=1)) == FollowUpRun(resolved=1)
    assert (await _get(ticket_id)).status == "resolved"
    async with get_sessionmaker()() as session:
        assert (await session.execute(select(EmailOutbox))).first() is None


# Resolving ------------------------------------------------------------------


@pytest.mark.usefixtures("mail_on")
async def test_a_reminded_ticket_is_resolved_after_the_grace_period(
    client,  # noqa: ANN001
) -> None:
    me, ticket_id = await _quiet_ticket(client, days=30)
    assert await _run() == FollowUpRun(reminded=1)
    reminded_at = (await _get(ticket_id)).reminded_at
    assert reminded_at is not None

    # Until the email has actually gone out, the week has not started.
    assert await _run(now=reminded_at + timedelta(days=30)) == FollowUpRun()
    assert (await _state(ticket_id)).reminder == "queued"

    # Sent a day late: the department still gets the full week the reminder
    # promised, counted from when it went.
    await _reminder_email(ticket_id, sent_at=reminded_at + timedelta(days=1))
    assert await _run(now=reminded_at + timedelta(days=7, hours=23)) == FollowUpRun()
    assert (await _get(ticket_id)).status == "waiting_on_customer"

    later = reminded_at + timedelta(days=8)
    assert await _run(now=later) == FollowUpRun(resolved=1)
    ticket = await _get(ticket_id)
    assert ticket.status == "resolved"
    assert ticket.waiting_since is None
    assert ticket.last_activity_at == later
    sent = await _emails("ticket_auto_resolved")
    assert [e.to_addr for e in sent] == ["chief@example.org"]
    assert await _actions() == ["ticket_reminded", "ticket_auto_resolved"]

    detail = (await client.get(f"/api/portal/tickets/{ticket_id}", headers=PORTAL)).json()
    last = detail["messages"][-1]
    assert last["author_type"] == "admin"
    assert last["author_name"] == "The Logbook support"
    assert last["body"] == resolve_note(get_settings())

    # Nothing more happens to a resolved ticket.
    assert await _run(now=later + timedelta(days=30)) == FollowUpRun()

    # A reply reopens it.
    reply = await client.post(
        f"/api/portal/tickets/{ticket_id}/messages",
        json={"body": "Still broken"},
        headers=_write(me),
    )
    assert reply.status_code == 201 and reply.json()["status"] == "waiting_on_us"


@pytest.mark.usefixtures("mail_on")
async def test_a_reminder_email_that_was_not_delivered_stops_the_resolve(
    client,  # noqa: ANN001
) -> None:
    _, ticket_id = await _quiet_ticket(client, days=30)
    assert await _run() == FollowUpRun(reminded=1)
    await _reminder_email(ticket_id, gave_up_at=utcnow(), last_error="550 no such user")
    assert await _run(now=utcnow() + timedelta(days=60)) == FollowUpRun()
    assert (await _get(ticket_id)).status == "waiting_on_customer"
    assert await _state(ticket_id) == FollowUpState(
        "failed", (await _get(ticket_id)).reminded_at, None
    )

    await _admin(client)
    page = (await client.get(f"/admin/tickets/{ticket_id}")).text
    assert "Reminder email was not delivered" in page
    assert "Resolves automatically" not in page


@pytest.mark.usefixtures("mail_on")
async def test_a_reply_after_the_reminder_starts_a_new_spell(
    client,  # noqa: ANN001
) -> None:
    _, ticket_id = await _quiet_ticket(client, days=8)
    assert await _run() == FollowUpRun(reminded=1)
    first = (await _get(ticket_id)).reminded_at
    assert first is not None

    # The department replied and support answered, leaving it with them again.
    await _set(ticket_id, last_activity_at=first + timedelta(days=1))
    # Six quiet days into the new spell: the old reminder does not count, and
    # it is too early for a new one, so nothing is resolved.
    assert await _run(now=first + timedelta(days=7)) == FollowUpRun()
    assert await _run(now=first + timedelta(days=8, minutes=1)) == FollowUpRun(reminded=1)
    second = (await _get(ticket_id)).reminded_at
    assert second is not None and second > first
    assert (await _get(ticket_id)).status == "waiting_on_customer"
    assert len(await _emails("ticket_reminder")) == 2


@pytest.mark.usefixtures("mail_on")
async def test_an_admin_change_since_the_check_wins(
    client,  # noqa: ANN001
) -> None:
    _, ticket_id = await _quiet_ticket(client, days=30)
    assert await _run() == FollowUpRun(reminded=1)
    await _set(ticket_id, status="waiting_on_us")
    await _reminder_email(ticket_id, sent_at=utcnow())
    assert await _run(now=utcnow() + timedelta(days=8)) == FollowUpRun()
    assert (await _get(ticket_id)).status == "waiting_on_us"


async def test_turned_off_does_nothing(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:  # noqa: ANN001
    settings = get_settings()
    monkeypatch.setattr(settings, "ticket_auto_resolve_days", 0)
    _, ticket_id = await _quiet_ticket(client, days=60)
    assert await _run(settings) == FollowUpRun()
    assert (await _get(ticket_id)).reminded_at is None
    assert await _state(ticket_id) == FollowUpState()


async def test_many_quiet_tickets_are_all_handled(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:  # noqa: ANN001
    monkeypatch.setattr("app.ticket_followup.BATCH", 2)
    _, first = await _quiet_ticket(client, days=10)
    dept_id = (await _get(first)).department_id
    async with get_sessionmaker()() as session:
        for n in range(4):
            session.add(
                Ticket(
                    department_id=dept_id,
                    subject=f"Quiet {n}",
                    status="waiting_on_customer",
                    last_activity_at=_ago(10),
                )
            )
        await session.commit()
    assert await _run() == FollowUpRun(reminded=5)


# Admin page -----------------------------------------------------------------


async def test_the_admin_ticket_page_shows_the_resolve_date(client) -> None:  # noqa: ANN001
    _, ticket_id = await _quiet_ticket(client, days=8)
    assert await _run() == FollowUpRun(reminded=1)
    state = await _state(ticket_id)
    assert state.reminder == "not_emailed" and state.resolves_on is not None
    await _admin(client)
    page = (await client.get(f"/admin/tickets/{ticket_id}")).text
    assert (
        f"Resolves automatically {state.resolves_on:%Y-%m-%d} if they do not reply"
        " · reminder not emailed" in page
    )
    # A sentence-long badge, so it may wrap on a phone.
    assert '<span class="badge badge-long due">Resolves automatically' in page

    await _run(now=utcnow() + timedelta(days=8))
    page = (await client.get(f"/admin/tickets/{ticket_id}")).text
    assert "Resolves automatically" not in page
    assert "Support (automatic)" in page
    async with get_sessionmaker()() as session:
        count = len(
            list(
                (
                    await session.execute(
                        select(TicketMessage).where(TicketMessage.ticket_id == ticket_id)
                    )
                ).scalars()
            )
        )
    assert count == 2
