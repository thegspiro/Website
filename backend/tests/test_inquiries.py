"""Replying to quote requests and contact messages, and making tickets."""

from __future__ import annotations

import os
import re
from datetime import timedelta

import pyotp
import pytest
from sqlalchemy import create_engine, delete, func, select, update

from app import mail
from app.admin_auth import utcnow
from app.config import Settings
from app.db import get_sessionmaker
from app.models import (
    AdminAuditLog,
    ContactMessage,
    CustomerInvite,
    CustomerUser,
    Department,
    EmailOutbox,
    InquiryReply,
    QuoteRequest,
    Ticket,
    TicketMessage,
    TicketNote,
)
from app.routes.admin_inquiries import record_version
from app.security import hash_password
from app.ticket_followup import follow_up_tickets
from tests.conftest import run_alembic
from tests.test_admin import _make_admin, _sign_in, _token
from tests.test_mail import mail_on  # noqa: F401
from tests.test_portal import _make_customer, _make_department

pytestmark = pytest.mark.integration


async def _contact(**values: object) -> int:
    row = ContactMessage(
        **{
            "name": "Pat Chief",
            "email": "Pat@Example.org",
            "organization": "Oakville Fire Department",
            "subject": "Moving our records",
            "message": "Can you help us <b>move</b>?\nWe have ten years of them.",
            "created_at": utcnow().replace(microsecond=0) - timedelta(days=2),
            **values,
        }
    )
    async with get_sessionmaker()() as session:
        session.add(row)
        await session.commit()
        return row.id


async def _quote(**values: object) -> int:
    row = QuoteRequest(
        **{
            "department_name": "Pine Hollow VFD",
            "department_type": "",
            "member_count": 35,
            "location": "Vermont",
            "contact_name": "Sam Lee",
            "contact_role": "Captain",
            "email": "sam@example.org",
            "phone": "555 123 4567",
            "hosting": "",
            "services": ["install", "retainer"],
            "message": "",
            **values,
        }
    )
    async with get_sessionmaker()() as session:
        session.add(row)
        await session.commit()
        return row.id


async def _admin(client) -> None:  # noqa: ANN001
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _sign_in(client, secret)


def _form(html: str, action: str) -> dict[str, str]:
    """The hidden fields of the form that posts to `action`."""
    form = re.search(rf'<form[^>]*action="{re.escape(action)}"[^>]*>(.*?)</form>', html, re.S)
    assert form, f"no form for {action}"
    return dict(re.findall(r'type="hidden" name="([^"]+)" value="([^"]*)"', form.group(1)))


async def _send(client, page: str, step: str, **data: str):  # noqa: ANN001, ANN202
    html = (await client.get(page)).text
    action = f"{page}/{step}" if step else page
    return await client.post(action, data={**_form(html, action), **data})


async def _convert(client, page: str, **data: str):  # noqa: ANN001, ANN202
    fields = {
        "department": "new",
        "department_name": "Oakville Fire Department",
        "subject": "Moving our records",
        "priority": "P3",
        "category": "",
        **data,
    }
    return await _send(client, page, "ticket", **fields)


async def _all(model) -> list:  # noqa: ANN001
    async with get_sessionmaker()() as session:
        return list((await session.execute(select(model).order_by(model.id))).scalars())


# Replying -------------------------------------------------------------------


async def test_a_reply_is_emailed_and_kept(client, mail_on: Settings) -> None:  # noqa
    item = await _contact()
    await _admin(client)
    page = f"/admin/contacts/{item}"
    assert "&lt;b&gt;move&lt;/b&gt;" in (await client.get(page)).text

    sent = await _send(client, page, "reply", body="Yes, gladly.")
    assert sent.status_code == 303
    [email] = await _all(EmailOutbox)
    assert email.to_addr == "Pat@Example.org" and email.customer_user_id is None
    assert email.subject == f"[Message #{item}] Re: Moving our records"
    assert email.body_text.startswith("Yes, gladly.\n")
    assert "> Can you help us <b>move</b>?\n> We have ten years of them." in email.body_text
    [stored] = await _all(ContactMessage)
    assert stored.status == "replied"
    html = (await client.get(page)).text
    assert "Yes, gladly." in html and "Waiting to be emailed to Pat@Example.org" in html

    async with get_sessionmaker()() as session:
        delivered: list[str] = []
        result = await mail.send_pending(
            session, mail_on, utcnow(), lambda s, row: delivered.append(row.to_addr)
        )
    assert result == (1, 0) and delivered == ["Pat@Example.org"]
    assert "Emailed to Pat@Example.org" in (await client.get(page)).text


