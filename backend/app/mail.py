"""Email through Google Workspace (or any SMTP server).

Requests never talk to the mail server. They add a row to email_outbox in
the same transaction as the change the email is about, so an email goes out
exactly when that change is saved; the worker sends waiting rows every
minute and retries failures with a growing delay.

Emails to departments say that something happened and link to the portal;
they never include the message itself, since tickets can hold details a
department would not want sitting in an inbox.
"""

from __future__ import annotations

import asyncio
import smtplib
import ssl
from collections.abc import Callable
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import utcnow
from app.config import Settings
from app.models import AdminUser, CustomerUser, Department, EmailOutbox, Ticket

MAX_ATTEMPTS = 8
BATCH = 20

Sender = Callable[[Settings, EmailOutbox], None]


def mail_enabled(settings: Settings) -> bool:
    return bool(settings.smtp_host and settings.mail_from)


def _one_line(text: str, limit: int = 150) -> str:
    """Header-safe text: no line breaks, bounded length."""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


async def queue_email(
    session: AsyncSession, settings: Settings, to: str, subject: str, body: str, kind: str
) -> bool:
    """Add an email to the outbox. Does nothing when email is not set up or
    there is nobody to send to. The caller commits."""
    if not mail_enabled(settings) or not to:
        return False
    session.add(
        EmailOutbox(
            to_addr=to,
            subject=_one_line(subject),
            body_text=body,
            kind=kind,
            next_attempt_at=utcnow().replace(microsecond=0),
        )
    )
    return True


def _support_inbox(settings: Settings) -> str:
    return settings.mail_notify_to or settings.mail_from


async def notify_ticket_opened(
    session: AsyncSession, settings: Settings, ticket: Ticket, department: Department
) -> None:
    link = f"{settings.public_base_url}/admin/tickets/{ticket.id}"
    await queue_email(
        session,
        settings,
        _support_inbox(settings),
        f"[Ticket #{ticket.id}] New: {ticket.subject}",
        f"{department.name} opened ticket #{ticket.id}: {_one_line(ticket.subject)}\n\n"
        f"Open it in admin:\n{link}\n",
        "ticket_opened",
    )


async def notify_customer_replied(
    session: AsyncSession, settings: Settings, ticket: Ticket, department: Department
) -> None:
    """To whoever handles the ticket, or the support inbox when nobody does."""
    to = _support_inbox(settings)
    if ticket.assignee_id is not None:
        owner = await session.get(AdminUser, ticket.assignee_id)
        if owner is not None and owner.is_active:
            to = owner.email
    link = f"{settings.public_base_url}/admin/tickets/{ticket.id}"
    await queue_email(
        session,
        settings,
        to,
        f"[Ticket #{ticket.id}] Reply: {ticket.subject}",
        f"{department.name} replied on ticket #{ticket.id}: {_one_line(ticket.subject)}\n\n"
        f"Open it in admin:\n{link}\n",
        "customer_replied",
    )


