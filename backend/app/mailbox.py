"""Reading people's emailed answers from the support mailbox.

The worker looks at new mail in the mailbox's INBOX every few minutes and
adds answers to the conversation they belong to. It works the way help desks
usually do:

- An answer is matched by the Message-ID of the email it replies to, which
  mail programs copy into In-Reply-To and References. Those ids are random,
  so knowing one shows that the sender saw our email. When a mail program
  drops them, the tag in the subject is used, but only for people who wrote
  in through a public form and only from the address we have for them.
- An automatic reply (out of office) is added without changing the status:
  the person has not answered yet.
- A returned email marks the reply it carried as not delivered.
- Each email is added once, however often the mailbox is read.
- Anything else is left alone: only its headers are read, and nothing about
  it is stored.

The mailbox is opened read-only, so nothing is marked read, moved or deleted.
"""

from __future__ import annotations

import asyncio
import hashlib
import imaplib
import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage, Message
from email.utils import parseaddr
from html.parser import HTMLParser
from typing import Protocol

from loguru import logger
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import utcnow
from app.config import Settings
from app.github_sync import record_job
from app.mail import (
    FULL_REPLY,
    INQUIRY_REPLY,
    email_only_contact,
    imap_login,
    in_mailbox,
    notify_customer_replied,
    notify_inquiry_answered,
    one_line,
)
from app.models import (
    AdminAuditLog,
    ContactMessage,
    CustomerUser,
    Department,
    EmailOutbox,
    InboundEmail,
    InquiryReply,
    QuoteRequest,
    SyncState,
    Ticket,
    TicketMessage,
)
from app.support import mark_waiting

READ_JOB = "read-email"
READ_EVERY_SECONDS = 120
# How far back the first read looks, for answers that arrived before it.
FIRST_READ_DAYS = 7
BATCH = 200
# Bigger emails are noted in the conversation without being downloaded.
MAX_BYTES = 30 * 1024 * 1024
MAX_CHARS = 10000
MAX_REFERENCES = 50
HEADER_FIELDS = (
    "FROM SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES AUTO-SUBMITTED PRECEDENCE "
    "X-AUTOREPLY CONTENT-TYPE"
)

# Emails to customers, whose answers belong in a conversation. A reply to an
# alert that was sent to support does not.
TICKET_KINDS = (FULL_REPLY, "support_replied", "ticket_reminder", "ticket_auto_resolved")

ID_RE = re.compile(r"<[^<>\s]{1,250}>")
TICKET_TAG_RE = re.compile(r"\[Ticket #([0-9]{1,9})\]")
TAG_RE = re.compile(r"\[(Ticket|Request|Message) #([0-9]{1,9})\]")


class MailboxError(Exception):
    """The mailbox could not be read; the text is shown on the dashboard."""


@dataclass(frozen=True)
class NewMail:
    uid: int
    size: int
    headers: bytes


@dataclass(frozen=True)
class Listing:
    validity: int
    mails: list[NewMail]
    # The highest uid this read covered; the next one starts after it.
    upto: int


class Mailbox(Protocol):
    def list_new(self, validity: int, after: int) -> Listing: ...

    def fetch(self, uid: int) -> bytes | None: ...

    def close(self) -> None: ...


# The IMAP side -------------------------------------------------------------------


