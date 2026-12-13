from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import (
    CustomerAuditLog,
    CustomerUser,
    Department,
    HourBlock,
    Quote,
    QuoteItem,
    Ticket,
    TicketAttachment,
    TicketMessage,
    TicketNote,
    TicketRating,
)
from app.routes.portal_export import EXPORTS_PER_HOUR
from tests.test_portal import PORTAL, _make_department, _signed_in_customer, _write

pytestmark = pytest.mark.integration

URL = "/api/portal/department/export"


async def _fill(dept_id: int, contact_id: int) -> None:
    """A ticket with a customer message, a support reply with a file, an
    internal note and a rating; a sent and a draft quote; bought hours."""
    async with get_sessionmaker()() as session:
        ticket = Ticket(department_id=dept_id, opened_by=contact_id, subject="Backups fail")
        ticket.status = "resolved"
        session.add(ticket)
        await session.flush()
        session.add(
            TicketMessage(
                ticket_id=ticket.id,
                author_type="customer",
                customer_user_id=contact_id,
                body="The nightly backup stops.",
            )
        )
        reply = TicketMessage(ticket_id=ticket.id, author_type="admin", body="Try this fix.")
        session.add(reply)
        await session.flush()
        session.add(
            TicketAttachment(
                ticket_id=ticket.id,
                message_id=reply.id,
                storage_key="k" * 32,
                filename="fix.txt",
                content_type="text/plain",
                size_bytes=12,
                sha256="0" * 64,
            )
        )
        session.add(TicketNote(ticket_id=ticket.id, body="internal: they skipped upgrades"))
        session.add(
            TicketRating(ticket_id=ticket.id, customer_user_id=contact_id, score=5, comment="Great")
        )
        sent = Quote(
            department_id=dept_id, title="Setup", status="sent", note="Thanks", total_cents=50000
        )
        draft = Quote(department_id=dept_id, title="Secret draft", status="draft")
        session.add_all([sent, draft])
        await session.flush()
        session.add(
            QuoteItem(
                quote_id=sent.id,
                position=1,
                kind="service",
                description="Install",
                quantity=Decimal("1.00"),
                unit_cents=50000,
                line_cents=50000,
            )
        )
        session.add(HourBlock(department_id=dept_id, minutes=600, purchased_on=date(2026, 12, 1)))
        await session.commit()


async def test_primary_contact_downloads_the_department(client) -> None:  # noqa: ANN001
    me, dept_id = await _signed_in_customer(client)
    async with get_sessionmaker()() as session:
        contact_id = (await session.execute(select(CustomerUser.id))).scalar_one()
    await _fill(dept_id, contact_id)
    other_dept = await _make_department("Elsewhere Rescue")
    async with get_sessionmaker()() as session:
        session.add(Ticket(department_id=other_dept, subject="Not yours"))
        await session.commit()

    response = await client.post(URL, json={}, headers=_write(me))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="department-export-'
    )
    data = response.json()
    assert data["format"] == 1
    assert data["department"]["name"] == "Oakville Fire Department"
    assert data["department"]["plan"]["minutes_bought"] == 600
    assert [c["email"] for c in data["contacts"]] == ["chief@example.org"]
    assert "password_hash" not in data["contacts"][0]

    [ticket] = data["tickets"]
    assert ticket["subject"] == "Backups fail"
    assert ticket["rating"] == {"score": 5, "comment": "Great"}
    assert [(m["author_type"], m["author_name"]) for m in ticket["messages"]] == [
        ("customer", "Dana Ruiz"),
        ("admin", "The Logbook support"),
    ]
    assert ticket["messages"][1]["attachments"] == [
        {"filename": "fix.txt", "content_type": "text/plain", "size_bytes": 12, "sha256": "0" * 64}
    ]
    [quote] = data["quotes"]
    assert quote["title"] == "Setup"
    assert quote["items"][0]["quantity"] == "1"

    text = response.text
    for secret in ("private note about budget", "internal:", "Secret draft", "Not yours", "k" * 32):
        assert secret not in text

    async with get_sessionmaker()() as session:
        actions = (
            await session.execute(
                select(CustomerAuditLog.action).where(
                    CustomerAuditLog.action == "department_exported"
                )
            )
        ).all()
        assert len(actions) == 1


async def test_an_empty_department_exports(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    data = (await client.post(URL, json={}, headers=_write(me))).json()
    assert data["tickets"] == [] and data["quotes"] == []
    assert data["department"]["plan"]["minutes_bought"] == 0


async def test_only_the_primary_contact_may_export(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    async with get_sessionmaker()() as session:
        await session.execute(update(CustomerUser).values(is_primary=False))
        await session.commit()
    response = await client.post(URL, json={}, headers=_write(me))
    assert response.status_code == 403
    assert "primary contact" in response.json()["detail"]


async def test_export_needs_sign_in_and_csrf(client) -> None:  # noqa: ANN001
    assert (await client.post(URL, json={}, headers=PORTAL)).status_code == 401
    me, _ = await _signed_in_customer(client)
    assert (await client.post(URL, json={}, headers=PORTAL)).status_code == 403
    assert (await client.get(URL, headers=_write(me))).status_code == 405


async def test_exports_are_rate_limited(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    for _ in range(EXPORTS_PER_HOUR):
        assert (await client.post(URL, json={}, headers=_write(me))).status_code == 200
    assert (await client.post(URL, json={}, headers=_write(me))).status_code == 429


async def test_department_admin_notes_stay_out(client) -> None:  # noqa: ANN001
    me, dept_id = await _signed_in_customer(client)
    async with get_sessionmaker()() as session:
        dept = await session.get(Department, dept_id)
        assert dept is not None and dept.admin_notes
    assert (
        "admin_notes"
        not in (await client.post(URL, json={}, headers=_write(me))).json()["department"]
    )
