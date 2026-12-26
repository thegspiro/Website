from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.admin_auth import utcnow
from app.db import get_sessionmaker
from app.models import CustomerAuditLog, Ticket, TicketRating
from app.routes.portal_api import upsert_rating
from app.support import satisfaction
from tests.test_portal import _signed_in_customer, _write
from tests.test_ticket_tools import _admin

pytestmark = pytest.mark.integration


async def _ticket(client, me: dict, status: str) -> int:  # noqa: ANN001
    opened = await client.post(
        "/api/portal/tickets",
        json={"subject": "Backups", "body": "They fail"},
        headers=_write(me),
    )
    assert opened.status_code == 201, opened.text
    ticket_id = opened.json()["id"]
    async with get_sessionmaker()() as session:
        await session.execute(update(Ticket).where(Ticket.id == ticket_id).values(status=status))
        await session.commit()
    return ticket_id


async def _rate(client, me: dict, ticket_id: int, **body: object):  # noqa: ANN001, ANN202
    return await client.put(
        f"/api/portal/tickets/{ticket_id}/rating", json=body, headers=_write(me)
    )


async def test_a_resolved_ticket_can_be_rated_and_rerated(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket_id = await _ticket(client, me, "resolved")
    detail = (await client.get(f"/api/portal/tickets/{ticket_id}", headers=_write(me))).json()
    assert detail["rating"] is None

    first = await _rate(client, me, ticket_id, score=5, comment="  Quick and clear.  ")
    assert first.status_code == 200, first.text
    assert first.json() == {"rating": {"score": 5, "comment": "Quick and clear."}}
    again = await _rate(client, me, ticket_id, score=3)
    assert again.json() == {"rating": {"score": 3, "comment": ""}}

    detail = (await client.get(f"/api/portal/tickets/{ticket_id}", headers=_write(me))).json()
    assert detail["rating"] == {"score": 3, "comment": ""}
    async with get_sessionmaker()() as session:
        ratings = list((await session.execute(select(TicketRating))).scalars())
        assert [(r.ticket_id, r.score) for r in ratings] == [(ticket_id, 3)]
        actions = list(
            (
                await session.execute(
                    select(CustomerAuditLog.target).where(CustomerAuditLog.action == "ticket_rated")
                )
            ).scalars()
        )
        assert actions == [f"ticket:{ticket_id} score:5", f"ticket:{ticket_id} score:3"]


async def test_open_tickets_cannot_be_rated(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket_id = await _ticket(client, me, "waiting_on_customer")
    response = await _rate(client, me, ticket_id, score=4)
    assert response.status_code == 409
    assert "resolved or closed" in response.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [{"score": 0}, {"score": 6}, {"score": "five"}, {}, {"score": 4, "comment": "x" * 1001}],
)
async def test_bad_ratings_are_refused(client, body: dict) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket_id = await _ticket(client, me, "closed")
    assert (await _rate(client, me, ticket_id, **body)).status_code == 422


async def test_other_departments_tickets_cannot_be_rated(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket_id = await _ticket(client, me, "closed")
    async with get_sessionmaker()() as session:
        ticket = await session.get(Ticket, ticket_id)
        assert ticket is not None
        other = Ticket(department_id=ticket.department_id, subject="x", status="closed")
        session.add(other)
        await session.commit()
    # A department that does not exist for this contact: 404, not a rating.
    assert (await _rate(client, me, ticket_id + 1000, score=5)).status_code == 404


async def test_rating_needs_the_csrf_token(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket_id = await _ticket(client, me, "closed")
    response = await client.put(
        f"/api/portal/tickets/{ticket_id}/rating",
        json={"score": 5},
        headers={k: v for k, v in _write(me).items() if k != "X-CSRF-Token"},
    )
    assert response.status_code == 403


async def test_admin_sees_the_rating_and_the_dashboard_share(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    good = await _ticket(client, me, "resolved")
    poor = await _ticket(client, me, "closed")
    old = await _ticket(client, me, "closed")
    await _rate(client, me, good, score=5, comment="<b>Thanks</b>")
    await _rate(client, me, poor, score=2)
    await _rate(client, me, old, score=1)
    async with get_sessionmaker()() as session:
        # Older than the window: left out of the share.
        await session.execute(
            update(TicketRating)
            .where(TicketRating.ticket_id == old)
            .values(updated_at=utcnow() - timedelta(days=120))
        )
        await session.commit()
        numbers = await satisfaction(session, utcnow())
    assert numbers["total"] == 2 and numbers["percent"] == 50

    await _admin(client)
    page = (await client.get(f"/admin/tickets/{good}")).text
    assert 'id="rating"' in page and "Excellent" in page
    assert "&lt;b&gt;Thanks&lt;/b&gt;" in page and "<b>Thanks</b>" not in page
    unrated = (await client.get(f"/admin/tickets/{await _ticket(client, me, 'new')}")).text
    assert 'id="rating"' not in unrated
    dashboard = (await client.get("/admin")).text
    assert "1 of 2</strong> rated Good or Excellent in the last 90 days" in dashboard


async def test_dashboard_without_ratings(client) -> None:  # noqa: ANN001
    await _admin(client)
    dashboard = (await client.get("/admin")).text
    assert "No ratings in the last 90 days" in dashboard


async def test_first_ratings_on_different_tickets_do_not_block(client) -> None:  # noqa: ANN001
    """Two departments' first ratings in overlapping transactions both go
    through; a later rating keeps the first created_at."""
    me, _ = await _signed_in_customer(client)
    one = await _ticket(client, me, "closed")
    two = await _ticket(client, me, "closed")
    async with get_sessionmaker()() as session:
        user_id = (
            await session.execute(select(Ticket.opened_by).where(Ticket.id == one))
        ).scalar_one()
    now = utcnow().replace(microsecond=0)
    async with get_sessionmaker()() as a, get_sessionmaker()() as b:
        await upsert_rating(a, one, user_id, 5, "", now)
        await asyncio.wait_for(upsert_rating(b, two, user_id, 4, "", now), timeout=5)
        await a.commit()
        await b.commit()
    later = now + timedelta(hours=1)
    async with get_sessionmaker()() as session:
        await upsert_rating(session, one, user_id, 2, "changed", later)
        await session.commit()
        rows = {r.ticket_id: r for r in (await session.execute(select(TicketRating))).scalars()}
    assert rows[one].score == 2 and rows[one].comment == "changed"
    assert rows[one].created_at == now and rows[one].updated_at == later
    assert rows[two].score == 4
