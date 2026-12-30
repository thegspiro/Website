from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pyotp
import pytest
from sqlalchemy import select

from app.admin_auth import utcnow
from app.config import get_settings
from app.db import get_sessionmaker
from app.models import (
    CustomerAuditLog,
    CustomerInvite,
    CustomerSession,
    CustomerUser,
    Department,
    Ticket,
    TicketMessage,
)
from app.ratelimit import get_redis
from app.security import encrypt_secret, hash_password, token_hash
from tests.test_admin import _make_admin, _sign_in, _token

pytestmark = pytest.mark.integration

PORTAL = {"X-Requested-With": "logbook-portal"}
CUSTOMER_PASSWORD = "a long customer password"


async def _make_department(name: str = "Oakville Fire Department") -> int:
    async with get_sessionmaker()() as session:
        dept = Department(
            name=name,
            department_type="volunteer",
            location="Oakville",
            hosting="unraid",
            admin_notes="private note about budget",
        )
        session.add(dept)
        await session.commit()
        return dept.id


async def _make_customer(
    dept_id: int, email: str = "chief@example.org", secret: str | None = None
) -> int:
    async with get_sessionmaker()() as session:
        user = CustomerUser(
            department_id=dept_id,
            name="Dana Ruiz",
            email=email,
            role="Chief",
            phone="",
            is_primary=True,
            password_hash=hash_password(CUSTOMER_PASSWORD) if secret else None,
            totp_secret_enc=encrypt_secret(get_settings(), secret) if secret else None,
            totp_enabled=bool(secret),
            failed_logins=0,
            is_active=True,
        )
        session.add(user)
        await session.commit()
        return user.id


async def _login(client, email: str, secret: str) -> dict:  # noqa: ANN001
    first = await client.post(
        "/api/portal/login",
        json={"email": email, "password": CUSTOMER_PASSWORD},
        headers=PORTAL,
    )
    assert first.status_code == 200, first.text
    second = await client.post(
        "/api/portal/mfa", json={"code": pyotp.TOTP(secret).now()}, headers=PORTAL
    )
    assert second.status_code == 200, second.text
    return second.json()


async def _signed_in_customer(
    client, dept_id: int | None = None
) -> tuple[dict, int]:  # noqa: ANN001
    dept_id = dept_id or await _make_department()
    secret = pyotp.random_base32()
    await _make_customer(dept_id, secret=secret)
    return await _login(client, "chief@example.org", secret), dept_id


def _write(me: dict) -> dict[str, str]:
    return {**PORTAL, "X-CSRF-Token": me["csrf_token"]}


# Request checks -----------------------------------------------------------


async def test_api_needs_the_portal_header(client) -> None:  # noqa: ANN001
    response = await client.post("/api/portal/login", json={"email": "a@b.co", "password": "x"})
    assert response.status_code == 403
    assert response.json() == {"detail": "Request not allowed"}


async def test_api_refuses_other_origins_and_form_posts(client) -> None:  # noqa: ANN001
    other = await client.post(
        "/api/portal/login",
        json={"email": "a@b.co", "password": "x"},
        headers={**PORTAL, "Origin": "https://evil.example"},
    )
    assert other.status_code == 403
    form = await client.post(
        "/api/portal/login", data={"email": "a@b.co", "password": "x"}, headers=PORTAL
    )
    assert form.status_code == 415


async def test_validation_errors_do_not_echo_passwords(client) -> None:  # noqa: ANN001
    response = await client.post(
        "/api/portal/invite/complete",
        json={"token": "t" * 30, "password": "shortpw", "code": "123456"},
        headers=PORTAL,
    )
    assert response.status_code == 422
    assert "shortpw" not in response.text
    assert response.json()["problems"][0]["field"] == "password"


async def test_signed_out_calls_get_401_json(client) -> None:  # noqa: ANN001
    response = await client.get("/api/portal/me", headers=PORTAL)
    assert response.status_code == 401
    assert response.json()["detail"] == "Sign in to continue"


