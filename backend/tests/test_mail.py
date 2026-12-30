from __future__ import annotations

import smtplib
from datetime import timedelta

import pyotp
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app import mail
from app.admin_auth import utcnow
from app.config import Settings, get_settings
from app.db import get_sessionmaker
from app.models import EmailOutbox, Ticket
from tests.test_admin import _make_admin, _sign_in, _token
from tests.test_portal import _signed_in_customer, _write


@pytest.fixture
def mail_on(monkeypatch: pytest.MonkeyPatch) -> Settings:
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.org")
    monkeypatch.setattr(settings, "smtp_username", "support@example.org")
    monkeypatch.setattr(settings, "smtp_password", "app-password")
    monkeypatch.setattr(settings, "mail_from", "support@example.org")
    monkeypatch.setattr(settings, "mail_notify_to", "alerts@example.org")
    monkeypatch.setattr(settings, "public_base_url", "https://site.example")
    return settings


async def _outbox() -> list[EmailOutbox]:
    async with get_sessionmaker()() as session:
        return list((await session.execute(select(EmailOutbox).order_by(EmailOutbox.id))).scalars())


# Settings -------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "support@example.org\nBcc: x@y.z",
        "Support <s@example.org>",
        "a@b@c",
        "a,b@c",
        "josé@example.org",
    ],
)
def test_mail_addresses_must_be_plain(value: str) -> None:
    with pytest.raises(ValidationError):
        Settings(mail_from=value)


def test_international_domains_are_sent_in_ascii_form() -> None:
    assert mail.smtp_address("help@münchen.example") == "help@xn--mnchen-3ya.example"
    assert mail.smtp_address("josé@münchen.example") == "josé@xn--mnchen-3ya.example"
    assert mail.smtp_address("chief@example.org") == "chief@example.org"


def test_alert_address_may_be_international() -> None:
    assert Settings(mail_notify_to="josé@example.org").mail_notify_to == "josé@example.org"
    with pytest.raises(ValidationError):
        Settings(mail_notify_to="Support <s@example.org>")


def test_sender_name_must_be_one_line() -> None:
    with pytest.raises(ValidationError):
        Settings(mail_from_name="Support\r\nBcc: x@y.z")


def test_subjects_cannot_carry_extra_headers() -> None:
    assert mail.one_line("Hello\r\nBcc: x@y.z") == "Hello Bcc: x@y.z"
    assert len(mail.one_line("x" * 500)) == 150


# Sending --------------------------------------------------------------------


class FakeSMTP:
    instances: list[FakeSMTP] = []

    def __init__(self, host: str, port: int, timeout: int, **kwargs: object) -> None:
        self.calls: list[tuple[str, object]] = [("connect", (host, port, timeout))]
        FakeSMTP.instances.append(self)

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *exc: object) -> None:
        self.calls.append(("quit", None))

    def starttls(self, context: object) -> None:
        self.calls.append(("starttls", context is not None))

    def login(self, user: str, password: str) -> None:
        self.calls.append(("login", user))

    def send_message(self, message: object) -> None:
        self.calls.append(("send", message))


def test_send_smtp_uses_starttls_and_signs_in(
    monkeypatch: pytest.MonkeyPatch, mail_on: Settings
) -> None:
    FakeSMTP.instances.clear()
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    row = EmailOutbox(to_addr="chief@example.org", subject="Hi", body_text="Body", kind="t")
    mail.send_smtp(mail_on, row)
    calls = FakeSMTP.instances[0].calls
    assert calls[0] == ("connect", ("smtp.example.org", 587, 20))
    assert ("starttls", True) in calls and ("login", "support@example.org") in calls
    message = dict(calls)["send"]
    assert message["From"] == "The Logbook support <support@example.org>"
    assert message["To"] == "chief@example.org" and message["Subject"] == "Hi"
    assert message["Message-ID"].endswith("@example.org>")


integration = pytest.mark.integration


