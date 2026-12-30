"""Email through Google Workspace (or any SMTP server).

Requests never talk to the mail server. They add a row to email_outbox in
the same transaction as the change the email is about, so an email goes out
exactly when that change is saved; the worker sends waiting rows every
minute and retries failures with a growing delay.

Emails to departments say that something happened and link to the portal;
they never include the message itself, since tickets can hold details a
department would not want sitting in an inbox. The exception is someone who
wrote in through a public form and has no portal sign-in: email is the only
way to reach them, so they get the reply itself.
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
from sqlalchemy import Select, and_, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import utcnow
from app.config import Settings
from app.models import (
    AdminUser,
    ContactMessage,
    CustomerInvite,
    CustomerUser,
    Department,
    EmailOutbox,
    InquiryReply,
    QuoteRequest,
    Ticket,
    TicketMessage,
)

MAX_ATTEMPTS = 8
BATCH = 20
# How long a claimed row is left alone before another run may try it again.
LEASE = timedelta(minutes=10)
# A ticket reply sent in full to a contact who has no portal sign-in.
FULL_REPLY = "support_reply_full"
# A reply to someone who used a public form, before there is a ticket.
INQUIRY_REPLY = "inquiry_reply"
# How much of the first message is quoted under a reply.
QUOTED_CHARS = 2000

Sender = Callable[[Settings, EmailOutbox], None]


def mail_enabled(settings: Settings) -> bool:
    return bool(settings.smtp_host and settings.mail_from)


def one_line(text: str, limit: int = 150) -> str:
    """Header-safe text: no line breaks, bounded length."""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


async def queue_email(
    session: AsyncSession,
    settings: Settings,
    to: str,
    subject: str,
    body: str,
    kind: str,
    *,
    customer: CustomerUser | None = None,
    in_reply_to: str | None = None,
) -> EmailOutbox | None:
    """Add an email to the outbox. Does nothing when email is not set up or
    there is nobody to send to, and returns the queued row otherwise. The
    caller commits.

    Pass `customer` for email to a department contact: the worker then
    checks they can still sign in just before sending, so a contact disabled
    after the notice was queued never gets it."""
    if not mail_enabled(settings) or not to:
        return None
    row = EmailOutbox(
        customer_user_id=customer.id if customer else None,
        to_addr=to,
        subject=one_line(subject),
        body_text=body,
        kind=kind,
        message_id=make_msgid(domain=settings.mail_from.rsplit("@", 1)[-1]),
        in_reply_to=in_reply_to,
        next_attempt_at=utcnow().replace(microsecond=0),
    )
    session.add(row)
    return row


def reading_enabled(settings: Settings) -> bool:
    """Whether emailed answers are read from the support mailbox."""
    return bool(settings.imap_host and imap_login(settings)[0])


def imap_login(settings: Settings) -> tuple[str, str]:
    return (
        settings.imap_username or settings.smtp_username,
        settings.imap_password or settings.smtp_password,
    )


def support_inbox(settings: Settings) -> str:
    return settings.mail_notify_to or settings.mail_from


# What the alert about a new inquiry is called, and the page it links to.
NEW_REQUEST = {
    "quote": ("quote request", "quotes", "quote_request_received"),
    "contact": ("contact message", "contacts", "contact_message_received"),
}


async def notify_new_request(
    session: AsyncSession, settings: Settings, kind: str, item_id: int, department: str
) -> None:
    """Tell the support inbox about a new quote request or contact message
    from the public site, so a lead is answered quickly. Like the ticket
    notices it carries no message text: the details stay behind sign-in."""
    what, path, email_kind = NEW_REQUEST[kind]
    link = f"{settings.public_base_url}/admin/{path}/{item_id}"
    await queue_email(
        session,
        settings,
        support_inbox(settings),
        f"New {what} from {department}",
        f"A new {what} arrived from the website.\n\nOpen it in admin:\n{link}\n",
        email_kind,
    )


async def forget_new_request_alerts(session: AsyncSession, items: list[tuple[str, int]]) -> None:
    """Remove the alerts about these (kind, id) inquiries, which name the
    sender, sent or not. The caller commits.

    An alert is found by the link that ends it, whatever the site address was
    then. The ids are read first, so only those rows are locked."""
    if not items:
        return
    matches = []
    for kind, item_id in items:
        _, path, email_kind = NEW_REQUEST[kind]
        ending = f"/admin/{path}/{item_id}\n"
        matches.append(and_(EmailOutbox.kind == email_kind, EmailOutbox.body_text.endswith(ending)))
    ids = list((await session.execute(select(EmailOutbox.id).where(or_(*matches)))).scalars())
    if ids:
        await session.execute(delete(EmailOutbox).where(EmailOutbox.id.in_(ids)))


async def notify_ticket_opened(
    session: AsyncSession, settings: Settings, ticket: Ticket, department: Department
) -> None:
    link = f"{settings.public_base_url}/admin/tickets/{ticket.id}"
    await queue_email(
        session,
        settings,
        support_inbox(settings),
        f"[Ticket #{ticket.id}] New: {ticket.subject}",
        f"{department.name} opened ticket #{ticket.id}: {one_line(ticket.subject)}\n\n"
        f"Open it in admin:\n{link}\n",
        "ticket_opened",
    )


def in_mailbox(settings: Settings, address: str) -> bool:
    """Whether this address is the mailbox answers are read from. An answer
    that arrived there needs no alert sent to the same place."""
    own = {settings.mail_from.lower(), imap_login(settings)[0].lower()}
    return address.lower() in own


async def notify_inquiry_answered(
    session: AsyncSession, settings: Settings, kind: str, item_id: int
) -> None:
    """Someone answered a reply by email, before there is a ticket."""
    if in_mailbox(settings, support_inbox(settings)):
        return
    what, path = ("quote request", "quotes") if kind == "quote" else ("message", "contacts")
    link = f"{settings.public_base_url}/admin/{path}/{item_id}"
    await queue_email(
        session,
        settings,
        support_inbox(settings),
        f"New answer on {what} #{item_id}",
        f"Someone answered your reply on {what} #{item_id}.\n\nOpen it in admin:\n{link}\n",
        "inquiry_answered",
    )


async def notify_customer_replied(
    session: AsyncSession,
    settings: Settings,
    ticket: Ticket,
    department: Department,
    *,
    by_email: bool = False,
) -> None:
    """To whoever handles the ticket, or the support inbox when nobody does."""
    to = support_inbox(settings)
    if ticket.assignee_id is not None:
        owner = await session.get(AdminUser, ticket.assignee_id)
        if owner is not None and owner.is_active:
            to = owner.email
    if by_email and in_mailbox(settings, to):
        return
    link = f"{settings.public_base_url}/admin/tickets/{ticket.id}"
    await queue_email(
        session,
        settings,
        to,
        f"[Ticket #{ticket.id}] Reply: {ticket.subject}",
        f"{department.name} replied on ticket #{ticket.id}: {one_line(ticket.subject)}\n\n"
        f"Open it in admin:\n{link}\n",
        "customer_replied",
    )


def can_sign_in(user: CustomerUser | None) -> bool:
    return user is not None and user.is_active and user.password_hash is not None


async def _ticket_contact(session: AsyncSession, ticket: Ticket) -> CustomerUser | None:
    """The contact who opened the ticket, or the department's primary contact
    if that person can no longer sign in."""
    if ticket.opened_by is not None:
        opener = await session.get(CustomerUser, ticket.opened_by)
        if can_sign_in(opener):
            return opener
    return await contact_for_department(session, ticket.department_id)


async def contact_for_department(session: AsyncSession, department_id: int) -> CustomerUser | None:
    """The department's primary contact, if they can sign in. Other contacts
    are never emailed in their place."""
    return (
        await session.execute(
            select(CustomerUser)
            .where(
                CustomerUser.department_id == department_id,
                CustomerUser.is_primary.is_(True),
                CustomerUser.is_active.is_(True),
                CustomerUser.password_hash.is_not(None),
            )
            .order_by(CustomerUser.id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def email_only_contact(session: AsyncSession, ticket: Ticket) -> CustomerUser | None:
    """The person to answer by email instead of in the portal, if this ticket
    has one: it came from a public form, and the person who wrote in has
    never set up a portal sign-in. Someone who had one and is being reset
    keeps getting notices only."""
    if ticket.opened_by is None:
        return None
    contact = await session.get(CustomerUser, ticket.opened_by)
    if contact is None or not contact.is_active or contact.password_hash is not None:
        return None
    from_form, had_sign_in = (
        await session.execute(
            select(
                or_(
                    exists().where(QuoteRequest.ticket_id == ticket.id),
                    exists().where(ContactMessage.ticket_id == ticket.id),
                ),
                exists().where(
                    CustomerInvite.user_id == contact.id, CustomerInvite.used_at.is_not(None)
                ),
            )
        )
    ).one()
    return contact if from_form and not had_sign_in else None


SIGN_OFF = "--\nThe Logbook support\nReply to this email to answer us.\n"


async def email_inquiry_reply(
    session: AsyncSession, settings: Settings, item: QuoteRequest | ContactMessage, body: str
) -> EmailOutbox | None:
    """Email a reply to someone who used a public form."""
    if isinstance(item, QuoteRequest):
        subject = f"[Request #{item.id}] Your quote request for {item.department_name}"
        link = InquiryReply.quote_request_id
    else:
        subject = f"[Message #{item.id}] Re: {item.subject}"
        link = InquiryReply.contact_message_id
    previous = select(InquiryReply.email_id).where(link == item.id)
    text = f"{body}\n\n{SIGN_OFF}"
    original = item.message.strip()
    if original:
        if len(original) > QUOTED_CHARS:
            original = original[:QUOTED_CHARS] + "…"
        quoted = "\n".join(f"> {line}".rstrip() for line in original.splitlines())
        text += f"\nOn {long_date(item.created_at)} you wrote:\n{quoted}\n"
    return await queue_email(
        session,
        settings,
        item.email,
        subject,
        text,
        INQUIRY_REPLY,
        in_reply_to=await _last_message_id(session, previous),
    )


async def _last_message_id(
    session: AsyncSession, email_ids: Select[tuple[int | None]]
) -> str | None:
    """The Message-ID of the newest of these emails."""
    query = (
        select(EmailOutbox.message_id)
        .where(EmailOutbox.id.in_(email_ids), EmailOutbox.message_id.is_not(None))
        .order_by(EmailOutbox.id.desc())
        .limit(1)
    )
    return (await session.execute(query)).scalar_one_or_none()


async def notify_support_replied(
    session: AsyncSession, settings: Settings, ticket: Ticket, body: str
) -> EmailOutbox | None:
    """Tell the contact about a reply. Returns the email only when it carries
    the whole reply, because the contact has no portal sign-in."""
    email_only = await email_only_contact(session, ticket)
    if email_only is not None:
        return await queue_email(
            session,
            settings,
            email_only.email,
            f"[Ticket #{ticket.id}] {ticket.subject}",
            f"{body}\n\n{SIGN_OFF}",
            FULL_REPLY,
            customer=email_only,
            in_reply_to=await _last_message_id(
                session, select(TicketMessage.email_id).where(TicketMessage.ticket_id == ticket.id)
            ),
        )
    contact = await _ticket_contact(session, ticket)
    if contact is None:
        return None
    link = f"{settings.public_base_url}/portal/tickets/{ticket.id}"
    await queue_email(
        session,
        settings,
        contact.email,
        f"[Ticket #{ticket.id}] New reply: {ticket.subject}",
        f"Hello {contact.name},\n\n"
        f"The Logbook support replied to your ticket #{ticket.id}, "
        f'"{one_line(ticket.subject)}".\n\n'
        f"Read the reply and answer it here:\n{link}\n\n"
        "To protect your department's privacy, we don't put replies in email.\n\n"
        "The Logbook support\n",
        "support_replied",
        customer=contact,
    )
    return None


def long_date(value: datetime) -> str:
    """December 26, 2026: no zero padding and no locale."""
    return f"{value:%B} {value.day}, {value.year}"


async def notify_ticket_reminder(
    session: AsyncSession, settings: Settings, ticket: Ticket, resolve_on: datetime
) -> EmailOutbox | None:
    """Queue the reminder; returns the outbox row, or None when no email will
    go (email off, or no contact who can sign in)."""
    contact = await _ticket_contact(session, ticket)
    if contact is None:
        return None
    link = f"{settings.public_base_url}/portal/tickets/{ticket.id}"
    return await queue_email(
        session,
        settings,
        contact.email,
        f"[Ticket #{ticket.id}] Waiting for your reply: {ticket.subject}",
        f"Hello {contact.name},\n\n"
        f"The Logbook support is waiting for your reply on ticket #{ticket.id}, "
        f'"{one_line(ticket.subject)}".\n\n'
        f"If we don't hear back by {long_date(resolve_on)}, we'll mark the ticket "
        "resolved. You can still reply after that, and the ticket will reopen.\n\n"
        f"Reply here:\n{link}\n\n"
        "The Logbook support\n",
        "ticket_reminder",
        customer=contact,
    )


async def notify_ticket_auto_resolved(
    session: AsyncSession, settings: Settings, ticket: Ticket
) -> None:
    contact = await _ticket_contact(session, ticket)
    if contact is None:
        return
    link = f"{settings.public_base_url}/portal/tickets/{ticket.id}"
    await queue_email(
        session,
        settings,
        contact.email,
        f"[Ticket #{ticket.id}] Resolved: {ticket.subject}",
        f"Hello {contact.name},\n\n"
        f"We haven't heard back on ticket #{ticket.id}, "
        f'"{one_line(ticket.subject)}", so we marked it resolved.\n\n'
        f"If you still need help, reply here and the ticket will reopen:\n{link}\n\n"
        "The Logbook support\n",
        "ticket_auto_resolved",
        customer=contact,
    )


def smtp_address(address: str) -> str:
    """An internationalized domain in its ASCII (IDNA) form, so the relay
    needs SMTPUTF8 only when the part before the @ is not ASCII."""
    local, _, domain = address.rpartition("@")
    if not local or domain.isascii():
        return address
    try:
        return f"{local}@{domain.encode('idna').decode('ascii')}"
    except UnicodeError:
        return address


def send_smtp(settings: Settings, row: EmailOutbox) -> None:
    message = EmailMessage()
    message["From"] = formataddr((settings.mail_from_name, settings.mail_from))
    message["To"] = smtp_address(row.to_addr)
    message["Subject"] = row.subject
    message["Message-ID"] = row.message_id or make_msgid(
        domain=settings.mail_from.rsplit("@", 1)[-1]
    )
    if row.in_reply_to:
        message["In-Reply-To"] = row.in_reply_to
        message["References"] = row.in_reply_to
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


async def _reroute_if_owner_disabled(
    session: AsyncSession, settings: Settings, row: EmailOutbox
) -> None:
    """A reply alert queued for a ticket's owner goes to the support inbox
    instead if that admin was disabled before it was sent."""
    inbox = support_inbox(settings)
    if row.to_addr == inbox:
        return
    admins = (
        await session.execute(select(AdminUser.is_active).where(AdminUser.email == row.to_addr))
    ).scalars()
    flags = list(admins)
    if flags and not any(flags):
        row.to_addr = inbox


def _retry_delay(attempts: int) -> timedelta:
    # 1, 2, 4 ... minutes, at most an hour.
    return timedelta(minutes=min(60, 2 ** (attempts - 1)))


async def _claim(session: AsyncSession, now: datetime) -> list[int]:
    """Take up to BATCH due rows in a short transaction.

    READ COMMITTED locks only the rows read, not the gaps between them, so a
    request adding a notice is never held up; skip_locked and the lease
    (next_attempt_at moved ahead) keep two workers off the same row."""
    await session.connection(execution_options={"isolation_level": "READ COMMITTED"})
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
    for row in rows:
        row.attempts += 1
        row.next_attempt_at = now + LEASE
    ids = [row.id for row in rows]
    await session.commit()
    return ids


async def _forget_deleted_inquiries(session: AsyncSession) -> None:
    """Remove finished replies whose inquiry was deleted while they waited.

    They hold the person's address and message, so they go once they have been
    sent or given up on. The ids are read first: deleting by id locks only
    those rows, not the whole outbox."""
    ids = list(
        (
            await session.execute(
                select(EmailOutbox.id).where(
                    EmailOutbox.kind == INQUIRY_REPLY,
                    or_(EmailOutbox.sent_at.is_not(None), EmailOutbox.gave_up_at.is_not(None)),
                    ~exists().where(InquiryReply.email_id == EmailOutbox.id),
                    ~exists().where(TicketMessage.email_id == EmailOutbox.id),
                )
            )
        ).scalars()
    )
    if ids:
        await session.execute(delete(EmailOutbox).where(EmailOutbox.id.in_(ids)))
        logger.info("removed {} email(s) of deleted inquiries", len(ids))
    await session.commit()


async def send_pending(
    session: AsyncSession, settings: Settings, now: datetime, sender: Sender = send_smtp
) -> tuple[int, int]:
    """Send what is due. Returns (sent, failed this round).

    No transaction is open while talking to the mail server: rows are claimed
    and committed first, and each result is saved in its own short commit."""
    if not mail_enabled(settings):
        return 0, 0
    sent = failed = 0
    for row_id in await _claim(session, now):
        row = await session.get(EmailOutbox, row_id, populate_existing=True)
        if row is None:
            continue
        if row.kind == "customer_replied":
            await _reroute_if_owner_disabled(session, settings, row)
        if row.customer_user_id is not None:
            contact = await session.get(CustomerUser, row.customer_user_id)
            if row.kind == FULL_REPLY:
                allowed = contact is not None and contact.is_active
                reason = "Not sent: the contact was disabled"
            else:
                allowed = can_sign_in(contact)
                reason = "Not sent: the contact can no longer sign in"
            if not allowed:
                row.gave_up_at = now
                row.last_error = reason
                await session.commit()
                continue
        await session.commit()  # end the read transaction before the network call
        try:
            await asyncio.to_thread(sender, settings, row)
        except Exception as exc:  # noqa: BLE001 - one odd address must not stop the rest
            failed += 1
            row = await session.get(
                EmailOutbox, row_id, populate_existing=True, with_for_update=True
            )
            if row is None:  # deleted with its inquiry in the meantime
                await session.commit()
                continue
            row.last_error = one_line(f"{type(exc).__name__}: {exc}", 255)
            if row.attempts >= MAX_ATTEMPTS:
                row.gave_up_at = now
                logger.error("email {} ({}) gave up: {}", row.id, row.kind, row.last_error)
            else:
                row.next_attempt_at = now + _retry_delay(row.attempts)
                logger.warning("email {} ({}) failed: {}", row.id, row.kind, row.last_error)
        else:
            sent += 1
            row = await session.get(
                EmailOutbox, row_id, populate_existing=True, with_for_update=True
            )
            if row is None:
                await session.commit()
                continue
            row.sent_at = now
            row.last_error = ""
        await session.commit()
    await _forget_deleted_inquiries(session)
    if sent:
        logger.info("sent {} email(s)", sent)
    return sent, failed


def delivery_text(email: EmailOutbox | None) -> str:
    """What became of an email, for the admin page beside the reply it
    carried."""
    if email is None:
        return ""
    if email.sent_at is not None:
        return f"Emailed to {email.to_addr}"
    if email.gave_up_at is not None:
        return f"Not delivered to {email.to_addr}: {email.last_error}"
    if email.last_error:
        return f"Trying again to email {email.to_addr}: {email.last_error}"
    return f"Waiting to be emailed to {email.to_addr}"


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
    # Rows that gave up are kept, so an old failure stops asking for attention
    # after a week.
    gave_up_lately = (
        await session.execute(
            select(func.count())
            .select_from(EmailOutbox)
            .where(EmailOutbox.gave_up_at >= utcnow() - timedelta(days=7))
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
        "gave_up_lately": gave_up_lately,
        "last_error": last_error or "",
    }