# Invites ------------------------------------------------------------------


async def _admin_invite_link(client, dept_id: int, email: str) -> str:  # noqa: ANN001
    admin_secret = pyotp.random_base32()
    await _make_admin(admin_secret)
    await _sign_in(client, admin_secret)
    page = await client.get(f"/admin/departments/{dept_id}")
    csrf = _token(page.text, "csrf_token")
    added = await client.post(
        f"/admin/departments/{dept_id}/contacts",
        data={"csrf_token": csrf, "name": "Dana Ruiz", "email": email, "role": "Chief"},
    )
    assert added.status_code == 303, added.text
    async with get_sessionmaker()() as session:
        contact = (
            await session.execute(select(CustomerUser).where(CustomerUser.email == email))
        ).scalar_one()
    invited = await client.post(
        f"/admin/customers/{contact.id}/invite", data={"csrf_token": csrf, "intent": "invite"}
    )
    assert invited.status_code == 200
    assert invited.headers["cache-control"] == "no-store"
    match = re.search(r'value="http://testserver/portal/invite#([A-Za-z0-9_-]+)"', invited.text)
    assert match, invited.text
    # Sign the admin out so the test continues as the customer only.
    client.cookies.clear()
    return match.group(1)


@pytest.fixture
def base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "public_base_url", "http://testserver")


async def test_invite_sets_up_password_and_authenticator(client, base_url) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    token = await _admin_invite_link(client, dept_id, "chief@example.org")

    started = await client.post("/api/portal/invite/start", json={"token": token}, headers=PORTAL)
    assert started.status_code == 200
    data = started.json()
    assert data["email"] == "chief@example.org"
    assert data["department"] == "Oakville Fire Department"
    assert data["qr_svg"].lstrip().startswith("<?xml") and "<svg" in data["qr_svg"]
    assert started.headers["cache-control"] == "no-store"

    wrong = await client.post(
        "/api/portal/invite/complete",
        json={"token": token, "password": CUSTOMER_PASSWORD, "code": "000000"},
        headers=PORTAL,
    )
    assert wrong.status_code == 400

    done = await client.post(
        "/api/portal/invite/complete",
        json={
            "token": token,
            "password": CUSTOMER_PASSWORD,
            "code": pyotp.TOTP(data["secret"]).now(),
        },
        headers=PORTAL,
    )
    assert done.status_code == 200, done.text
    me = done.json()
    assert me["user"]["email"] == "chief@example.org"
    assert (await client.get("/api/portal/me", headers=PORTAL)).status_code == 200

    # The link works once.
    again = await client.post("/api/portal/invite/start", json={"token": token}, headers=PORTAL)
    assert again.status_code == 404

    async with get_sessionmaker()() as session:
        user = (await session.execute(select(CustomerUser))).scalar_one()
        assert user.totp_enabled and user.password_hash
        invite = (await session.execute(select(CustomerInvite))).scalar_one()
        assert invite.used_at is not None and invite.totp_secret_enc is None
        assert invite.token_hash == token_hash(token)


