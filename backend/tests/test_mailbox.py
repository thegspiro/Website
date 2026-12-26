"""Reading emailed answers from the support mailbox."""

from __future__ import annotations

import imaplib
from datetime import timedelta
from email.message import EmailMessage

import pytest
from sqlalchemy import delete, select, update

from app import mailbox
from app.admin_auth import utcnow
from app.config import Settings
from app.db import get_sessionmaker
from app.mailbox import Listing, NewMail, html_to_text, new_text, read_mailbox
from app.models import (
    ContactMessage,
    CustomerUser,
    EmailOutbox,
    InboundEmail,
    InquiryReply,
    QuoteRequest,
    SyncState,
    Ticket,
    TicketMessage,
)
from tests.test_inquiries import _admin, _all, _contact, _convert, _converted, _quote, _send
from tests.test_mail import mail_on  # noqa: F401

# Text ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("Yes please.\r\n\r\nOn Dec 24, 2026, Support wrote:\r\n> Hello\r\n> there", "Yes please."),
        ("Yes.\n\nOn Thu, 24 Dec 2026 at 10:00, The Logbook\n<a@b.c> wrote:\n\n> Hi", "Yes."),
        # Answers written between the quoted lines are kept, with the quotes.
        ("See below\nOn Dec 24 X wrote:\n> Q1?\nA1", "See below\nOn Dec 24 X wrote:\n> Q1?\nA1"),
        # Nothing above the quote: keep it all rather than store nothing.
        ("On Dec 24 X wrote:\n> Q1?", "On Dec 24 X wrote:\n> Q1?"),
        ("On Monday we wrote:\nnothing", "On Monday we wrote:\nnothing"),
        ("Plain\0 text", "Plain text"),
    ],
)
def test_only_certain_quotes_are_removed(text: str, kept: str) -> None:
    assert new_text(text) == kept


def test_outlook_history_is_left_out_and_said_so() -> None:
    text = "Sounds good\n\nFrom: Support <s@x.y>\nSent: Thursday\nTo: Pat\nSubject: Re\n\nOld text"
    assert new_text(text) == f"Sounds good\n\n{mailbox.TRIMMED}"


def test_html_becomes_plain_text() -> None:
    html = (
        "<head><style>p{color:red}</style></head><p>Hello&nbsp;&amp; hi</p><script>x()</script>"
        "<div>Two<br>lines</div><div>On Dec 24 X wrote:</div><blockquote><p>Old</p></blockquote>"
    )
    text = html_to_text(html)
    assert "color" not in text and "x()" not in text and "Hello & hi" in text
    assert new_text(text).splitlines()[-1] == "lines"


# A pretend mailbox -------------------------------------------------------------------


class FakeMailbox:
    def __init__(self, *mails: EmailMessage, validity: int = 7) -> None:
        self.mails = {uid: mail.as_bytes() for uid, mail in enumerate(mails, start=1)}
        self.validity = validity
        self.fetched: list[int] = []
        self.closed = 0

    def __call__(self, settings: Settings) -> FakeMailbox:
        return self

    def list_new(self, validity: int, after: int) -> Listing:
        start = after if validity == self.validity else 0
        mails = [
            NewMail(uid, len(raw), raw.partition(b"\n\n")[0] + b"\n\n")
            for uid, raw in self.mails.items()
            if uid > start
        ]
        return Listing(self.validity, mails, max(self.mails, default=0))

    def fetch(self, uid: int) -> bytes | None:
        self.fetched.append(uid)
        return self.mails[uid]

    def close(self) -> None:
        self.closed += 1


COUNT = iter(range(1, 100000))


def _mail(
    body: str = "Thanks!",
    *,
    sender: str = "Pat <pat@example.org>",
    subject: str = "Re: hello",
    **headers: str,
) -> EmailMessage:
    mail = EmailMessage()
    mail["From"] = sender
    mail["To"] = "support@example.org"
    mail["Subject"] = subject
    mail["Message-ID"] = f"<m{next(COUNT)}@example.org>"
    for name, value in headers.items():
        mail[name.replace("_", "-")] = value
    mail.set_content(body)
    return mail


async def _read(settings: Settings, box: FakeMailbox) -> int:
    async with get_sessionmaker()() as session:
        return await read_mailbox(session, settings, box)


async def _last_id() -> str:
    message_id = (await _all(EmailOutbox))[-1].message_id
    assert message_id
    return message_id


integration = pytest.mark.integration