@integration
async def test_nothing_is_queued_while_email_is_off(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    created = await client.post(
        "/api/portal/tickets", json={"subject": "Backups", "body": "How?"}, headers=_write(me)
    )
    assert created.status_code == 201
    assert await _outbox() == []


@integration
async def test_ticket_events_queue_notices_without_ticket_text(  # noqa: ANN001
    client, mail_on: Settings
) -> None:
    me, _ = await _signed_in_customer(client)
    created = await client.post(
        "/api/portal/tickets",
        json={"subject": "Backups\nBcc: evil@example.org", "body": "Our secret notes"},
        headers=_write(me),
    )
    ticket_id = created.json()["id"]
    [opened] = await _outbox()
    assert opened.to_addr == "alerts@example.org" and opened.kind == "ticket_opened"
    assert "\n" not in opened.subject and opened.subject.startswith(f"[Ticket #{ticket_id}]")
    assert f"https://site.example/admin/tickets/{ticket_id}" in opened.body_text
    assert "Our secret notes" not in opened.body_text
    customer_cookies = dict(client.cookies)

    client.cookies.clear()
    admin_secret = pyotp.random_base32()
    admin_id = await _make_admin(admin_secret)
    await _sign_in(client, admin_secret)
    page = await client.get(f"/admin/tickets/{ticket_id}")
    status_only = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            "version": _token(page.text, "version"),
            "status": "waiting_on_us",
        },
    )
    assert status_only.status_code == 303
    assert len(await _outbox()) == 1
    page = await client.get(f"/admin/tickets/{ticket_id}")
    replied = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            "version": _token(page.text, "version"),
            "body": "Private fix details",
            "status": "waiting_on_customer",
        },
    )
    assert replied.status_code == 303
    notice = (await _outbox())[-1]
    assert notice.to_addr == "chief@example.org" and notice.kind == "support_replied"
    assert f"https://site.example/portal/tickets/{ticket_id}" in notice.body_text
    assert "Private fix details" not in notice.body_text

    async with get_sessionmaker()() as session:
        ticket = await session.get(Ticket, ticket_id)
        ticket.assignee_id = admin_id
        await session.commit()
    client.cookies.clear()
    for name, value in customer_cookies.items():
        client.cookies.set(name, value)
    answer = await client.post(
        f"/api/portal/tickets/{ticket_id}/messages", json={"body": "Thanks"}, headers=_write(me)
    )
    assert answer.status_code == 201
    reply_notice = (await _outbox())[-1]
    assert reply_notice.to_addr == "admin@example.org"
    assert reply_notice.kind == "customer_replied"


@integration
async def test_worker_sends_retries_and_gives_up(db, mail_on: Settings) -> None:  # noqa: ANN001
    now = utcnow().replace(microsecond=0)  # DATETIME keeps whole seconds
    async with get_sessionmaker()() as session:
        for to in ("ok@example.org", "bad@example.org"):
            await mail.queue_email(session, mail_on, to, "Subject", "Body", "test")
        await session.commit()

    def sender(settings: Settings, row: EmailOutbox) -> None:
        if row.to_addr.startswith("bad"):
            raise smtplib.SMTPRecipientsRefused({row.to_addr: (550, b"no such user")})

    async with get_sessionmaker()() as session:
        assert await mail.send_pending(session, mail_on, now, sender) == (1, 1)
    ok, bad = await _outbox()
    assert ok.sent_at is not None and bad.sent_at is None
    assert bad.attempts == 1 and bad.next_attempt_at == now + timedelta(minutes=1)
    assert "SMTPRecipientsRefused" in bad.last_error

    # Not due yet: nothing is tried.
    async with get_sessionmaker()() as session:
        assert await mail.send_pending(session, mail_on, now, sender) == (0, 0)

    later = now
    for _ in range(mail.MAX_ATTEMPTS - 1):
        later += timedelta(hours=1)
        async with get_sessionmaker()() as session:
            await mail.send_pending(session, mail_on, later, sender)
    _, bad = await _outbox()
    assert bad.attempts == mail.MAX_ATTEMPTS and bad.gave_up_at is not None
    async with get_sessionmaker()() as session:
        assert await mail.send_pending(session, mail_on, later + timedelta(days=1), sender) == (
            0,
            0,
        )
        status = await mail.outbox_status(session, mail_on)
    assert status == {
        "enabled": True,
        "waiting": 0,
        "gave_up": 1,
        "gave_up_lately": 1,
        "last_error": bad.last_error,
    }


@integration
async def test_dashboard_shows_email_state(client, mail_on: Settings) -> None:  # noqa: ANN001
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _sign_in(client, secret)
    async with get_sessionmaker()() as session:
        await mail.queue_email(session, mail_on, "x@example.org", "S", "B", "test")
        await session.commit()
    page = await client.get("/admin")
    assert "1 waiting to send" in page.text


@integration
async def test_dashboard_says_when_email_is_off(client) -> None:  # noqa: ANN001
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _sign_in(client, secret)
    page = await client.get("/admin")
    assert "Email is off" in page.text


@integration
async def test_new_notices_can_be_saved_while_a_batch_is_sending(  # noqa: ANN001
    db, mail_on: Settings
) -> None:
    import os

    from sqlalchemy import create_engine, text

    now = utcnow().replace(microsecond=0) + timedelta(seconds=1)
    async with get_sessionmaker()() as session:
        await mail.queue_email(session, mail_on, "first@example.org", "S", "B", "test")
        await session.commit()
    inserted: list[bool] = []

    def sender(settings: Settings, row: EmailOutbox) -> None:
        # Another connection adds a notice mid-send. With a transaction (and
        # its gap locks) still open this would wait and time out.
        engine = create_engine(os.environ["DATABASE_URL_SYNC"])
        try:
            with engine.begin() as conn:
                conn.execute(text("SET SESSION innodb_lock_wait_timeout = 2"))
                conn.execute(
                    text(
                        "INSERT INTO email_outbox (to_addr, subject, body_text, kind, attempts,"
                        " last_error) VALUES ('second@example.org', 'S', 'B', 'test', 0, '')"
                    )
                )
            inserted.append(True)
        finally:
            engine.dispose()

    async with get_sessionmaker()() as session:
        assert await mail.send_pending(session, mail_on, now, sender) == (1, 0)
    assert inserted == [True]
    assert [r.to_addr for r in await _outbox()] == ["first@example.org", "second@example.org"]


