from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from sqlalchemy import select

from app.admin_auth import utcnow
from app.config import get_settings
from app.db import get_sessionmaker
from app.models import AdminAuditLog, AdminSession, AdminUser, QuoteRequest
from app.security import encrypt_secret, hash_password

pytestmark = pytest.mark.integration

EMAIL = "admin@example.org"
PASSWORD = "a long admin password"


async def _make_admin(secret: str, *, totp_enabled: bool = True) -> int:
    async with get_sessionmaker()() as session:
        user = AdminUser(
            email=EMAIL,
            password_hash=hash_password(PASSWORD),
            totp_secret_enc=encrypt_secret(get_settings(), secret),
            totp_enabled=totp_enabled,
            failed_logins=0,
            is_active=True,
        )
        session.add(user)
        await session.commit()
        return user.id


def _token(html: str, name: str = "form_token") -> str:
    match = re.search(rf'name="{name}" value="([^"]+)"', html)
    assert match, html
    return match.group(1)


async def _password_step(client, password: str = PASSWORD):  # noqa: ANN001, ANN202
    page = await client.get("/admin/login")
    return await client.post(
        "/admin/login",
        data={"email": EMAIL, "password": password, "form_token": _token(page.text)},
    )


async def _sign_in(client, secret: str) -> None:  # noqa: ANN001
    assert (await _password_step(client)).headers["location"] == "/admin/mfa"
    page = await client.get("/admin/mfa")
    code = pyotp.TOTP(secret).now()
    response = await client.post("/admin/mfa", data={"code": code, "form_token": _token(page.text)})
    assert response.status_code == 303 and response.headers["location"] == "/admin"


async def test_dashboard_requires_sign_in(client) -> None:  # noqa: ANN001
    response = await client.get("/admin")
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/login"


async def test_full_sign_in_and_sign_out(client) -> None:  # noqa: ANN001
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _sign_in(client, secret)
    dashboard = await client.get("/admin")
    assert dashboard.status_code == 200
    assert "Signed in as admin@example.org" in dashboard.text
    assert dashboard.headers["cache-control"] == "no-store"
    assert "noindex" in dashboard.headers["x-robots-tag"]

    csrf = _token(dashboard.text, "csrf_token")
    out = await client.post("/admin/logout", data={"csrf_token": csrf})
    assert out.status_code == 303
    assert (await client.get("/admin")).status_code == 303


async def test_password_alone_does_not_reach_dashboard(client) -> None:  # noqa: ANN001
    await _make_admin(pyotp.random_base32())
    await _password_step(client)
    assert (await client.get("/admin")).status_code == 303


async def test_wrong_password_and_unknown_email_look_the_same(client) -> None:  # noqa: ANN001
    await _make_admin(pyotp.random_base32())
    wrong = await _password_step(client, "not the password at all")
    page = await client.get("/admin/login")
    unknown = await client.post(
        "/admin/login",
        data={"email": "nobody@example.org", "password": "x" * 20, "form_token": _token(page.text)},
    )
    assert wrong.status_code == unknown.status_code == 401
    assert (
        "Incorrect email or password." in wrong.text
        and "Incorrect email or password." in unknown.text
    )


async def test_account_locks_after_repeated_failures(client) -> None:  # noqa: ANN001
    secret = pyotp.random_base32()
    await _make_admin(secret)
    for _ in range(5):
        await _password_step(client, "wrong password here")
    # The right password is refused while the account is locked.
    assert (await _password_step(client)).status_code == 401
    async with get_sessionmaker()() as session:
        user = (await session.execute(select(AdminUser))).scalar_one()
        assert user.locked_until is not None and user.locked_until > utcnow()


async def test_wrong_and_replayed_totp_codes_fail(client) -> None:  # noqa: ANN001
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _password_step(client)
    page = await client.get("/admin/mfa")
    bad = await client.post("/admin/mfa", data={"code": "000000", "form_token": _token(page.text)})
    assert bad.status_code == 401

    code = pyotp.TOTP(secret).now()
    page = await client.get("/admin/mfa")
    ok = await client.post("/admin/mfa", data={"code": code, "form_token": _token(page.text)})
    assert ok.status_code == 303

    # Same code in a second sign-in is refused.
    client.cookies.clear()
    await _password_step(client)
    page = await client.get("/admin/mfa")
    replay = await client.post("/admin/mfa", data={"code": code, "form_token": _token(page.text)})
    assert replay.status_code == 401


async def test_admin_without_authenticator_cannot_sign_in(client) -> None:  # noqa: ANN001
    await _make_admin(pyotp.random_base32(), totp_enabled=False)
    response = await _password_step(client)
    assert response.status_code == 403


async def test_expired_session_is_rejected(client) -> None:  # noqa: ANN001
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _sign_in(client, secret)
    async with get_sessionmaker()() as session:
        for row in (await session.execute(select(AdminSession))).scalars():
            row.expires_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
        await session.commit()
    assert (await client.get("/admin")).status_code == 303


async def test_status_update_needs_csrf_and_is_audited(client) -> None:  # noqa: ANN001
    secret = pyotp.random_base32()
    await _make_admin(secret)
    async with get_sessionmaker()() as session:
        quote = QuoteRequest(
            department_name="Dept",
            department_type="volunteer",
            contact_name="Pat",
            email="pat@example.org",
            hosting="unraid",
            services=["install"],
            message="Need help please",
        )
        session.add(quote)
        await session.commit()
        quote_id = quote.id
    await _sign_in(client, secret)

    detail = await client.get(f"/admin/quotes/{quote_id}")
    assert detail.status_code == 200 and "Need help please" in detail.text
    csrf = _token(detail.text, "csrf_token")

    forged = await client.post(
        f"/admin/quotes/{quote_id}", data={"status": "closed", "csrf_token": "forged"}
    )
    assert forged.status_code == 403

    bad_status = await client.post(
        f"/admin/quotes/{quote_id}", data={"status": "deleted", "csrf_token": csrf}
    )
    assert bad_status.status_code == 422

    ok = await client.post(
        f"/admin/quotes/{quote_id}",
        data={"status": "quoted", "admin_notes": "Sent quote", "csrf_token": csrf},
    )
    assert ok.status_code == 303
    async with get_sessionmaker()() as session:
        stored = await session.get(QuoteRequest, quote_id)
        assert (
            stored is not None and stored.status == "quoted" and stored.admin_notes == "Sent quote"
        )
        actions = [a.action for a in (await session.execute(select(AdminAuditLog))).scalars()]
    assert "login_ok" in actions and "quote_updated" in actions

    assert (await client.get("/admin/quotes/999999")).status_code == 404