async def test_sending_twice_emails_once(client, mail_on: Settings) -> None:  # noqa
    item = await _contact()
    await _admin(client)
    action = f"/admin/contacts/{item}/reply"
    data = _form((await client.get(f"/admin/contacts/{item}")).text, action)
    assert (await client.post(action, data={**data, "body": "Hello"})).status_code == 303
    again = await client.post(action, data={**data, "body": "Hello again"})
    assert again.status_code == 409
    assert "Hello again" in again.text and "changed after you opened it" in again.text
    assert len(await _all(EmailOutbox)) == len(await _all(InquiryReply)) == 1


async def test_a_failed_email_says_so(client, mail_on: Settings) -> None:  # noqa
    item = await _contact()
    await _admin(client)
    await _send(client, f"/admin/contacts/{item}", "reply", body="Hello")
    async with get_sessionmaker()() as session:
        await session.execute(
            update(EmailOutbox).values(gave_up_at=utcnow(), last_error="Mailbox unknown")
        )
        await session.commit()
    html = (await client.get(f"/admin/contacts/{item}")).text
    assert "Not delivered to Pat@Example.org: Mailbox unknown" in html


async def test_no_reply_box_while_email_is_off(client) -> None:  # noqa: ANN001
    item = await _contact()
    await _admin(client)
    page = await client.get(f"/admin/contacts/{item}")
    assert "Email is off" in page.text and f"/admin/contacts/{item}/reply" not in page.text
    # A form opened before email was turned off keeps its text.
    data = _form(page.text, f"/admin/contacts/{item}/answer")
    refused = await client.post(f"/admin/contacts/{item}/reply", data={**data, "body": "Hi"})
    assert refused.status_code == 422 and "cannot be sent" in refused.text
    assert await _all(InquiryReply) == [] and (await _all(ContactMessage))[0].status == "new"


async def test_bad_replies_and_missing_tokens_are_refused(
    client, mail_on: Settings  # noqa
) -> None:
    item = await _quote()
    page = f"/admin/quotes/{item}"
    for step in ("reply", "answer", "ticket"):
        assert (await client.post(f"{page}/{step}", data={"body": "x"})).status_code == 303
    await _admin(client)
    for step in ("reply", "answer", "ticket"):
        assert (await client.post(f"{page}/{step}", data={"body": "x"})).status_code == 403
        data = _form((await client.get(page)).text, f"{page}/{step}")
        missing = await client.post(f"/admin/quotes/999999/{step}", data=data)
        assert missing.status_code == 404
    assert (await _send(client, page, "reply", body="  ")).status_code == 422
    assert (await _send(client, page, "reply", body="x" * 10001)).status_code == 422
    assert await _all(EmailOutbox) == [] and await _all(Ticket) == []


async def test_quote_replies_and_answers(client, mail_on: Settings) -> None:  # noqa
    item = await _quote()
    await _admin(client)
    page = f"/admin/quotes/{item}"
    assert (await _send(client, page, "reply", body="How many stations?")).status_code == 303
    [email] = await _all(EmailOutbox)
    assert email.subject == f"[Request #{item}] Your quote request for Pine Hollow VFD"
    assert "you wrote" not in email.body_text  # they left the message empty
    assert (await _all(QuoteRequest))[0].status == "reviewed"
    assert (await _send(client, page, "answer", body="Two stations.")).status_code == 303
    html = (await client.get(page)).text
    assert "Two stations." in html and "added by admin@example.org" in html
    # Their answer needs a reply, so it is back on the dashboard's list.
    assert (await _all(QuoteRequest))[0].status == "new"
    assert f'href="{page}"' in (await client.get("/admin")).text
    assert len(await _all(EmailOutbox)) == 1


# Making a ticket --------------------------------------------------------------