@integration
async def test_a_contact_disabled_after_queueing_gets_nothing(  # noqa: ANN001
    client, mail_on: Settings
) -> None:
    from app.models import CustomerUser

    me, dept_id = await _signed_in_customer(client)
    async with get_sessionmaker()() as session:
        contact = (await session.execute(select(CustomerUser))).scalar_one()
        await mail.queue_email(
            session, mail_on, contact.email, "S", "B", "support_replied", customer=contact
        )
        await session.commit()
        contact.is_active = False
        await session.commit()
    sent: list[str] = []
    now = utcnow().replace(microsecond=0) + timedelta(seconds=1)
    async with get_sessionmaker()() as session:
        result = await mail.send_pending(
            session, mail_on, now, lambda s, row: sent.append(row.to_addr)
        )
    assert result == (0, 0) and sent == []
    [row] = await _outbox()
    assert row.gave_up_at is not None and "can no longer sign in" in row.last_error


@integration
async def test_only_the_primary_contact_stands_in_for_the_opener(db) -> None:  # noqa: ANN001
    from app.models import CustomerUser
    from app.security import hash_password
    from tests.test_portal import _make_department

    dept_id = await _make_department()
    async with get_sessionmaker()() as session:
        secondary = CustomerUser(
            department_id=dept_id,
            name="Lee",
            email="lee@example.org",
            role="",
            phone="",
            is_primary=False,
            password_hash=hash_password("a long customer password"),
            totp_enabled=True,
            failed_logins=0,
            is_active=True,
        )
        session.add(secondary)
        await session.commit()
        assert await mail.contact_for_department(session, dept_id) is None
        secondary.is_primary = True
        await session.commit()
        found = await mail.contact_for_department(session, dept_id)
        assert found is not None and found.email == "lee@example.org"


@integration
async def test_reply_alerts_for_a_disabled_owner_go_to_the_inbox(  # noqa: ANN001
    db, mail_on: Settings
) -> None:
    from app.models import AdminUser
    from app.security import hash_password

    async with get_sessionmaker()() as session:
        owner = AdminUser(
            email="riley@example.org",
            password_hash=hash_password("another long password"),
            totp_enabled=False,
            failed_logins=0,
            is_active=True,
        )
        session.add(owner)
        await session.commit()
        await mail.queue_email(session, mail_on, owner.email, "S", "B", "customer_replied")
        await session.commit()
        owner.is_active = False
        await session.commit()
    sent: list[str] = []
    now = utcnow().replace(microsecond=0) + timedelta(seconds=1)
    async with get_sessionmaker()() as session:
        await mail.send_pending(session, mail_on, now, lambda s, row: sent.append(row.to_addr))
    assert sent == ["alerts@example.org"]


# Website leads --------------------------------------------------------------


@pytest.mark.integration
async def test_new_quote_and_contact_requests_alert_the_inbox(
    client, mail_on
) -> None:  # noqa: ANN001
    from tests.test_forms import VALID_CONTACT, VALID_QUOTE
    from tests.test_forms import _token as form_token

    for path, data in (("/quote", VALID_QUOTE), ("/contact", VALID_CONTACT)):
        token = await form_token(client, path)
        sent = await client.post(path, data={**data, "form_token": token})
        assert sent.status_code == 303
    quote, contact = await _outbox()
    assert quote.to_addr == contact.to_addr == "alerts@example.org"
    assert quote.kind == "quote_request_received"
    assert quote.subject == f"New quote request from {VALID_QUOTE['department_name']}"
    assert "https://site.example/admin/quotes/" in quote.body_text
    assert contact.kind == "contact_message_received"
    assert "https://site.example/admin/contacts/" in contact.body_text
    # Like ticket notices, no message text is copied into the email.
    assert VALID_QUOTE["message"] not in quote.body_text
    assert VALID_CONTACT["message"] not in contact.body_text


@pytest.mark.integration
async def test_requests_are_stored_without_email_set_up(client) -> None:  # noqa: ANN001
    from tests.test_forms import VALID_CONTACT
    from tests.test_forms import _token as form_token

    token = await form_token(client, "/contact")
    sent = await client.post("/contact", data={**VALID_CONTACT, "form_token": token})
    assert sent.status_code == 303
    assert await _outbox() == []


async def test_an_odd_failure_does_not_stop_the_other_emails(  # noqa: ANN001
    db, mail_on: Settings
) -> None:
    now = utcnow().replace(microsecond=0)
    async with get_sessionmaker()() as session:
        for to in ("odd@example.org", "ok@example.org"):
            await mail.queue_email(session, mail_on, to, "Subject", "Body", "test")
        await session.commit()

    def sender(settings: Settings, row: EmailOutbox) -> None:
        if row.to_addr.startswith("odd"):
            raise IndexError("string index out of range")  # what email's parser raises

    async with get_sessionmaker()() as session:
        assert await mail.send_pending(session, mail_on, now, sender) == (1, 1)
    odd, ok = await _outbox()
    assert ok.sent_at is not None and odd.sent_at is None
    assert odd.last_error.startswith("IndexError")
