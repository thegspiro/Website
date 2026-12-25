from __future__ import annotations

import re

import pyotp
import pytest
from sqlalchemy import func, select

from app import cli
from app.admin_auth import utcnow
from app.config import get_settings
from app.db import get_sessionmaker
from app.models import (
    AdminAuditLog,
    AdminPasskey,
    AdminUser,
    CustomerAuditLog,
    CustomerPasskey,
    CustomerUser,
)
from app.passkeys import ADMIN, MAX_PASSKEYS, PORTAL, clean_name, rp_id, site_origin
from app.ratelimit import get_redis
from tests.passkey_device import Device
from tests.test_admin import EMAIL, PASSWORD, _make_admin, _password_step, _sign_in, _token
from tests.test_portal import (
    CUSTOMER_PASSWORD,
)
from tests.test_portal import PORTAL as HEADERS
from tests.test_portal import _login, _make_customer, _make_department, _signed_in_customer, _write

integration = pytest.mark.integration


@pytest.fixture(autouse=True)
def base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "public_base_url", "http://testserver")


async def _count(model) -> int:  # noqa: ANN001
    async with get_sessionmaker()() as session:
        return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def _actions(model) -> list[str]:  # noqa: ANN001
    async with get_sessionmaker()() as session:
        return list((await session.execute(select(model.action).order_by(model.id))).scalars())


async def _change(model, **values) -> None:  # noqa: ANN001, ANN003
    async with get_sessionmaker()() as session:
        row = (await session.execute(select(model))).scalar_one()
        for name, value in values.items():
            setattr(row, name, value)
        await session.commit()


# Settings -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "host", "origin"),
    [
        ("https://thelogbook.us", "thelogbook.us", "https://thelogbook.us"),
        ("https://TheLogbook.us:443", "thelogbook.us", "https://thelogbook.us"),
        ("http://localhost:8077", "localhost", "http://localhost:8077"),
    ],
)
def test_host_and_origin_come_from_the_public_address(
    monkeypatch: pytest.MonkeyPatch, address: str, host: str, origin: str
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "public_base_url", address)
    assert (rp_id(settings), site_origin(settings)) == (host, origin)


def test_names_and_handles() -> None:
    assert clean_name("  Work \n laptop ") == "Work laptop"
    assert clean_name("   ") == "Passkey"
    # The same id in both areas must not look like one account to a device.
    assert ADMIN.user_handle(1) != PORTAL.user_handle(1)


# Portal -------------------------------------------------------------------


async def _add(client, me: dict, device: Device, name: str = "Phone"):  # noqa: ANN001, ANN202
    options = await client.post(
        "/api/portal/passkeys/options", json={"password": CUSTOMER_PASSWORD}, headers=_write(me)
    )
    assert options.status_code == 200, options.text
    return await client.post(
        "/api/portal/passkeys",
        json={"name": name, "credential": device.create(options.json())},
        headers=_write(me),
    )


async def _use(client, device: Device):  # noqa: ANN001, ANN202
    options = await client.post("/api/portal/passkey/options", json={}, headers=HEADERS)
    assert options.status_code == 200, options.text
    return await client.post(
        "/api/portal/passkey/sign-in",
        json={"credential": device.answer(options.json())},
        headers=HEADERS,
    )


async def _contact_with_passkey(client) -> tuple[dict, Device]:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    device = Device()
    added = await _add(client, me, device)
    assert added.status_code == 201, added.text
    return me, device


@integration
async def test_contact_adds_a_passkey_and_signs_in_with_it(client) -> None:  # noqa: ANN001
    _, device = await _contact_with_passkey(client)
    client.cookies.clear()
    for _ in range(2):
        signed_in = await _use(client, device)
        assert signed_in.status_code == 200, signed_in.text
    me = signed_in.json()
    assert me["user"]["email"] == "chief@example.org"
    listed = await client.get("/api/portal/passkeys", headers=HEADERS)
    assert listed.headers["cache-control"] == "no-store"
    [passkey] = listed.json()["passkeys"]
    assert passkey["name"] == "Phone" and passkey["last_used_at"]

    removed = await client.request(
        "DELETE", f"/api/portal/passkeys/{passkey['id']}", json={}, headers=_write(me)
    )
    assert removed.status_code == 200
    client.cookies.clear()
    assert (await _use(client, device)).status_code == 401
    actions = await _actions(CustomerAuditLog)
    assert actions[-5:] == [
        "passkey_added",
        "login_passkey_ok",
        "login_passkey_ok",
        "passkey_removed",
        "login_passkey_failed",
    ]