@integration
async def test_an_answer_joins_its_conversation_once(client, mail_on: Settings) -> None:  # noqa
    item = await _contact()
    await _admin(client)
    page = f"/admin/contacts/{item}"
    await _send(client, page, "reply", body="How many members?")
    first_id = await _last_id()
    quoted = "About 40.\n\nOn Dec 24, 2026, Support wrote:\n> How many members?"
    box = FakeMailbox(
        _mail("Buy now", sender="ads@example.com", subject="Offer"),
        _mail(quoted, In_Reply_To=first_id),
    )
    assert await _read(mail_on, box) == 1
    assert box.fetched == [2] and box.closed == 1  # the unrelated email stayed unread
    answer = (await _all(InquiryReply))[-1]
    assert (answer.author_type, answer.body) == ("sender", "About 40.")
    assert (await _all(ContactMessage))[0].status == "new"
    assert "by email" in (await client.get(page)).text

    # Read again, from the saved place and from a renumbered mailbox.
    assert await _read(mail_on, box) == 0
    box.validity = 8
    assert await _read(mail_on, box) == 0
    assert len(await _all(InquiryReply)) == 2 and len(await _all(InboundEmail)) == 1
    [state] = await _all(SyncState)
    assert (state.job, state.last_sha, state.last_error) == ("read-email", "8:2", None)

    # The next reply continues the thread in the person's mail program.
    await _send(client, page, "reply", body="Great.")
    assert (await _all(EmailOutbox))[-1].in_reply_to == first_id
    # Alerts go to another address here, so that address hears about the answer.
    assert [e.kind for e in await _all(EmailOutbox)].count("inquiry_answered") == 1


@integration
async def test_an_answer_follows_the_inquiry_into_its_ticket(
    client, mail_on: Settings  # noqa
) -> None:
    item = await _contact()
    await _admin(client)
    await _send(client, f"/admin/contacts/{item}", "reply", body="How many?")
    first_id = await _last_id()
    await _convert(client, f"/admin/contacts/{item}")
    [ticket] = await _all(Ticket)
    await _send(client, f"/admin/tickets/{ticket.id}", "", body="Still there?", status="closed")
    reply = (await _all(EmailOutbox))[-1]
    assert reply.in_reply_to == first_id
    box = FakeMailbox(_mail("Forty", References=f"<x@y> {first_id}"))
    assert await _read(mail_on, box) == 1
    [ticket] = await _all(Ticket)
    last = (await _all(TicketMessage))[-1]
    assert (last.author_type, last.body) == ("customer", "Forty")
    assert last.customer_user_id == ticket.opened_by
    assert ticket.status == "waiting_on_us" and ticket.waiting_since is not None
    assert len(await _all(InquiryReply)) == 1


@integration
async def test_the_subject_tag_needs_the_right_sender(client, mail_on: Settings) -> None:  # noqa
    item = await _quote()
    ticket_id, _ = await _converted(client)
    box = FakeMailbox(
        _mail("No", sender="other@example.org", subject=f"Re: [Request #{item}] Quote"),
        _mail("No", sender="other@example.org", subject=f"Re: [Ticket #{ticket_id}] Hi"),
        _mail("No", sender="sam@example.org", subject="Re: [Request #999999] Quote"),
        _mail("Two", sender="Sam <SAM@example.org>", subject=f"Re: [Request #{item}] Quote"),
        _mail("Ten", sender="pat@example.org", subject=f"RE: [Ticket #{ticket_id}] Hi"),
    )
    assert await _read(mail_on, box) == 2
    assert [r.body for r in await _all(InquiryReply)] == ["Two"]
    assert (await _all(TicketMessage))[-1].body == "Ten"
    assert (await _all(QuoteRequest))[0].status == "new"


@integration
async def test_another_sender_is_named(client, mail_on: Settings) -> None:  # noqa
    ticket_id, _ = await _converted(client)
    await _send(client, f"/admin/tickets/{ticket_id}", "", body="Hi", status="resolved")
    box = FakeMailbox(
        _mail("I can answer", sender="chief@example.net", In_Reply_To=await _last_id()),
        _mail("Copy", sender="support@example.org", In_Reply_To=await _last_id()),
    )
    assert await _read(mail_on, box) == 1
    assert (await _all(TicketMessage))[-1].body == "[Sent from chief@example.net]\n\nI can answer"