class ImapMailbox:
    """INBOX over TLS, opened read-only."""

    def __init__(self, settings: Settings) -> None:
        self._conn = imaplib.IMAP4_SSL(
            settings.imap_host,
            settings.imap_port,
            ssl_context=ssl.create_default_context(),
            timeout=settings.smtp_timeout_seconds,
        )
        try:
            try:
                self._conn.login(*imap_login(settings))
            except imaplib.IMAP4.error as exc:
                raise MailboxError(f"The mailbox refused the sign-in: {_error_text(exc)}") from exc
            self._ok(self._conn.select("INBOX", readonly=True))
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _ok(answer: tuple[str, list]) -> list:
        status, data = answer
        if status != "OK":
            raise MailboxError(f"The mailbox answered {status}")
        return data

    def _number(self, name: str) -> int:
        _, data = self._conn.response(name)
        return int(data[0]) if data and data[0] else 0

    def _search(self, *criteria: str) -> list[int]:
        data = self._ok(self._conn.uid("SEARCH", *criteria))
        return sorted(int(uid) for uid in (data[0] or b"").split())

    def list_new(self, validity: int, after: int) -> Listing:
        current, uid_next = self._number("UIDVALIDITY"), self._number("UIDNEXT")
        if current == validity:
            # "n:*" always includes the newest message, even one below n.
            uids = [uid for uid in self._search("UID", f"{after + 1}:*") if uid > after]
        else:
            # A first read, or a mailbox that was rebuilt and renumbered.
            after = 0
            since = utcnow() - timedelta(days=FIRST_READ_DAYS)
            uids = self._search("SINCE", since.strftime("%d-%b-%Y"))
        batch = uids[:BATCH]
        if len(uids) > BATCH:
            upto = batch[-1]
        else:
            upto = max([after, uid_next - 1, *batch])
        return Listing(current, self._headers(batch), upto)

    def _headers(self, uids: list[int]) -> list[NewMail]:
        if not uids:
            return []
        data = self._ok(
            self._conn.uid(
                "FETCH",
                ",".join(map(str, uids)),
                f"(UID RFC822.SIZE BODY.PEEK[HEADER.FIELDS ({HEADER_FIELDS})])",
            )
        )
        mails = []
        for index, part in enumerate(data):
            if not isinstance(part, tuple):
                continue
            # Servers may put UID and size before or after the headers.
            after = data[index + 1] if index + 1 < len(data) else b""
            info = part[0] + (after if isinstance(after, bytes) else b"")
            uid, size = re.search(rb"UID (\d+)", info), re.search(rb"RFC822\.SIZE (\d+)", info)
            if uid:
                mails.append(NewMail(int(uid[1]), int(size[1]) if size else 0, part[1]))
        return sorted(mails, key=lambda mail: mail.uid)

    def fetch(self, uid: int) -> bytes | None:
        for part in self._ok(self._conn.uid("FETCH", str(uid), "(BODY.PEEK[])")):
            if isinstance(part, tuple):
                return part[1]
        return None  # deleted since it was listed

    def close(self) -> None:
        try:
            self._conn.logout()
        except (imaplib.IMAP4.error, OSError):
            pass


def _error_text(exc: Exception) -> str:
    raw = exc.args[0] if exc.args else ""
    return one_line(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw), 200)


# Understanding an email ------------------------------------------------------------


def _header(message: Message, name: str) -> str:
    try:
        return " ".join(str(message.get(name) or "").split())
    except Exception:  # noqa: BLE001 - the parser can raise anything on a malformed header
        return ""


def reply_ids(message: Message) -> list[str]:
    """The emails this one answers, nearest first."""
    direct = ID_RE.findall(_header(message, "In-Reply-To"))
    older = ID_RE.findall(_header(message, "References"))
    return list(dict.fromkeys(direct + older[::-1]))[:MAX_REFERENCES]


def is_automatic(message: Message) -> bool:
    auto = _header(message, "Auto-Submitted").lower()
    return (
        (bool(auto) and not auto.startswith("no"))
        or _header(message, "Precedence").lower() in ("bulk", "junk", "list", "auto_reply")
        or bool(_header(message, "X-Autoreply"))
    )


def is_delivery_report(message: Message) -> bool:
    return (
        message.get_content_type() == "multipart/report"
        and str(message.get_param("report-type") or "").lower() == "delivery-status"
    )