@integration
async def test_options_ask_for_a_stored_and_confirmed_passkey(client) -> None:  # noqa: ANN001
    me, device = await _contact_with_passkey(client)
    options = (
        await client.post(
            "/api/portal/passkeys/options",
            json={"password": CUSTOMER_PASSWORD},
            headers=_write(me),
        )
    ).json()
    assert options["rp"]["id"] == "testserver"
    assert options["authenticatorSelection"]["userVerification"] == "required"
    assert options["authenticatorSelection"]["residentKey"] == "required"
    assert len(options["excludeCredentials"]) == 1
    sign_in = (await client.post("/api/portal/passkey/options", json={}, headers=HEADERS)).json()
    assert sign_in["userVerification"] == "required"
    # Naming credentials here would tell a stranger who has an account.
    assert not sign_in.get("allowCredentials")


@integration
async def test_adding_needs_the_password_and_csrf(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    no_csrf = await client.post(
        "/api/portal/passkeys/options", json={"password": CUSTOMER_PASSWORD}, headers=HEADERS
    )
    assert no_csrf.status_code == 403
    for _ in range(5):
        wrong = await client.post(
            "/api/portal/passkeys/options", json={"password": "wrong"}, headers=_write(me)
        )
        assert wrong.status_code == 400
    # Five wrong ones pause it, even for the right password.
    paused = await client.post(
        "/api/portal/passkeys/options", json={"password": CUSTOMER_PASSWORD}, headers=_write(me)
    )
    assert paused.status_code == 429
    # Without asking first there is nothing to answer.
    device = Device()
    device_answer = device.create(
        {"user": {"id": "eA"}, "rp": {"id": "testserver"}, "challenge": "eA"}
    )
    skipped = await client.post(
        "/api/portal/passkeys", json={"name": "x", "credential": device_answer}, headers=_write(me)
    )
    assert skipped.status_code == 400
    assert await _count(CustomerPasskey) == 0


@integration
async def test_adding_refuses_the_wrong_site_or_an_unchecked_person(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    assert (await _add(client, me, Device("https://evil.example"))).status_code == 400
    assert (await _add(client, me, Device(checks_user=False))).status_code == 400
    assert await _count(CustomerPasskey) == 0


@integration
async def test_same_passkey_and_too_many_are_refused(client) -> None:  # noqa: ANN001
    me, device = await _contact_with_passkey(client)
    assert (await _add(client, me, device)).status_code == 400
    async with get_sessionmaker()() as session:
        user_id = (await session.execute(select(CustomerUser.id))).scalar_one()
        for n in range(MAX_PASSKEYS - 1):
            session.add(
                CustomerPasskey(
                    user_id=user_id, credential_id=b"c%d" % n, public_key=b"k", name=str(n)
                )
            )
        await session.commit()
    full = await client.post(
        "/api/portal/passkeys/options", json={"password": CUSTOMER_PASSWORD}, headers=_write(me)
    )
    assert full.status_code == 409


@integration
async def test_sign_in_refuses_tampered_answers(client) -> None:  # noqa: ANN001
    _, device = await _contact_with_passkey(client)
    client.cookies.clear()

    async def attempt(change=None, **attributes) -> int:  # noqa: ANN001, ANN003
        before = {name: getattr(device, name) for name in attributes}
        for name, value in attributes.items():
            setattr(device, name, value)
        options = await client.post("/api/portal/passkey/options", json={}, headers=HEADERS)
        credential = device.answer(options.json())
        for name, value in before.items():
            setattr(device, name, value)
        if change:
            change(credential)
        response = await client.post(
            "/api/portal/passkey/sign-in", json={"credential": credential}, headers=HEADERS
        )
        return response.status_code

    assert await attempt(origin="https://evil.example") == 401
    assert await attempt(flags=0x01) == 401  # no fingerprint, face or PIN
    assert await attempt(key=Device().key) == 401  # someone else's key
    assert await attempt(user_handle=b"portal:999999") == 401
    assert await attempt(lambda c: c["response"].update(userHandle=None)) == 401
    assert await attempt(lambda c: c.pop("response")) == 401
    assert await attempt(lambda c: c.update(id="é!")) == 401
    assert await attempt(lambda c: c.update(id=["x"], response="x")) == 401
    assert await attempt() == 200
    # A counter that goes backwards means the key was copied.
    assert await attempt(sign_count=0) == 401


@integration
async def test_an_answer_works_once_and_only_in_its_browser(client) -> None:  # noqa: ANN001
    _, device = await _contact_with_passkey(client)
    client.cookies.clear()
    options = await client.post("/api/portal/passkey/options", json={}, headers=HEADERS)
    cookie = client.cookies.get("lb_portal_passkey")
    assert "HttpOnly" in options.headers["set-cookie"]
    body = {"credential": device.answer(options.json())}
    client.cookies.clear()
    elsewhere = await client.post("/api/portal/passkey/sign-in", json=body, headers=HEADERS)
    assert elsewhere.status_code == 401
    client.cookies.set("lb_portal_passkey", cookie)
    first = await client.post("/api/portal/passkey/sign-in", json=body, headers=HEADERS)
    assert first.status_code == 200
    client.cookies.clear()
    client.cookies.set("lb_portal_passkey", cookie)
    again = await client.post("/api/portal/passkey/sign-in", json=body, headers=HEADERS)
    assert again.status_code == 401


@integration
async def test_disabled_contacts_cannot_use_a_passkey(client) -> None:  # noqa: ANN001
    _, device = await _contact_with_passkey(client)
    client.cookies.clear()
    await _change(CustomerUser, is_active=False)
    assert (await _use(client, device)).status_code == 401
    assert (await _actions(CustomerAuditLog))[-1] == "login_passkey_refused"
    await _change(CustomerUser, is_active=True, totp_enabled=False)
    assert (await _use(client, device)).status_code == 401


@integration
async def test_reset_sign_in_removes_passkeys(client) -> None:  # noqa: ANN001
    _, device = await _contact_with_passkey(client)
    client.cookies.clear()
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _sign_in(client, secret)
    async with get_sessionmaker()() as session:
        contact = (await session.execute(select(CustomerUser))).scalar_one()
    page = await client.get(f"/admin/departments/{contact.department_id}")
    reset = await client.post(
        f"/admin/customers/{contact.id}/invite",
        data={"csrf_token": _token(page.text, "csrf_token"), "intent": "reset"},
    )
    assert reset.status_code == 200
    assert await _count(CustomerPasskey) == 0
    assert (await _use(client, device)).status_code == 401


@integration
async def test_contacts_only_reach_their_own_passkeys(client) -> None:  # noqa: ANN001
    await _contact_with_passkey(client)
    async with get_sessionmaker()() as session:
        passkey_id = (await session.execute(select(CustomerPasskey.id))).scalar_one()
    client.cookies.clear()
    dept_id = await _make_department("Elm Grove Rescue")
    secret = pyotp.random_base32()
    await _make_customer(dept_id, email="other@example.org", secret=secret)
    me = await _login(client, "other@example.org", secret)
    assert (await client.get("/api/portal/passkeys", headers=HEADERS)).json() == {"passkeys": []}
    response = await client.request(
        "DELETE", f"/api/portal/passkeys/{passkey_id}", json={}, headers=_write(me)
    )
    assert response.status_code == 404
    assert await _count(CustomerPasskey) == 1


# Admin --------------------------------------------------------------------


async def _admin_add(client, device: Device):  # noqa: ANN001, ANN202
    page = await client.get("/admin/passkeys")
    assert page.status_code == 200
    csrf = _token(page.text, "csrf_token")
    options = await client.post(
        "/admin/passkeys/options", json={"csrf_token": csrf, "password": PASSWORD}
    )
    assert options.status_code == 200, options.text
    return await client.post(
        "/admin/passkeys",
        json={
            "csrf_token": csrf,
            "name": "Laptop <1>",
            "credential": device.create(options.json()),
        },
    )


async def _admin_use(client, device: Device, next_path: str = ""):  # noqa: ANN001, ANN202
    page = await client.get("/admin/login")
    match = re.search(r'data-form-token="([^"]+)"', page.text)
    assert match
    token = match.group(1)
    options = await client.post("/admin/passkey/options", json={"form_token": token})
    assert options.status_code == 200, options.text
    return await client.post(
        "/admin/passkey/sign-in",
        json={
            "form_token": token,
            "next": next_path,
            "credential": device.answer(options.json()),
        },
    )


async def _admin_with_passkey(client) -> Device:  # noqa: ANN001
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _sign_in(client, secret)
    device = Device()
    added = await _admin_add(client, device)
    assert added.status_code == 201, added.text
    return device


@integration
async def test_admin_adds_uses_and_removes_a_passkey(client) -> None:  # noqa: ANN001
    device = await _admin_with_passkey(client)
    client.cookies.clear()
    signed_in = await _admin_use(client, device, "/admin/tickets/7")
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json() == {"next": "/admin/tickets/7"}
    page = await client.get("/admin/passkeys")
    assert "Laptop &lt;1&gt;" in page.text
    match = re.search(r'action="(/admin/passkeys/\d+/delete)"', page.text)
    assert match
    assert (await client.post(match.group(1), data={"csrf_token": "x"})).status_code == 403
    gone = await client.post(match.group(1), data={"csrf_token": _token(page.text, "csrf_token")})
    assert gone.status_code == 303
    client.cookies.clear()
    assert (await _admin_use(client, device)).status_code == 401
    actions = await _actions(AdminAuditLog)
    assert {"passkey_added", "login_passkey_ok", "passkey_removed"} <= set(actions)
    assert actions[-1] == "login_passkey_failed"


@integration
async def test_admin_passkey_never_leaves_the_site_after_sign_in(client) -> None:  # noqa: ANN001
    device = await _admin_with_passkey(client)
    client.cookies.clear()
    signed_in = await _admin_use(client, device, "https://evil.example/admin")
    assert signed_in.json() == {"next": "/admin"}


@integration
async def test_admin_calls_need_their_tokens(client) -> None:  # noqa: ANN001
    device = await _admin_with_passkey(client)
    bad = {"csrf_token": "x"}
    no_csrf = await client.post("/admin/passkeys/options", json={**bad, "password": PASSWORD})
    assert no_csrf.status_code == 403
    assert (await client.post("/admin/passkeys", json={**bad, "credential": {}})).status_code == 403
    client.cookies.clear()
    assert (await client.get("/admin/passkeys")).status_code == 303
    assert (await client.post("/admin/passkeys", json={**bad, "credential": {}})).status_code == 303
    no_form = await client.post("/admin/passkey/options", json={"form_token": "x"})
    assert no_form.status_code == 400
    no_form = await client.post(
        "/admin/passkey/sign-in",
        json={
            "form_token": "x",
            "credential": device.answer({"rpId": "testserver", "challenge": "eA"}),
        },
    )
    assert no_form.status_code == 400


@integration
async def test_wrong_password_when_adding_counts_towards_the_lockout(
    client,
) -> None:  # noqa: ANN001
    await _admin_with_passkey(client)
    csrf = _token((await client.get("/admin/passkeys")).text, "csrf_token")
    for _ in range(5):
        wrong = await client.post(
            "/admin/passkeys/options", json={"csrf_token": csrf, "password": "wrong"}
        )
        assert wrong.status_code == 400
    locked = await client.post(
        "/admin/passkeys/options", json={"csrf_token": csrf, "password": PASSWORD}
    )
    assert locked.status_code == 429


@integration
async def test_passkey_works_while_the_password_is_locked(client) -> None:  # noqa: ANN001
    device = await _admin_with_passkey(client)
    client.cookies.clear()
    for _ in range(5):
        await _password_step(client, "wrong password here")
    async with get_sessionmaker()() as session:
        locked_until = (await session.execute(select(AdminUser.locked_until))).scalar_one()
    assert locked_until and locked_until > utcnow()
    assert (await _admin_use(client, device)).status_code == 200


@integration
async def test_disabled_admin_cannot_use_a_passkey(client) -> None:  # noqa: ANN001
    device = await _admin_with_passkey(client)
    client.cookies.clear()
    await _change(AdminUser, is_active=False)
    assert (await _admin_use(client, device)).status_code == 401


@integration
async def test_create_admin_again_removes_passkeys(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:  # noqa: ANN001
    device = await _admin_with_passkey(client)
    client.cookies.clear()
    monkeypatch.setattr(cli, "_ask_password", lambda: "another long password")
    monkeypatch.setattr(cli, "_enrol_totp", lambda _: pyotp.random_base32())
    await cli.create_admin(EMAIL)
    assert await _count(AdminPasskey) == 0
    assert (await _admin_use(client, device)).status_code == 401


@integration
async def test_a_passkey_only_works_where_it_was_added(client) -> None:  # noqa: ANN001
    device = await _admin_with_passkey(client)
    client.cookies.clear()
    assert (await _use(client, device)).status_code == 401
    await get_redis().flushdb()
    _, contact_device = await _contact_with_passkey(client)
    client.cookies.clear()
    assert (await _admin_use(client, contact_device)).status_code == 401


@integration
async def test_passkey_attempts_are_limited(client) -> None:  # noqa: ANN001
    limit = get_settings().login_rate_limit_per_15min
    for _ in range(limit):
        ok = await client.post("/api/portal/passkey/options", json={}, headers=HEADERS)
        assert ok.status_code == 200
    over = await client.post("/api/portal/passkey/options", json={}, headers=HEADERS)
    assert over.status_code == 429