async def test_expired_invite_is_refused(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    user_id = await _make_customer(dept_id)
    async with get_sessionmaker()() as session:
        session.add(
            CustomerInvite(
                token_hash=token_hash("x" * 43),
                user_id=user_id,
                expires_at=utcnow() - timedelta(minutes=1),
            )
        )
        await session.commit()
    response = await client.post(
        "/api/portal/invite/start", json={"token": "x" * 43}, headers=PORTAL
    )
    assert response.status_code == 404
    assert "expired" in response.json()["detail"]


async def test_new_invite_cancels_the_old_one_and_resets_sign_in(  # noqa: ANN001
    client, base_url
) -> None:
    dept_id = await _make_department()
    first = await _admin_invite_link(client, dept_id, "chief@example.org")
    async with get_sessionmaker()() as session:
        contact = (await session.execute(select(CustomerUser))).scalar_one()
        contact.password_hash = hash_password(CUSTOMER_PASSWORD)
        secret = pyotp.random_base32()
        contact.totp_secret_enc = encrypt_secret(get_settings(), secret)
        contact.totp_enabled = True
        await session.commit()
        contact_id = contact.id
    await _login(client, "chief@example.org", secret)
    customer_cookies = dict(client.cookies)

    client.cookies.clear()
    admin_secret = pyotp.random_base32()
    async with get_sessionmaker()() as session:
        from app.models import AdminUser

        admin = (await session.execute(select(AdminUser))).scalar_one()
        admin.totp_secret_enc = encrypt_secret(get_settings(), admin_secret)
        admin.totp_last_step = None
        await session.commit()
    await _sign_in(client, admin_secret)
    page = await client.get(f"/admin/departments/{dept_id}")
    assert "Reset sign-in" in page.text
    reset = await client.post(
        f"/admin/customers/{contact_id}/invite",
        data={"csrf_token": _token(page.text, "csrf_token"), "intent": _token(page.text, "intent")},
    )
    assert "were cleared and they were signed out" in reset.text

    client.cookies.clear()
    for name, value in customer_cookies.items():
        client.cookies.set(name, value)
    assert (await client.get("/api/portal/me", headers=PORTAL)).status_code == 401
    old = await client.post("/api/portal/invite/start", json={"token": first}, headers=PORTAL)
    assert old.status_code == 404
    login = await client.post(
        "/api/portal/login",
        json={"email": "chief@example.org", "password": CUSTOMER_PASSWORD},
        headers=PORTAL,
    )
    assert login.status_code == 401


# Sign-in ------------------------------------------------------------------


async def test_password_alone_is_not_signed_in(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    await _make_customer(dept_id, secret=pyotp.random_base32())
    first = await client.post(
        "/api/portal/login",
        json={"email": "chief@example.org", "password": CUSTOMER_PASSWORD},
        headers=PORTAL,
    )
    assert first.json() == {"next": "code"}
    assert (await client.get("/api/portal/me", headers=PORTAL)).status_code == 401


async def test_unknown_email_and_unfinished_account_look_like_wrong_password(  # noqa: ANN001
    client,
) -> None:
    dept_id = await _make_department()
    await _make_customer(dept_id, email="invited@example.org")
    responses = [
        await client.post(
            "/api/portal/login",
            json={"email": email, "password": CUSTOMER_PASSWORD},
            headers=PORTAL,
        )
        for email in ("nobody@example.org", "invited@example.org")
    ]
    assert [r.status_code for r in responses] == [401, 401]
    assert responses[0].json() == responses[1].json()


async def test_customer_account_locks_after_failures(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    secret = pyotp.random_base32()
    await _make_customer(dept_id, secret=secret)
    attacker = {**PORTAL, "CF-Connecting-IP": "203.0.113.7"}
    chief = {**PORTAL, "CF-Connecting-IP": "198.51.100.20"}
    for _ in range(5):
        await client.post(
            "/api/portal/login",
            json={"email": "chief@example.org", "password": "wrong password here"},
            headers=attacker,
        )
    right = await client.post(
        "/api/portal/login",
        json={"email": "chief@example.org", "password": CUSTOMER_PASSWORD},
        headers=attacker,
    )
    assert right.status_code == 401
    # The lock is per account and address: the chief can still sign in from
    # their own address, so a stranger cannot lock them out.
    client.cookies.clear()
    elsewhere = await client.post(
        "/api/portal/login",
        json={"email": "chief@example.org", "password": CUSTOMER_PASSWORD},
        headers=chief,
    )
    assert elsewhere.status_code == 200
    code = await client.post(
        "/api/portal/mfa", json={"code": pyotp.TOTP(secret).now()}, headers=chief
    )
    assert code.status_code == 200


async def test_wrong_codes_lock_the_account_from_that_address(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    secret = pyotp.random_base32()
    await _make_customer(dept_id, secret=secret)
    login = {"email": "chief@example.org", "password": CUSTOMER_PASSWORD}
    first = await client.post("/api/portal/login", json=login, headers=PORTAL)
    assert first.status_code == 200
    for _ in range(5):
        await client.post("/api/portal/mfa", json={"code": "000000"}, headers=PORTAL)
    # Even the right code is refused from this address now.
    right = await client.post(
        "/api/portal/mfa", json={"code": pyotp.TOTP(secret).now()}, headers=PORTAL
    )
    assert right.status_code == 401
    again = await client.post("/api/portal/login", json=login, headers=PORTAL)
    assert again.status_code == 401


async def test_new_credentials_start_a_fresh_failure_count(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    user_id = await _make_customer(dept_id, secret=pyotp.random_base32())
    for _ in range(5):
        await client.post(
            "/api/portal/login",
            json={"email": "chief@example.org", "password": "wrong password here"},
            headers=PORTAL,
        )
    # A reset invite stores a new password hash (completing one is covered by
    # the invite tests); the lock earned against the old one no longer applies.
    async with get_sessionmaker()() as session:
        user = await session.get(CustomerUser, user_id)
        user.password_hash = hash_password("a brand new password")
        await session.commit()
    fresh = await client.post(
        "/api/portal/login",
        json={"email": "chief@example.org", "password": "a brand new password"},
        headers=PORTAL,
    )
    assert fresh.status_code == 200


async def test_retries_while_locked_do_not_extend_the_lock(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    secret = pyotp.random_base32()
    await _make_customer(dept_id, secret=secret)
    login = {"email": "chief@example.org", "password": CUSTOMER_PASSWORD}
    assert (await client.post("/api/portal/login", json=login, headers=PORTAL)).status_code == 200
    for _ in range(5):
        await client.post("/api/portal/mfa", json={"code": "000000"}, headers=PORTAL)
    redis = get_redis()
    [key] = await redis.keys("portal-fail:*")
    # Pretend most of the lock has passed, then retry with the right code.
    await redis.expire(key, 60)
    retry = await client.post(
        "/api/portal/mfa", json={"code": pyotp.TOTP(secret).now()}, headers=PORTAL
    )
    assert retry.status_code == 401
    assert 0 < await redis.ttl(key) <= 60


async def test_wrong_codes_from_many_addresses_pause_the_account(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    secret = pyotp.random_base32()
    await _make_customer(dept_id, secret=secret)
    login = {"email": "chief@example.org", "password": CUSTOMER_PASSWORD}

    async def from_address(address: str, codes: list[str]) -> list[int]:
        client.cookies.clear()
        headers = {**PORTAL, "CF-Connecting-IP": address}
        first = await client.post("/api/portal/login", json=login, headers=headers)
        assert first.status_code == 200
        return [
            (await client.post("/api/portal/mfa", json={"code": c}, headers=headers)).status_code
            for c in codes
        ]

    # Four wrong codes from each of five addresses: no address reaches its own
    # lock, but together they reach the account-wide cap of 20.
    for n in range(5):
        await from_address(f"203.0.113.{n + 1}", ["000000"] * 4)
    # Now even the right code from a fresh address is refused for a while.
    assert await from_address("198.51.100.9", [pyotp.TOTP(secret).now()]) == [401]


async def test_replayed_code_is_refused(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    secret = pyotp.random_base32()
    await _make_customer(dept_id, secret=secret)
    me = await _login(client, "chief@example.org", secret)
    await client.post("/api/portal/logout", json={}, headers=_write(me))
    await client.post(
        "/api/portal/login",
        json={"email": "chief@example.org", "password": CUSTOMER_PASSWORD},
        headers=PORTAL,
    )
    replay = await client.post(
        "/api/portal/mfa", json={"code": pyotp.TOTP(secret).now()}, headers=PORTAL
    )
    assert replay.status_code == 401


async def test_logout_ends_the_session(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    out = await client.post("/api/portal/logout", json={}, headers=_write(me))
    assert out.status_code == 200
    assert (await client.get("/api/portal/me", headers=PORTAL)).status_code == 401
    async with get_sessionmaker()() as session:
        assert (await session.execute(select(CustomerSession))).first() is None
        actions = [a.action for a in (await session.execute(select(CustomerAuditLog))).scalars()]
    assert "login_ok" in actions and "logout" in actions


async def test_disabling_a_contact_signs_them_out(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    async with get_sessionmaker()() as session:
        user = (await session.execute(select(CustomerUser))).scalar_one()
        user.is_active = False
        await session.commit()
    assert (await client.get("/api/portal/me", headers=PORTAL)).status_code == 401


# Department and tickets ---------------------------------------------------


async def test_department_page_hides_private_notes(client) -> None:  # noqa: ANN001
    await _signed_in_customer(client)
    response = await client.get("/api/portal/department", headers=PORTAL)
    assert response.status_code == 200
    body = response.json()
    assert body["department"]["name"] == "Oakville Fire Department"
    assert body["contacts"][0]["is_primary"] is True
    assert "private note" not in response.text


async def test_writes_need_the_csrf_token(client) -> None:  # noqa: ANN001
    await _signed_in_customer(client)
    response = await client.post(
        "/api/portal/tickets", json={"subject": "Help", "body": "Hello"}, headers=PORTAL
    )
    assert response.status_code == 403


async def test_ticket_life_cycle(client) -> None:  # noqa: ANN001
    me, dept_id = await _signed_in_customer(client)
    created = await client.post(
        "/api/portal/tickets",
        json={"subject": "  Upgrade to the new release  ", "body": "We are on an old version."},
        headers=_write(me),
    )
    assert created.status_code == 201
    ticket_id = created.json()["id"]

    listed = (await client.get("/api/portal/tickets", headers=PORTAL)).json()
    assert [t["subject"] for t in listed["tickets"]] == ["Upgrade to the new release"]
    assert listed["tickets"][0]["status"] == "new"

    reply = await client.post(
        f"/api/portal/tickets/{ticket_id}/messages",
        json={"body": "<script>alert(1)</script>"},
        headers=_write(me),
    )
    assert reply.status_code == 201 and reply.json()["status"] == "waiting_on_us"
    detail = (await client.get(f"/api/portal/tickets/{ticket_id}", headers=PORTAL)).json()
    assert [m["author_name"] for m in detail["messages"]] == ["Dana Ruiz", "Dana Ruiz"]
    # Stored as written; the app shows it as text, never as HTML.
    assert detail["messages"][1]["body"] == "<script>alert(1)</script>"

    async with get_sessionmaker()() as session:
        ticket = await session.get(Ticket, ticket_id)
        ticket.status = "closed"
        await session.commit()
    closed = await client.post(
        f"/api/portal/tickets/{ticket_id}/messages", json={"body": "One more"}, headers=_write(me)
    )
    assert closed.status_code == 409


async def test_other_departments_tickets_are_hidden(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    other_dept = await _make_department("Elm Grove EMS")
    async with get_sessionmaker()() as session:
        ticket = Ticket(department_id=other_dept, subject="Theirs", status="new")
        session.add(ticket)
        await session.commit()
        other_id = ticket.id
    assert (await client.get(f"/api/portal/tickets/{other_id}", headers=PORTAL)).status_code == 404
    reply = await client.post(
        f"/api/portal/tickets/{other_id}/messages", json={"body": "hi"}, headers=_write(me)
    )
    assert reply.status_code == 404
    assert (await client.get("/api/portal/tickets", headers=PORTAL)).json()["tickets"] == []


async def test_admin_reply_reaches_the_customer(client) -> None:  # noqa: ANN001
    me, dept_id = await _signed_in_customer(client)
    created = await client.post(
        "/api/portal/tickets", json={"subject": "Backups", "body": "How?"}, headers=_write(me)
    )
    ticket_id = created.json()["id"]
    customer_cookies = dict(client.cookies)

    client.cookies.clear()
    admin_secret = pyotp.random_base32()
    await _make_admin(admin_secret)
    await _sign_in(client, admin_secret)
    listing = await client.get("/admin/tickets")
    assert "Backups" in listing.text and "Oakville Fire Department" in listing.text
    page = await client.get(f"/admin/tickets/{ticket_id}")
    assert page.status_code == 200 and "How?" in page.text
    saved = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            "version": _token(page.text, "version"),
            "body": "Use mysqldump nightly.",
            "status": "waiting_on_customer",
        },
    )
    assert saved.status_code == 303
    bad = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            "version": _token(page.text, "version"),
            "status": "made_up",
        },
    )
    assert bad.status_code == 422

    client.cookies.clear()
    for name, value in customer_cookies.items():
        client.cookies.set(name, value)
    detail = (await client.get(f"/api/portal/tickets/{ticket_id}", headers=PORTAL)).json()
    assert detail["ticket"]["status"] == "waiting_on_customer"
    assert detail["messages"][-1]["author_name"] == "The Logbook support"
    assert "admin@example.org" not in str(detail)


# Admin department pages ---------------------------------------------------


async def test_admin_department_forms(client) -> None:  # noqa: ANN001
    admin_secret = pyotp.random_base32()
    await _make_admin(admin_secret)
    await _sign_in(client, admin_secret)
    page = await client.get("/admin/departments")
    csrf = _token(page.text, "csrf_token")

    bad = await client.post(
        "/admin/departments",
        data={"csrf_token": csrf, "name": "X", "department_type": "nope", "hosting": "unraid"},
    )
    assert bad.status_code == 422
    assert "Choose a department type" in bad.text

    made = await client.post(
        "/admin/departments",
        data={
            "csrf_token": csrf,
            "name": "Oakville Fire Department",
            "department_type": "volunteer",
            "hosting": "unraid",
        },
    )
    assert made.status_code == 303
    dept_url = made.headers["location"]
    detail = await client.get(dept_url)
    # The details form's version; the plan form above it has its own.
    details_form = detail.text.split(f'action="{dept_url}" ', 1)[1]
    version = _token(details_form, "version")

    first = await client.post(
        f"{dept_url}/contacts",
        data={"csrf_token": csrf, "name": "Dana Ruiz", "email": "Chief@Example.org"},
    )
    assert first.status_code == 303
    duplicate = await client.post(
        f"{dept_url}/contacts",
        data={"csrf_token": csrf, "name": "Someone Else", "email": "chief@example.org"},
    )
    assert duplicate.status_code == 422
    assert "Another contact already uses this email" in duplicate.text
    async with get_sessionmaker()() as session:
        contact = (await session.execute(select(CustomerUser))).scalar_one()
    # Stored lower-case, and the first contact becomes the primary one.
    assert contact.email == "chief@example.org" and contact.is_primary

    saved = await client.post(
        dept_url,
        data={
            "csrf_token": csrf,
            "version": version,
            "name": "Oakville Fire Dept.",
            "department_type": "volunteer",
            "hosting": "docker",
            "admin_notes": "",
        },
    )
    assert saved.status_code == 303
    stale = await client.post(
        dept_url,
        data={
            "csrf_token": csrf,
            "version": version,
            "name": "Stale edit",
            "department_type": "volunteer",
            "hosting": "docker",
        },
    )
    assert stale.status_code == 409


async def test_admin_customer_pages_need_sign_in_and_csrf(client) -> None:  # noqa: ANN001
    assert (await client.get("/admin/departments")).status_code == 303
    assert (await client.get("/admin/tickets")).status_code == 303
    admin_secret = pyotp.random_base32()
    await _make_admin(admin_secret)
    await _sign_in(client, admin_secret)
    response = await client.post(
        "/admin/departments",
        data={"name": "Oakville", "department_type": "volunteer", "hosting": "unraid"},
    )
    assert response.status_code == 403


# Serving the app ----------------------------------------------------------


@pytest.fixture
def portal_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    build = tmp_path / "portal"
    (build / "assets").mkdir(parents=True)
    (build / "index.html").write_text("<!doctype html><title>Portal</title>", "utf-8")
    (build / "assets" / "app-123.js").write_text("console.log(1)", "utf-8")
    (tmp_path / "secret.txt").write_text("outside", "utf-8")
    monkeypatch.setattr(get_settings(), "portal_dir", str(build))
    return build


async def test_portal_app_is_served(client, portal_build: Path) -> None:  # noqa: ANN001
    assert (await client.get("/portal")).headers["location"] == "/portal/"
    shell = await client.get("/portal/tickets/12")
    assert shell.status_code == 200 and "<title>Portal</title>" in shell.text
    assert shell.headers["cache-control"] == "no-cache"
    asset = await client.get("/portal/assets/app-123.js")
    assert asset.status_code == 200 and "immutable" in asset.headers["cache-control"]
    assert (await client.get("/portal/assets/missing.js")).status_code == 404
    escape = await client.get("/portal/..%2Fsecret.txt")
    assert "outside" not in escape.text


async def test_portal_without_a_build_says_so(
    client, tmp_path: Path, monkeypatch
) -> None:  # noqa: ANN001
    monkeypatch.setattr(get_settings(), "portal_dir", str(tmp_path / "none"))
    response = await client.get("/portal/")
    assert response.status_code == 503


async def test_stale_close_does_not_hide_a_new_customer_reply(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    created = await client.post(
        "/api/portal/tickets", json={"subject": "Printer", "body": "It jams."}, headers=_write(me)
    )
    ticket_id = created.json()["id"]
    customer_cookies = dict(client.cookies)

    client.cookies.clear()
    admin_secret = pyotp.random_base32()
    await _make_admin(admin_secret)
    await _sign_in(client, admin_secret)
    page = await client.get(f"/admin/tickets/{ticket_id}")
    admin_cookies = dict(client.cookies)

    # The customer replies while the admin's page is open.
    client.cookies.clear()
    for name, value in customer_cookies.items():
        client.cookies.set(name, value)
    await client.post(
        f"/api/portal/tickets/{ticket_id}/messages",
        json={"body": "It still jams."},
        headers=_write(me),
    )

    client.cookies.clear()
    for name, value in admin_cookies.items():
        client.cookies.set(name, value)
    stale = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            "version": _token(page.text, "version"),
            "body": "Closing this.",
            "status": "closed",
        },
    )
    assert stale.status_code == 409
    # The conflict page shows the new reply and keeps the unsent draft.
    assert "It still jams." in stale.text
    assert ">Closing this.</textarea>" in stale.text
    assert "no-store" in stale.headers["cache-control"]
    async with get_sessionmaker()() as session:
        assert (await session.get(Ticket, ticket_id)).status == "waiting_on_us"
    retry = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={
            "csrf_token": _token(stale.text, "csrf_token"),
            "version": _token(stale.text, "version"),
            "body": "Closing this.",
            "status": "closed",
        },
    )
    assert retry.status_code == 303
    async with get_sessionmaker()() as session:
        ticket = await session.get(Ticket, ticket_id)
        assert ticket.status == "closed"
        bodies = [m.body for m in (await session.execute(select(TicketMessage))).scalars()]
    # Sent once, only after the admin saw the customer's reply.
    assert bodies == ["It jams.", "It still jams.", "Closing this."]


async def test_stale_invite_button_does_not_reset_a_new_sign_in(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    contact_id = await _make_customer(dept_id)
    admin_secret = pyotp.random_base32()
    await _make_admin(admin_secret)
    await _sign_in(client, admin_secret)
    page = await client.get(f"/admin/departments/{dept_id}")
    assert _token(page.text, "intent") == "invite"

    # The contact finishes signing up while the page is open.
    async with get_sessionmaker()() as session:
        contact = await session.get(CustomerUser, contact_id)
        contact.password_hash = hash_password(CUSTOMER_PASSWORD)
        contact.totp_secret_enc = encrypt_secret(get_settings(), pyotp.random_base32())
        contact.totp_enabled = True
        await session.commit()

    stale = await client.post(
        f"/admin/customers/{contact_id}/invite",
        data={"csrf_token": _token(page.text, "csrf_token"), "intent": "invite"},
    )
    assert stale.status_code == 409
    async with get_sessionmaker()() as session:
        contact = await session.get(CustomerUser, contact_id)
        assert contact.totp_enabled and contact.password_hash
        assert (await session.execute(select(CustomerInvite))).first() is None


async def test_origin_with_an_explicit_default_port_matches(  # noqa: ANN001
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "public_base_url", "https://thelogbook.us:443")
    body = {"email": "nobody@example.org", "password": "x" * 20}
    same = await client.post(
        "/api/portal/login", json=body, headers={**PORTAL, "Origin": "https://TheLogbook.us"}
    )
    assert same.status_code == 401
    other_port = await client.post(
        "/api/portal/login", json=body, headers={**PORTAL, "Origin": "https://thelogbook.us:8443"}
    )
    assert other_port.status_code == 403
    opaque = await client.post("/api/portal/login", json=body, headers={**PORTAL, "Origin": "null"})
    assert opaque.status_code == 403


async def test_ticket_version_sees_a_reply_committed_after_the_snapshot(db) -> None:  # noqa: ANN001
    from app.routes.admin_customers import _last_message_id

    dept_id = await _make_department()
    async with get_sessionmaker()() as setup:
        ticket = Ticket(department_id=dept_id, subject="Printer", status="waiting_on_us")
        setup.add(ticket)
        await setup.flush()
        setup.add(TicketMessage(ticket_id=ticket.id, author_type="customer", body="first"))
        await setup.commit()
        ticket_id = ticket.id

    async with get_sessionmaker()() as admin:
        # The admin request's first read (its session check) fixes the snapshot.
        assert await _last_message_id(admin, ticket_id) is not None
        async with get_sessionmaker()() as customer:
            reply = TicketMessage(ticket_id=ticket_id, author_type="customer", body="second")
            customer.add(reply)
            await customer.commit()
            reply_id = reply.id
        await admin.execute(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
        assert await _last_message_id(admin, ticket_id, locking=True) == reply_id
        await admin.rollback()


async def test_a_message_the_database_cannot_hold_is_refused(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    body = "🚒" * 17000  # under 20,000 characters, over 65,535 bytes
    opened = await client.post(
        "/api/portal/tickets", json={"subject": "Login", "body": body}, headers=_write(me)
    )
    assert opened.status_code == 422 and "too long" in opened.json()["detail"]
    created = await client.post(
        "/api/portal/tickets", json={"subject": "Login", "body": "Help"}, headers=_write(me)
    )
    replied = await client.post(
        f"/api/portal/tickets/{created.json()['id']}/messages",
        json={"body": body},
        headers=_write(me),
    )
    assert replied.status_code == 422


async def test_a_mangled_csrf_token_is_refused(client) -> None:  # noqa: ANN001
    await _signed_in_customer(client)
    response = await client.post(
        "/api/portal/tickets",
        json={"subject": "Login", "body": "Help"},
        headers={b"X-Requested-With": b"logbook-portal", b"X-CSRF-Token": b"\xe9"},
    )
    assert response.status_code == 403