class _HtmlText(HTMLParser):
    """The readable text of an HTML email. The result is stored and shown as
    plain text, never as HTML."""

    BREAKS = {"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "hr", "table"}
    HIDDEN = {"style", "script", "head", "title"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden = 0
        self._quotes = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.HIDDEN:
            self._hidden += 1
        elif tag == "blockquote":
            self._quotes += 1
            self._break()
        elif tag in self.BREAKS:
            self._break()

    def handle_endtag(self, tag: str) -> None:
        if tag in self.HIDDEN:
            self._hidden = max(0, self._hidden - 1)
        elif tag == "blockquote":
            self._quotes = max(0, self._quotes - 1)
            self._break()
        elif tag in ("p", "div", "tr", "li"):
            self._break()

    def _break(self) -> None:
        # Quoted lines get "> ", as in a plain-text email.
        self.parts.append("\n" + "> " * min(self._quotes, 5))

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(re.sub(r"\s+", " ", data))


def html_to_text(html: str) -> str:
    parser = _HtmlText()
    parser.feed(html)
    parser.close()
    lines = [line.strip() for line in "".join(parser.parts).split("\n")]
    # A line that is only quote marks came from nested tags.
    lines = ["" if set(line) <= {">", " "} else line for line in lines]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# "On 24 Dec 2026, The Logbook support wrote:", which may wrap onto a second line.
WROTE_RE = re.compile(r"^On\b[^\n]{0,200}(?:\n[^\n]{0,200})?\bwrote:[ \t]*$", re.M)
# Outlook's copy of the headers above the earlier message, which is not quoted.
OUTLOOK_RE = re.compile(
    r"^(?:-{2,} ?Original Message ?-{2,}[ \t]*\n|_{10,}[ \t]*\n)?\s*"
    r"From:[^\n]+\n(?:Sent|Date):[^\n]+\n(?:To|Cc|Subject):",
    re.M,
)
TRIMMED = "[Earlier messages left out. The whole email is in the support mailbox.]"


def new_text(text: str) -> str:
    """What the person wrote, without the conversation quoted below it.

    Text is only removed when it is certain to be a quote. If anything was
    written between or under the quoted lines, the email is kept whole."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\0", "").strip()
    match = WROTE_RE.search(text)
    if match and text[: match.start()].strip():
        below = [line for line in text[match.end() :].splitlines() if line.strip()]
        if all(line.lstrip().startswith(">") for line in below):
            return text[: match.start()].strip()
        return text
    match = OUTLOOK_RE.search(text)
    if match and text[: match.start()].strip():
        return f"{text[: match.start()].strip()}\n\n{TRIMMED}"
    return text


def _part_text(part: Message) -> str:
    try:
        return str(part.get_content())  # type: ignore[attr-defined]
    except (LookupError, ValueError, KeyError):  # an unknown or wrong charset
        raw = part.get_payload(decode=True)
        return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else ""


def answer_text(message: EmailMessage) -> str:
    """The answer to store: its new text, and the names of attached files."""
    text = ""
    body = message.get_body(preferencelist=("plain", "html"))
    if body is not None:
        text = _part_text(body)
        if body.get_content_type() == "text/html":
            text = html_to_text(text)
    text = new_text(text)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + "\n\n[Cut short. The whole email is in the support mailbox.]"
    names = [
        one_line(str(part.get_filename() or "unnamed file"), 100)
        for part in message.iter_attachments()
    ]
    if names:
        listed = ", ".join(names[:20])
        text += f"\n\n[Attached in the support mailbox, not copied here: {listed}]"
    return text.strip() or "[This email had no text. It is in the support mailbox.]"


def returned_reason(message: EmailMessage) -> tuple[list[str], str] | None:
    """For a report that delivery failed for good: the Message-IDs it is
    about, and why. None for a delay, which may still be delivered."""
    failed, reason = False, ""
    ids = reply_ids(message)
    for part in message.walk():
        kind = part.get_content_type()
        if kind == "message/delivery-status" and isinstance(part.get_payload(), list):
            for block in part.get_payload():
                if _header(block, "Action").lower() == "failed":
                    failed = True
                    reason = _header(block, "Diagnostic-Code") or _header(block, "Status")
        elif kind == "text/rfc822-headers":
            ids += re.findall(r"(?im)^Message-ID:\s*(<[^<>\s]{1,250}>)", _part_text(part))
        elif kind == "message/rfc822" and isinstance(part.get_payload(), list):
            ids += ID_RE.findall(_header(part.get_payload()[0], "Message-ID"))
    if not failed:
        return None
    return list(dict.fromkeys(ids))[:MAX_REFERENCES], reason


# Finding the conversation ------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    """Where an answer goes: a ticket, or an inquiry that is not one yet."""

    ticket_id: int | None = None
    quote_id: int | None = None
    contact_id: int | None = None
    # The address our email went to.
    expected: str = ""


async def _inquiry_target(
    session: AsyncSession, quote_id: int | None, contact_id: int | None, expected: str = ""
) -> Target | None:
    item: QuoteRequest | ContactMessage | None = None
    if quote_id is not None:
        item = await session.get(QuoteRequest, quote_id, populate_existing=True)
    elif contact_id is not None:
        item = await session.get(ContactMessage, contact_id, populate_existing=True)
    if item is None:
        return None
    if item.ticket_id is not None:
        return Target(ticket_id=item.ticket_id, expected=expected or item.email)
    return Target(quote_id=quote_id, contact_id=contact_id, expected=expected or item.email)


async def _target_by_id(session: AsyncSession, message: Message) -> Target | None:
    ids = reply_ids(message)
    if not ids:
        return None
    found = {
        row.message_id: row
        for row in (
            await session.execute(select(EmailOutbox).where(EmailOutbox.message_id.in_(ids)))
        ).scalars()
    }
    for message_id in ids:
        row = found.get(message_id)
        if row is None:
            continue
        if row.kind == INQUIRY_REPLY:
            reply = (
                await session.execute(
                    select(InquiryReply).where(InquiryReply.email_id == row.id).limit(1)
                )
            ).scalar_one_or_none()
            if reply is not None:
                return await _inquiry_target(
                    session, reply.quote_request_id, reply.contact_message_id, row.to_addr
                )
        elif row.kind in TICKET_KINDS:
            # We wrote this subject, so its tag names the ticket.
            tag = TICKET_TAG_RE.match(row.subject)
            if tag:
                return Target(ticket_id=int(tag[1]), expected=row.to_addr)
    return None


async def _target_by_subject(session: AsyncSession, message: Message, sender: str) -> Target | None:
    tag = TAG_RE.search(_header(message, "Subject"))
    if tag is None or not sender:
        return None
    number = int(tag[2])
    if tag[1] == "Ticket":
        ticket = await session.get(Ticket, number, populate_existing=True)
        contact = await email_only_contact(session, ticket) if ticket else None
        target = Target(ticket_id=number, expected=contact.email) if contact else None
    elif tag[1] == "Request":
        target = await _inquiry_target(session, number, None)
    else:
        target = await _inquiry_target(session, None, number)
    return target if target and target.expected.lower() == sender else None


# Saving --------------------------------------------------------------------------------


async def _add_to_inquiry(
    session: AsyncSession, settings: Settings, target: Target, body: str, automatic: bool
) -> Target | None:
    """None once added. Otherwise where it belongs now: the ticket it became
    just now, or an empty Target if an admin just deleted it."""
    model = QuoteRequest if target.quote_id is not None else ContactMessage
    item_id = target.quote_id if target.quote_id is not None else target.contact_id
    item = (
        await session.execute(
            select(model)
            .where(model.id == item_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if item is None:
        return Target()
    if item.ticket_id is not None:
        return Target(ticket_id=item.ticket_id, expected=target.expected)
    session.add(
        InquiryReply(
            quote_request_id=target.quote_id,
            contact_message_id=target.contact_id,
            author_type="sender",
            body=body,
            created_at=utcnow(),
        )
    )
    kind = "quote" if target.quote_id is not None else "contact"
    session.add(
        AdminAuditLog(user_id=None, action=f"{kind}_answer_by_email", target=f"{kind}:{item.id}")
    )
    if not automatic:
        # "new" puts it back among what waits for an admin.
        item.status = "new"
        await notify_inquiry_answered(session, settings, kind, item.id)
    return None


async def _add_to_ticket(
    session: AsyncSession, settings: Settings, ticket_id: int, body: str, automatic: bool
) -> bool:
    ticket = (
        await session.execute(
            select(Ticket)
            .where(Ticket.id == ticket_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if ticket is None:
        return False
    contact = await session.get(CustomerUser, ticket.opened_by) if ticket.opened_by else None
    if contact is not None and not contact.is_active:
        return False
    now = utcnow()
    session.add(
        TicketMessage(
            ticket_id=ticket.id,
            author_type="customer",
            customer_user_id=contact.id if contact else None,
            body=body,
            created_at=now,
        )
    )
    session.add(
        AdminAuditLog(user_id=None, action="ticket_answer_by_email", target=f"ticket:{ticket.id}")
    )
    if not automatic:
        # An answer reopens a finished ticket, a closed one too: unlike in the
        # portal, nobody told the sender that it takes no more replies.
        ticket.last_activity_at = now
        ticket.status = "waiting_on_us"
        mark_waiting(ticket, now)
        dept = await session.get(Department, ticket.department_id)
        assert dept is not None
        await notify_customer_replied(session, settings, ticket, dept, by_email=True)
    return True


async def _remember(session: AsyncSession, key: str, outcome: str) -> bool:
    """Record the email as handled; False if it already was."""
    session.add(InboundEmail(message_key=key, outcome=outcome, created_at=utcnow()))
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        return False
    return True


async def _handled(session: AsyncSession, key: str) -> bool:
    query = select(InboundEmail.id).where(InboundEmail.message_key == key)
    return (await session.execute(query)).first() is not None


def _parse(raw: bytes) -> EmailMessage:
    return message_from_bytes(raw, policy=policy.default)  # type: ignore[return-value]


async def _mark_returned(session: AsyncSession, raw: bytes, key: str, now: datetime) -> bool:
    report = returned_reason(_parse(raw))
    if report is None or not report[0]:
        return False
    row = (
        await session.execute(
            select(EmailOutbox).where(EmailOutbox.message_id.in_(report[0])).limit(1)
        )
    ).scalar_one_or_none()
    if row is None or not await _remember(session, key, "returned"):
        return False
    row.sent_at = None
    row.gave_up_at = now
    row.last_error = one_line(f"Returned: {report[1] or 'no reason given'}", 255)
    await session.commit()
    logger.warning("email {} ({}) was returned", row.id, row.kind)
    return True


async def _handle(
    session: AsyncSession, settings: Settings, mailbox: Mailbox, validity: int, mail: NewMail
) -> bool:
    """Deal with one email. True if it was added somewhere."""
    headers = message_from_bytes(mail.headers, policy=policy.compat32)
    own_id = ID_RE.search(_header(headers, "Message-ID"))
    key_source = own_id[0] if own_id else f"{validity}:{mail.uid}"
    key = hashlib.sha256(key_source.encode("utf-8", "replace")).hexdigest()
    sender = parseaddr(_header(headers, "From"))[1].lower()

    if is_delivery_report(headers):
        if mail.size > MAX_BYTES or await _handled(session, key):
            return False
        await session.commit()  # no transaction open during the network call
        raw = await asyncio.to_thread(mailbox.fetch, mail.uid)
        return raw is not None and await _mark_returned(session, raw, key, utcnow())

    target = await _target_by_id(session, headers) or await _target_by_subject(
        session, headers, sender
    )
    if target is None or await _handled(session, key):
        return False
    if in_mailbox(settings, sender) and sender != target.expected.lower():
        return False  # support's own mail, such as a copy to itself
    await session.commit()

    if mail.size > MAX_BYTES:
        body = "[This email was too large to copy here. It is in the support mailbox.]"
    else:
        raw = await asyncio.to_thread(mailbox.fetch, mail.uid)
        if raw is None:
            return False
        try:
            body = answer_text(_parse(raw))
        except Exception:  # noqa: BLE001 - one odd email must not stop the rest
            logger.exception("email with uid {} could not be read", mail.uid)
            body = "[This email could not be read here. It is in the support mailbox.]"
    automatic = is_automatic(headers)
    if automatic:
        body = f"[Automatic reply]\n\n{body}"
    if sender != target.expected.lower():
        body = f"[Sent from {one_line(sender, 254) or 'an unknown address'}]\n\n{body}"

    if not await _remember(session, key, "auto_reply" if automatic else "answer"):
        return False
    if target.ticket_id is None:
        moved = await _add_to_inquiry(session, settings, target, body, automatic)
        if moved is None:
            await session.commit()
            return True
        target = moved
    if target.ticket_id is None or not await _add_to_ticket(
        session, settings, target.ticket_id, body, automatic
    ):
        await session.rollback()
        return False
    await session.commit()
    return True


async def _cursor(session: AsyncSession) -> tuple[int, int]:
    saved = (
        await session.execute(select(SyncState.last_sha).where(SyncState.job == READ_JOB))
    ).scalar_one_or_none()
    match = re.fullmatch(r"([0-9]+):([0-9]+)", saved or "")
    return (int(match[1]), int(match[2])) if match else (0, 0)


async def read_mailbox(
    session: AsyncSession,
    settings: Settings,
    connect: Callable[[Settings], Mailbox] = ImapMailbox,
) -> int:
    """Read new mail once. Returns how many emails were added or recorded.

    The place reached is saved after every email, so an interruption costs
    nothing, and a failure is shown on the dashboard and tried again."""
    validity, after = await _cursor(session)
    await session.commit()
    mailbox: Mailbox | None = None
    added = 0
    try:
        mailbox = await asyncio.to_thread(connect, settings)
        listing = await asyncio.to_thread(mailbox.list_new, validity, after)
        for mail in listing.mails:
            if await _handle(session, settings, mailbox, listing.validity, mail):
                added += 1
                await record_job(
                    session, READ_JOB, sha=f"{listing.validity}:{mail.uid}", error=None
                )
        await record_job(session, READ_JOB, sha=f"{listing.validity}:{listing.upto}", error=None)
    except (MailboxError, imaplib.IMAP4.error, OSError) as exc:
        await session.rollback()
        text = str(exc) if isinstance(exc, MailboxError) else f"{type(exc).__name__}: {exc}"
        logger.warning("mailbox not read: {}", text)
        await record_job(session, READ_JOB, sha=None, error=one_line(text, 300))
    finally:
        if mailbox is not None:
            await asyncio.to_thread(mailbox.close)
    if added:
        logger.info("added {} email(s) from the mailbox", added)
    return added