@integration
async def test_automatic_replies_do_not_count_as_an_answer(
    client, mail_on: Settings  # noqa
) -> None:
    ticket_id, _ = await _converted(client)
    await _send(client, f"/admin/tickets/{ticket_id}", "", body="Hi", status="waiting_on_customer")
    before = len(await _all(EmailOutbox))
    away = _mail("Back Monday", In_Reply_To=await _last_id(), Auto_Submitted="auto-replied")
    assert await _read(mail_on, FakeMailbox(away)) == 1
    [ticket] = await _all(Ticket)
    assert ticket.status == "waiting_on_customer" and ticket.waiting_since is None
    assert (await _all(TicketMessage))[-1].body == "[Automatic reply]\n\nBack Monday"
    assert len(await _all(EmailOutbox)) == before


def _report(message_id: str, action: str) -> EmailMessage:
    raw = (
        "From: Mail Delivery <mailer-daemon@example.com>\nSubject: Delivery status\n"
        f"Message-ID: <r{next(COUNT)}@example.com>\nAuto-Submitted: auto-replied\n"
        'Content-Type: multipart/report; report-type="delivery-status"; boundary="b"\n\n'
        "--b\nContent-Type: text/plain\n\nSorry\n"
        "--b\nContent-Type: message/delivery-status\n\nReporting-MTA: dns; example.com\n\n"
        f"Final-Recipient: rfc822; pat@example.org\nAction: {action}\nStatus: 5.1.1\n"
        "Diagnostic-Code: smtp; 550 No such user\n\n"
        "--b\nContent-Type: text/rfc822-headers\n\n"
        f"Message-ID: {message_id}\nSubject: Hi\n\n--b--\n"
    )
    return mailbox._parse(raw.encode())


@integration
async def test_returned_mail_marks_the_reply(client, mail_on: Settings) -> None:  # noqa
    item = await _contact()
    await _admin(client)
    page = f"/admin/contacts/{item}"
    await _send(client, page, "reply", body="Hello")
    async with get_sessionmaker()() as session:
        await session.execute(update(EmailOutbox).values(sent_at=utcnow()))
        await session.commit()
    message_id = await _last_id()
    box = FakeMailbox(_report(message_id, "delayed"), _report("<unknown@x>", "failed"))
    assert await _read(mail_on, box) == 0
    assert "Emailed to" in (await client.get(page)).text
    box = FakeMailbox(_report(message_id, "failed"), validity=9)
    assert await _read(mail_on, box) == 1
    assert (
        "Not delivered to Pat@Example.org: Returned: smtp; 550 No such user"
        in (await client.get(page)).text
    )
    assert len(await _all(InquiryReply)) == 1


@integration
async def test_files_and_odd_emails(client, mail_on: Settings) -> None:  # noqa
    item = await _contact()
    await _admin(client)
    await _send(client, f"/admin/contacts/{item}", "reply", body="Hello")
    reply_to = await _last_id()
    with_file = _mail("See file", In_Reply_To=reply_to)
    with_file.add_attachment(b"a,b", maintype="text", subtype="csv", filename="roster.csv")
    html = _mail("", In_Reply_To=reply_to)
    html.set_content("<p>Only <b>HTML</b></p>", subtype="html")
    bad_charset = _mail("Caf\xe9", In_Reply_To=reply_to)
    bad_charset.replace_header("Content-Type", 'text/plain; charset="no-such-charset"')
    empty = _mail("", In_Reply_To=reply_to)
    long = _mail("x" * 30000, In_Reply_To=reply_to)
    assert await _read(mail_on, FakeMailbox(with_file, html, bad_charset, empty, long)) == 5
    bodies = [r.body for r in await _all(InquiryReply)][1:]
    assert bodies[0].startswith("See file") and "not copied here: roster.csv" in bodies[0]
    assert bodies[1] == "Only HTML" and bodies[2].startswith("Caf")
    assert "had no text" in bodies[3] and "Cut short" in bodies[4]


@integration
async def test_a_disabled_contact_adds_nothing(client, mail_on: Settings) -> None:  # noqa
    ticket_id, _ = await _converted(client)
    await _send(client, f"/admin/tickets/{ticket_id}", "", body="Hi", status="resolved")
    async with get_sessionmaker()() as session:
        await session.execute(update(CustomerUser).values(is_active=False))
        await session.commit()
    assert await _read(mail_on, FakeMailbox(_mail(In_Reply_To=await _last_id()))) == 0
    assert len(await _all(TicketMessage)) == 2 and await _all(InboundEmail) == []