async def test_convert_copies_everything_to_a_new_department(
    client, mail_on: Settings  # noqa
) -> None:
    item = await _contact(admin_notes="Met at the county meeting")
    await _admin(client)
    page = f"/admin/contacts/{item}"
    await _send(client, page, "reply", body="Which system?")
    await _send(client, page, "answer", body="An old spreadsheet.")
    done = await _convert(client, page, priority="P2", category="install")
    [ticket] = await _all(Ticket)
    assert done.status_code == 303 and done.headers["location"] == f"/admin/tickets/{ticket.id}"
    assert (ticket.status, ticket.priority, ticket.category) == ("waiting_on_us", "P2", "install")
    assert ticket.assignee_id is not None

    [dept], [contact] = await _all(Department), await _all(CustomerUser)
    assert dept.name == "Oakville Fire Department"
    assert (dept.department_type, dept.hosting) == ("other", "unsure")
    assert contact.email == "pat@example.org" and contact.is_primary
    assert contact.password_hash is None and ticket.opened_by == contact.id

    messages = await _all(TicketMessage)
    assert [(m.author_type, m.body.splitlines()[0]) for m in messages] == [
        ("customer", "Can you help us <b>move</b>?"),
        ("admin", "Which system?"),
        ("customer", "An old spreadsheet."),
    ]
    assert messages[1].email_id is not None
    # They have waited since their answer, not since the first message.
    assert ticket.waiting_since == messages[2].created_at
    assert [n.body for n in await _all(TicketNote)] == ["Met at the county meeting"]

    [stored] = await _all(ContactMessage)
    assert stored.ticket_id == ticket.id and stored.status == "closed"
    html = (await client.get(page)).text
    assert f'href="/admin/tickets/{ticket.id}"' in html and f"{page}/reply" not in html
    assert f'href="/admin/tickets/{ticket.id}"' in (await client.get("/admin/inquiries")).text
    assert f'href="{page}"' in (await client.get(f"/admin/tickets/{ticket.id}")).text
    actions = [a.action for a in await _all(AdminAuditLog)]
    assert {"contact_reply", "contact_answer_added", "contact_to_ticket"} <= set(actions)
    assert len(await _all(EmailOutbox)) == 1  # converting emails nobody


async def test_an_answer_to_an_outside_reply_restarts_the_wait(client) -> None:  # noqa: ANN001
    item = await _contact(created_at=utcnow().replace(microsecond=0) - timedelta(days=3))
    await _admin(client)
    page = f"/admin/contacts/{item}"
    await _send(client, page, "answer", body="Thanks for your email. Tuesday works.")
    await _send(client, page, "answer", body="Or Wednesday.")
    assert (await _convert(client, page)).status_code == 303
    [ticket] = await _all(Ticket)
    assert ticket.waiting_since == (await _all(InquiryReply))[0].created_at


async def test_an_unanswered_inquiry_keeps_its_waiting_time(client) -> None:  # noqa: ANN001
    item = await _quote(created_at=utcnow().replace(microsecond=0) - timedelta(days=3))
    await _admin(client)
    page = f"/admin/quotes/{item}"
    assert 'value="Quote request: Pine Hollow VFD"' in (await client.get(page)).text
    assert (await _convert(client, page, department_name="Pine Hollow VFD")).status_code == 303
    [ticket], [stored] = await _all(Ticket), await _all(QuoteRequest)
    assert ticket.waiting_since == stored.created_at
    [contact], [message] = await _all(CustomerUser), await _all(TicketMessage)
    assert (contact.role, contact.phone) == ("Captain", "555 123 4567")
    assert "Help wanted: Install help, Monthly support" in message.body
    assert "Members: 35" in message.body


async def test_converting_twice_makes_one_ticket(client) -> None:  # noqa: ANN001
    item = await _contact()
    await _admin(client)
    action = f"/admin/contacts/{item}/ticket"
    data = {
        **_form((await client.get(f"/admin/contacts/{item}")).text, action),
        "department": "new",
        "department_name": "Oakville",
        "subject": "Moving",
        "priority": "P3",
    }
    first = await client.post(action, data=data)
    second = await client.post(action, data=data)
    assert first.status_code == second.status_code == 303
    assert first.headers["location"] == second.headers["location"]
    assert len(await _all(Ticket)) == len(await _all(Department)) == 1