async def _ticket_contact(session: AsyncSession, ticket: Ticket) -> CustomerUser | None:
    """The contact who opened the ticket, or the department's primary contact
    if that person can no longer sign in."""

    def can_sign_in(user: CustomerUser | None) -> bool:
        return user is not None and user.is_active and user.password_hash is not None

    if ticket.opened_by is not None:
        opener = await session.get(CustomerUser, ticket.opened_by)
        if can_sign_in(opener):
            return opener
    primary = (
        await session.execute(
            select(CustomerUser)
            .where(
                CustomerUser.department_id == ticket.department_id,
                CustomerUser.is_active.is_(True),
                CustomerUser.password_hash.is_not(None),
            )
            .order_by(CustomerUser.is_primary.desc(), CustomerUser.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    return primary


async def notify_support_replied(session: AsyncSession, settings: Settings, ticket: Ticket) -> None:
    contact = await _ticket_contact(session, ticket)
    if contact is None:
        return
    link = f"{settings.public_base_url}/portal/tickets/{ticket.id}"
    await queue_email(
        session,
        settings,
        contact.email,
        f"[Ticket #{ticket.id}] New reply: {ticket.subject}",
        f"Hello {contact.name},\n\n"
        f"The Logbook support replied to your ticket #{ticket.id}, "
        f'"{_one_line(ticket.subject)}".\n\n'
        f"Read the reply and answer it here:\n{link}\n\n"
        "For your department's privacy, replies are not included in email.\n\n"
        "The Logbook support\n",
        "support_replied",
    )


def send_smtp(settings: Settings, row: EmailOutbox) -> None:
    message = EmailMessage()
    message["From"] = formataddr((settings.mail_from_name, settings.mail_from))
    message["To"] = row.to_addr
    message["Subject"] = row.subject
    message["Message-ID"] = make_msgid(domain=settings.mail_from.rsplit("@", 1)[-1])
    message.set_content(row.body_text)
    context = ssl.create_default_context()
    timeout = settings.smtp_timeout_seconds
    if settings.smtp_port == 465:
        client: smtplib.SMTP = smtplib.SMTP_SSL(
            settings.smtp_host, settings.smtp_port, timeout=timeout, context=context
        )
    else:
        client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=timeout)
    with client:
        if settings.smtp_port != 465:
            client.starttls(context=context)
        if settings.smtp_username:
            client.login(settings.smtp_username, settings.smtp_password)
        client.send_message(message)


def _retry_delay(attempts: int) -> timedelta:
    # 1, 2, 4 ... minutes, at most an hour.
    return timedelta(minutes=min(60, 2 ** (attempts - 1)))


async def send_pending(
    session: AsyncSession, settings: Settings, now: datetime, sender: Sender = send_smtp
) -> tuple[int, int]:
    """Send what is due. Returns (sent, failed this round)."""
    if not mail_enabled(settings):
        return 0, 0
    rows = list(
        (
            await session.execute(
                select(EmailOutbox)
                .where(
                    EmailOutbox.sent_at.is_(None),
                    EmailOutbox.gave_up_at.is_(None),
                    EmailOutbox.next_attempt_at <= now,
                )
                .order_by(EmailOutbox.id)
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    sent = failed = 0
    for row in rows:
        row.attempts += 1
        try:
            await asyncio.to_thread(sender, settings, row)
        except (smtplib.SMTPException, OSError, ValueError) as exc:
            failed += 1
            row.last_error = _one_line(f"{type(exc).__name__}: {exc}", 255)
            if row.attempts >= MAX_ATTEMPTS:
                row.gave_up_at = now
                logger.error("email {} to {} gave up: {}", row.id, row.kind, row.last_error)
            else:
                row.next_attempt_at = now + _retry_delay(row.attempts)
                logger.warning("email {} ({}) failed: {}", row.id, row.kind, row.last_error)
        else:
            sent += 1
            row.sent_at = now
            row.last_error = ""
    await session.commit()
    if sent:
        logger.info("sent {} email(s)", sent)
    return sent, failed


async def outbox_status(session: AsyncSession, settings: Settings) -> dict[str, object]:
    waiting = (
        await session.execute(
            select(func.count())
            .select_from(EmailOutbox)
            .where(EmailOutbox.sent_at.is_(None), EmailOutbox.gave_up_at.is_(None))
        )
    ).scalar_one()
    gave_up = (
        await session.execute(
            select(func.count()).select_from(EmailOutbox).where(EmailOutbox.gave_up_at.is_not(None))
        )
    ).scalar_one()
    last_error = (
        await session.execute(
            select(EmailOutbox.last_error)
            .where(EmailOutbox.last_error != "")
            .order_by(EmailOutbox.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return {
        "enabled": mail_enabled(settings),
        "waiting": waiting,
        "gave_up": gave_up,
        "last_error": last_error or "",
    }