@integration
async def test_a_failed_read_is_shown_and_keeps_its_place(
    client, mail_on: Settings, monkeypatch: pytest.MonkeyPatch  # noqa
) -> None:
    await _admin(client)
    assert "are not read from the mailbox" in (await client.get("/admin")).text
    monkeypatch.setattr(mail_on, "imap_host", "imap.example.org")
    assert "waiting for the first read" in (await client.get("/admin")).text
    assert await _read(mail_on, FakeMailbox(_mail(), _mail())) == 0
    assert "mailbox last read" in (await client.get("/admin")).text

    def refuse(settings: Settings) -> FakeMailbox:
        raise mailbox.MailboxError("The mailbox refused the sign-in: Invalid credentials")

    async with get_sessionmaker()() as session:
        assert await read_mailbox(session, mail_on, refuse) == 0
        state = (await session.execute(select(SyncState))).scalar_one()
    assert state.last_sha == "7:2" and "Invalid credentials" in (state.last_error or "")
    html = (await client.get("/admin")).text
    assert "Mailbox not read" in html and "Invalid credentials" in html


# The IMAP commands ----------------------------------------------------------------------


class FakeImap:
    def __init__(self, uids: list[int]) -> None:
        self.uids = uids
        self.calls: list[tuple] = []

    def login(self, user: str, password: str) -> None:
        self.calls.append(("login", user, password))

    def select(self, name: str, readonly: bool) -> tuple[str, list]:
        self.calls.append(("select", name, readonly))
        return "OK", [b"3"]

    def response(self, name: str) -> tuple[str, list]:
        return name, [{"UIDVALIDITY": b"7", "UIDNEXT": b"%d" % (max(self.uids) + 1)}[name]]

    def uid(self, command: str, *args: str) -> tuple[str, list]:
        self.calls.append((command, *args))
        if command == "SEARCH":
            return "OK", [b" ".join(b"%d" % uid for uid in self.uids)]
        data: list = []
        for uid in args[0].split(","):
            data += [(b"1 (UID %s RFC822.SIZE 99 BODY[X] {4}" % uid.encode(), b"A: b"), b")"]
        return "OK", data

    def logout(self) -> None:
        self.calls.append(("logout",))


def _imap(monkeypatch: pytest.MonkeyPatch, uids: list[int]) -> tuple[FakeImap, mailbox.ImapMailbox]:
    fake = FakeImap(uids)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", lambda *a, **k: fake)
    settings = Settings(
        imap_host="imap.example.org", smtp_username="support@example.org", smtp_password="pw"
    )
    return fake, mailbox.ImapMailbox(settings)


def test_imap_opens_read_only_with_the_smtp_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    fake, box = _imap(monkeypatch, [4, 5, 6])
    assert fake.calls == [("login", "support@example.org", "pw"), ("select", "INBOX", True)]
    listing = box.list_new(7, 5)
    assert [m.uid for m in listing.mails] == [6] and listing.upto == 6
    assert listing.mails[0].size == 99 and listing.mails[0].headers == b"A: b"
    assert box.fetch(6) == b"A: b"
    assert all("PEEK" in call[2] for call in fake.calls if call[0] == "FETCH")
    # Nothing new: the server still lists the newest message.
    assert box.list_new(7, 6).mails == []


def test_imap_first_read_looks_back_a_week_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    fake, box = _imap(monkeypatch, list(range(1, 502)))
    listing = box.list_new(0, 0)
    since = (utcnow() - timedelta(days=7)).strftime("%d-%b-%Y")
    assert ("SEARCH", "SINCE", since) in fake.calls
    assert len(listing.mails) == listing.upto == mailbox.BATCH


def test_imap_sign_in_problems_are_plain(monkeypatch: pytest.MonkeyPatch) -> None:
    class Refuses(FakeImap):
        def login(self, user: str, password: str) -> None:
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)")

    fake = Refuses([1])
    monkeypatch.setattr(imaplib, "IMAP4_SSL", lambda *a, **k: fake)
    with pytest.raises(mailbox.MailboxError, match="refused the sign-in: .*Invalid credentials"):
        mailbox.ImapMailbox(Settings(imap_host="imap.example.org"))
    assert fake.calls == [("logout",)]


@integration
async def test_an_answer_to_a_deleted_message_is_skipped(client, mail_on: Settings) -> None:  # noqa
    item = await _contact()
    await _admin(client)
    target = mailbox.Target(contact_id=item, expected="pat@example.org")
    async with get_sessionmaker()() as session:
        await session.execute(delete(ContactMessage))
        await session.commit()
        # Deleted between finding the conversation and saving the answer.
        assert await mailbox._add_to_inquiry(session, mail_on, target, "Hi", False) == (
            mailbox.Target()
        )
    late = _mail(sender="pat@example.org", subject=f"Re: [Message #{item}] Hello")
    assert await _read(mail_on, FakeMailbox(late)) == 0