async def test_an_existing_department_is_suggested_and_used(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    await _make_customer(dept_id, "chief@example.org")
    item = await _contact()
    await _admin(client)
    page = f"/admin/contacts/{item}"
    assert f'<option value="{dept_id}" selected>' in (await client.get(page)).text
    assert (await _convert(client, page, department=str(dept_id))).status_code == 303
    assert len(await _all(Department)) == 1
    added = next(c for c in await _all(CustomerUser) if c.email == "pat@example.org")
    assert added.department_id == dept_id and not added.is_primary


async def test_a_known_contact_keeps_their_department(client, mail_on: Settings) -> None:  # noqa
    dept_id = await _make_department("Elm Street FD")
    await _make_customer(dept_id, "pat@example.org", pyotp.random_base32())
    item = await _contact()
    await _admin(client)
    page = f"/admin/contacts/{item}"
    html = (await client.get(page)).text
    assert "already a contact of" in html and 'name="department"' not in html
    assert (await _convert(client, page)).status_code == 303
    [ticket] = await _all(Ticket)
    assert ticket.department_id == dept_id and len(await _all(CustomerUser)) == 1
    # They can sign in, so they get the usual notice without the text.
    await _send(client, f"/admin/tickets/{ticket.id}", "", body="Secret", status="resolved")
    [email] = await _all(EmailOutbox)
    assert email.kind == "support_replied" and "Secret" not in email.body_text


@pytest.mark.parametrize(
    "change",
    [
        {"department_name": ""},
        {"department": "999999"},
        {"department": "x"},
        {"subject": " "},
        {"priority": "P9"},
        {"category": "nope"},
    ],
)
async def test_bad_ticket_details_change_nothing(client, change) -> None:  # noqa: ANN001
    item = await _contact()
    await _admin(client)
    refused = await _convert(client, f"/admin/contacts/{item}", **change)
    assert refused.status_code == 422 and "was not made yet" in refused.text
    assert "field-error" in refused.text
    assert await _all(Ticket) == [] and await _all(Department) == []


# The ticket, for someone without a portal sign-in --------------------------------


async def _converted(client) -> tuple[int, int]:  # noqa: ANN001
    item = await _contact()
    await _admin(client)
    assert (await _convert(client, f"/admin/contacts/{item}")).status_code == 303
    return (await _all(Ticket))[0].id, (await _all(CustomerUser))[0].id


async def test_ticket_replies_go_by_email_in_full(client, mail_on: Settings) -> None:  # noqa
    ticket_id, contact_id = await _converted(client)
    page = f"/admin/tickets/{ticket_id}"
    html = (await client.get(page)).text
    assert "has no portal sign-in" in html and 'type="file"' not in html
    sent = await _send(client, page, "", body="Send the file.", status="waiting_on_customer")
    assert sent.status_code == 303
    [email] = await _all(EmailOutbox)
    assert email.kind == mail.FULL_REPLY and email.customer_user_id == contact_id
    assert email.to_addr == "pat@example.org" and "Send the file." in email.body_text
    assert (await _all(TicketMessage))[-1].email_id == email.id
    assert "Waiting to be emailed to pat@example.org" in (await client.get(page)).text

    async with get_sessionmaker()() as session:
        assert await mail.send_pending(session, mail_on, utcnow(), lambda s, r: None) == (1, 0)

    # Quiet for a month: their answer may be sitting in the mailbox.
    async with get_sessionmaker()() as session:
        run = await follow_up_tickets(session, mail_on, utcnow() + timedelta(days=30))
    assert (run.reminded, run.resolved) == (0, 0)

    assert (await _send(client, page, "answer", body="Attached it.")).status_code == 303
    [ticket] = await _all(Ticket)
    last = (await _all(TicketMessage))[-1]
    assert ticket.status == "waiting_on_us" and ticket.waiting_since is not None
    assert (last.author_type, last.customer_user_id) == ("customer", contact_id)


async def test_undeliverable_ticket_replies_are_refused(
    client, monkeypatch
) -> None:  # noqa: ANN001
    ticket_id, _ = await _converted(client)
    page = f"/admin/tickets/{ticket_id}"
    off = await _send(client, page, "", body="Hello there", status="resolved")
    assert off.status_code == 422 and "Email is off" in off.text and "Hello there" in off.text
    # Changing only the status still works.
    assert (await _send(client, page, "", body="", status="resolved")).status_code == 303
    assert len(await _all(TicketMessage)) == 1


async def test_files_cannot_go_by_email(client, mail_on: Settings) -> None:  # noqa
    ticket_id, _ = await _converted(client)
    page = f"/admin/tickets/{ticket_id}"
    data = _form((await client.get(page)).text, page)
    refused = await client.post(
        page,
        data={**data, "body": "See file", "status": "resolved"},
        files={"files": ("a.txt", b"hello", "text/plain")},
    )
    assert refused.status_code == 422 and "Files cannot go by email" in refused.text
    assert await _all(EmailOutbox) == []


async def test_a_disabled_contact_is_not_emailed(client, mail_on: Settings) -> None:  # noqa
    ticket_id, contact_id = await _converted(client)
    await _send(client, f"/admin/tickets/{ticket_id}", "", body="Hello", status="resolved")
    async with get_sessionmaker()() as session:
        await session.execute(update(CustomerUser).values(is_active=False))
        await session.commit()
        assert await mail.send_pending(session, mail_on, utcnow(), lambda s, r: None) == (0, 0)
    [email] = await _all(EmailOutbox)
    assert email.gave_up_at is not None and "disabled" in email.last_error


@pytest.mark.parametrize("reset", [False, True])
async def test_signing_up_switches_to_portal_notices(
    client, mail_on: Settings, reset: bool  # noqa
) -> None:
    ticket_id, contact_id = await _converted(client)
    async with get_sessionmaker()() as session:
        session.add(
            CustomerInvite(
                token_hash="a" * 64,
                user_id=contact_id,
                expires_at=utcnow() + timedelta(days=1),
                used_at=utcnow(),
            )
        )
        contact = await session.get(CustomerUser, contact_id)
        assert contact is not None
        contact.password_hash = None if reset else hash_password("a long enough password")
        await session.commit()
    page = f"/admin/tickets/{ticket_id}"
    html = (await client.get(page)).text
    assert 'type="file"' in html and f"{page}/answer" not in html
    await _send(client, page, "", body="Private words", status="resolved")
    # Someone whose sign-in is being reset gets no email, never the text.
    assert [e.kind for e in await _all(EmailOutbox)] == ([] if reset else ["support_replied"])
    assert all("Private words" not in e.body_text for e in await _all(EmailOutbox))
    csrf = _token(html, "csrf_token")
    refused = await client.post(f"{page}/answer", data={"csrf_token": csrf, "body": "x"})
    assert refused.status_code == 409


# Migration ------------------------------------------------------------------------


async def test_migration_keeps_existing_rows(client) -> None:  # noqa: ANN001
    await _contact()
    await _quote()
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        run_alembic("downgrade", "20261212_0008")
        with engine.connect() as conn:
            for table in ("contact_messages", "quote_requests"):
                assert conn.exec_driver_sql(f"SELECT COUNT(*) FROM {table}").scalar_one() == 1
    finally:
        run_alembic("upgrade", "head")
        engine.dispose()
    async with get_sessionmaker()() as session:
        for model in (ContactMessage, QuoteRequest):
            count = select(func.count()).select_from(model).where(model.ticket_id.is_(None))
            assert (await session.execute(count)).scalar_one() == 1


# Deleting ---------------------------------------------------------------------------


async def _delete(client, query: str):  # noqa: ANN001, ANN202
    """Open the confirmation page for `query` and press the button."""
    html = (await client.get(f"/admin/inquiries/delete?{query}")).text
    items = re.findall(r'name="item" value="([^"]+)"', html)
    data = {"csrf_token": _token(html, "csrf_token"), "item": items}
    return html, await client.post("/admin/inquiries/delete", data=data)


async def test_deleting_several_asks_first(client) -> None:  # noqa: ANN001
    spam, keep = await _contact(subject="Buy <now>"), await _contact(subject="Keep me")
    quote = await _quote()
    await _admin(client)
    listed = (await client.get("/admin/inquiries")).text
    assert f'form="delete-inquiries" name="contact" value="{spam}"' in listed
    assert f'form="delete-inquiries" name="quote" value="{quote}"' in listed
    query = f"contact={spam}&quote={quote}&contact=999999&contact=x"
    page = await client.get(f"/admin/inquiries/delete?{query}")
    assert "Delete 2 items?" in page.text and "Buy &lt;now&gt;" in page.text
    assert len(await _all(ContactMessage)) == 2  # looking deletes nothing

    _, done = await _delete(client, query)
    assert done.status_code == 303 and done.headers["location"] == "/admin/inquiries"
    assert [c.id for c in await _all(ContactMessage)] == [keep]
    assert await _all(QuoteRequest) == []
    logged = {(a.action, a.target) for a in await _all(AdminAuditLog)}
    assert {("contact_deleted", f"contact:{spam}"), ("quote_deleted", f"quote:{quote}")} <= logged
    assert (await client.get(f"/admin/contacts/{spam}")).status_code == 404


async def test_deleting_takes_the_replies_along(client, mail_on: Settings) -> None:  # noqa
    item = await _contact()
    await _admin(client)
    page = f"/admin/contacts/{item}"
    await _send(client, page, "reply", body="First")
    async with get_sessionmaker()() as session:
        await session.execute(update(EmailOutbox).values(sent_at=utcnow()))
        await session.commit()
    await _send(client, page, "reply", body="Second")
    assert f"/admin/inquiries/delete?contact={item}" in (await client.get(page)).text
    html, done = await _delete(client, f"contact={item}")
    assert "(2 replies)" in html and done.status_code == 303
    assert await _all(ContactMessage) == [] and await _all(InquiryReply) == []
    # The reply that was still waiting to go out is sent.
    [waiting] = await _all(EmailOutbox)
    assert waiting.body_text.startswith("Second")


@pytest.mark.parametrize("delivered", [True, False])
async def test_a_deleted_inquirys_last_email_is_removed(
    client, mail_on: Settings, delivered: bool  # noqa: ANN001, F811
) -> None:
    gone, kept = await _contact(email="spam@example.org"), await _contact()
    await _admin(client)
    for item in (gone, kept):
        await _send(client, f"/admin/contacts/{item}", "reply", body=f"Reply {item}")
    await _delete(client, f"contact={gone}")
    tried: list[str] = []

    def sender(_: Settings, row: EmailOutbox) -> None:
        tried.append(row.to_addr)
        if not delivered:
            raise OSError("no route")

    async with get_sessionmaker()() as session:
        if not delivered:
            await mail.send_pending(session, mail_on, utcnow(), sender)
            # It stays while there are tries left.
            assert len(await _all(EmailOutbox)) == 2
            await session.execute(
                update(EmailOutbox).values(attempts=mail.MAX_ATTEMPTS - 1, next_attempt_at=utcnow())
            )
            await session.commit()
        await mail.send_pending(session, mail_on, utcnow() + timedelta(seconds=1), sender)
    assert "spam@example.org" in tried
    # Only the deleted one's email goes; the other is still shown on its page.
    [row] = await _all(EmailOutbox)
    assert row.body_text.startswith(f"Reply {kept}")
    assert (row.sent_at if delivered else row.gave_up_at) is not None


@pytest.mark.parametrize("sent", [True, False])
async def test_deleting_removes_the_alert_that_names_the_sender(
    client, mail_on: Settings, sent: bool  # noqa: ANN001, F811
) -> None:
    contact, quote = await _contact(), await _quote()
    others = [("quote", quote + 10), ("contact", contact + 10)]
    async with get_sessionmaker()() as session:
        for kind, item in [("contact", contact), ("quote", quote), *others]:
            await mail.notify_new_request(session, mail_on, kind, item, "Pat Example")
        if sent:
            await session.flush()
            await session.execute(update(EmailOutbox).values(sent_at=utcnow()))
        await session.commit()
    await _admin(client)
    await _delete(client, f"contact={contact}")
    assert len(await _all(EmailOutbox)) == 3  # the quote with the same number stays
    await _delete(client, f"quote={quote}")
    left = [row.body_text.rstrip().rsplit("/admin/", 1)[1] for row in await _all(EmailOutbox)]
    assert left == [f"{kind}s/{item}" for kind, item in others]


@pytest.mark.parametrize("fails", [True, False])
async def test_an_email_deleted_while_being_sent_is_no_problem(
    client, mail_on: Settings, fails: bool  # noqa: ANN001, F811
) -> None:
    async with get_sessionmaker()() as session:
        await mail.notify_new_request(session, mail_on, "contact", 1, "Pat Example")
        await mail.notify_new_request(session, mail_on, "contact", 2, "Kept")
        await session.commit()
    engine = create_engine(os.environ["DATABASE_URL_SYNC"])

    def sender(_: Settings, row: EmailOutbox) -> None:
        if "Pat" in row.subject:
            with engine.begin() as conn:
                conn.execute(delete(EmailOutbox).where(EmailOutbox.id == row.id))
            if fails:
                raise OSError("no route")

    async with get_sessionmaker()() as session:
        await mail.send_pending(session, mail_on, utcnow() + timedelta(seconds=1), sender)
    engine.dispose()
    [row] = await _all(EmailOutbox)
    assert "Kept" in row.subject and row.sent_at is not None


@pytest.mark.parametrize("change", [{"admin_notes": "A customer"}, {"status": "closed"}])
async def test_new_notes_or_status_stop_the_delete(client, change) -> None:  # noqa: ANN001
    item = await _contact()
    await _admin(client)
    html = (await client.get(f"/admin/inquiries/delete?contact={item}")).text
    data = {
        "csrf_token": _token(html, "csrf_token"),
        "item": re.findall(r'name="item" value="([^"]+)"', html),
    }
    async with get_sessionmaker()() as session:
        await session.execute(update(ContactMessage).values(**change))
        await session.commit()
    stale = await client.post("/admin/inquiries/delete", data=data)
    assert stale.status_code == 409 and "Nothing was deleted" in stale.text
    assert len(await _all(ContactMessage)) == 1
    # The page that came back has the current state, so confirming it works.
    data["item"] = re.findall(r'name="item" value="([^"]+)"', stale.text)
    assert (await client.post("/admin/inquiries/delete", data=data)).status_code == 303
    assert await _all(ContactMessage) == []


async def test_a_new_message_or_ticket_stops_the_delete(client) -> None:  # noqa: ANN001
    item, other = await _contact(), await _quote()
    await _admin(client)
    page = f"/admin/contacts/{item}"
    html = (await client.get(f"/admin/inquiries/delete?contact={item}&quote={other}")).text
    data = {
        "csrf_token": _token(html, "csrf_token"),
        "item": re.findall(r'name="item" value="([^"]+)"', html),
    }
    await _send(client, page, "answer", body="Not spam, sorry")
    stale = await client.post("/admin/inquiries/delete", data=data)
    assert stale.status_code == 409 and "Nothing was deleted" in stale.text
    assert (len(await _all(ContactMessage)), len(await _all(QuoteRequest))) == (1, 1)

    await _convert(client, page)
    assert "/admin/inquiries/delete" not in (await client.get(page)).text
    html, _ = await _delete(client, f"contact={item}")
    assert "already a ticket" in html and len(await _all(ContactMessage)) == 1
    [now] = await _all(ContactMessage)
    newest = (await _all(InquiryReply))[-1].id
    forged = {**data, "item": [f"contact-{item}-{newest}-{record_version(now)}"]}
    assert (await client.post("/admin/inquiries/delete", data=forged)).status_code == 409
    assert len(await _all(ContactMessage)) == 1


async def test_delete_needs_sign_in_and_token(client) -> None:  # noqa: ANN001
    item = await _contact()
    data = {"item": f"contact-{item}-0-{'0' * 64}"}
    assert (await client.get(f"/admin/inquiries/delete?contact={item}")).status_code == 303
    assert (await client.post("/admin/inquiries/delete", data=data)).status_code == 303
    await _admin(client)
    assert (await client.post("/admin/inquiries/delete", data=data)).status_code == 403
    assert len(await _all(ContactMessage)) == 1
    assert "Nothing to delete" in (await client.get("/admin/inquiries/delete")).text
