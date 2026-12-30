from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

import pyotp
import pytest
from sqlalchemy import select

from app.admin_auth import utcnow
from app.db import get_sessionmaker
from app.models import HourBlock, Quote, QuoteItem
from app.quotes import hours_minutes, line_total, money, parse_items
from tests.test_admin import _make_admin, _sign_in, _token
from tests.test_portal import PORTAL, _make_department, _signed_in_customer, _write

integration = pytest.mark.integration


def test_money_and_line_totals() -> None:
    assert money(0) == "$0.00"
    assert money(123450) == "$1,234.50"
    assert line_total(Decimal("2.5"), 9500) == 23750
    assert line_total(Decimal("0.33"), 101) == 33  # 33.33 cents rounds to 33


def test_item_rows_are_validated() -> None:
    items, errors = parse_items(
        {
            "item-0-description": "Remote install",
            "item-0-quantity": "1",
            "item-0-price": "$1,250.00",
            "item-1-description": "Support hours",
            "item-1-kind": "hours",
            "item-1-quantity": "10",
            "item-1-price": "95",
        }
    )
    assert errors == {}
    assert [(i.kind, i.quantity, i.unit_cents, i.line_cents) for i in items] == [
        ("service", Decimal("1"), 125000, 125000),
        ("hours", Decimal("10"), 9500, 95000),
    ]
    _, errors = parse_items({})
    assert errors == {"items": "Add at least one item"}
    _, errors = parse_items(
        {
            "item-0-description": "",
            "item-0-price": "10",
            "item-1-description": "x",
            "item-1-quantity": "0",
            "item-1-price": "NaN",
            "item-2-description": "y",
            "item-2-quantity": "1.005",
            "item-2-price": "9.999",
            "item-3-description": "z",
            "item-3-kind": "free",
            "item-3-price": "1",
        }
    )
    assert set(errors) == {
        "item-0-description",
        "item-1-quantity",
        "item-1-price",
        "item-2-quantity",
        "item-2-price",
        "item-3-kind",
    }


def test_only_us_number_formats_are_read() -> None:
    items, errors = parse_items(
        {
            "item-0-description": "A",
            "item-0-quantity": "1,000.5",
            "item-0-price": "$12,345.60",
        }
    )
    assert errors == {}
    assert (items[0].quantity, items[0].unit_cents) == (Decimal("1000.5"), 1234560)
    items, errors = parse_items(
        {"item-0-description": "A", "item-0-quantity": ".5", "item-0-price": "$.50"}
    )
    assert errors == {}
    assert (items[0].quantity, items[0].unit_cents) == (Decimal("0.5"), 50)
    for quantity, price in (
        ("1,5", "95"),
        ("1", "95,50"),
        ("1", "1,25,0"),
        ("$1", "1"),
        ("1", "$$1"),
        (".", "1"),
        ("1.", "1"),
    ):
        _, errors = parse_items(
            {"item-0-description": "A", "item-0-quantity": quantity, "item-0-price": price}
        )
        assert errors, (quantity, price)


def test_hours_lines_become_minutes() -> None:
    items = [
        QuoteItem(kind="hours", quantity=Decimal("2.5")),
        QuoteItem(kind="service", quantity=Decimal("3")),
        QuoteItem(kind="hours", quantity=Decimal("0.33")),
    ]
    assert hours_minutes(items) == 170  # 2.83 h is 169.8 minutes


def _version(html: str, action: str) -> str:
    match = re.search(
        rf'action="{re.escape(action)}"[^>]*>.*?name="version" value="([^"]*)"', html, re.S
    )
    assert match, action
    return match.group(1)


QUOTE_FORM = {
    "title": "Install and first year",
    "valid_until": "",
    "note": "Thanks for asking.",
    "item-0-description": "Remote install",
    "item-0-kind": "service",
    "item-0-quantity": "1",
    "item-0-price": "600",
    "item-1-description": "Prepaid support",
    "item-1-kind": "hours",
    "item-1-quantity": "10",
    "item-1-price": "95",
}


async def _admin(client) -> None:  # noqa: ANN001
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _sign_in(client, secret)


async def _draft(client, dept_id: int, **changes: str) -> int:  # noqa: ANN001
    page = await client.get(f"/admin/departments/{dept_id}/quotes/new")
    csrf = _token(page.text, "csrf_token")
    created = await client.post(
        f"/admin/departments/{dept_id}/quotes", data={"csrf_token": csrf, **QUOTE_FORM, **changes}
    )
    assert created.status_code == 303, created.text
    return int(created.headers["location"].rsplit("/", 1)[1])


async def _send(client, quote_id: int, **changes: str) -> None:  # noqa: ANN001
    """Press Send in the editor; the boxes hold the saved draft (QUOTE_FORM
    plus the same changes it was created with)."""
    page = await client.get(f"/admin/quotations/{quote_id}")
    sent = await client.post(
        f"/admin/quotations/{quote_id}/send",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            "version": _version(page.text, f"/admin/quotations/{quote_id}"),
            **QUOTE_FORM,
            **changes,
        },
    )
    assert sent.status_code == 303, sent.text


@integration
async def test_admin_writes_edits_and_sends_a_quote(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    await _admin(client)
    page = await client.get(f"/admin/departments/{dept_id}/quotes/new")
    csrf = _token(page.text, "csrf_token")
    bad = await client.post(
        f"/admin/departments/{dept_id}/quotes",
        data={"csrf_token": csrf, "title": "x", "item-0-description": "A", "item-0-price": "-1"},
    )
    assert bad.status_code == 422
    assert "Give the quote a title" in bad.text and "Enter a price in dollars" in bad.text

    quote_id = await _draft(client, dept_id)
    page = await client.get(f"/admin/quotations/{quote_id}")
    assert "$1,550.00" in page.text and "Accepting adds 10 h" in page.text
    version = _version(page.text, f"/admin/quotations/{quote_id}")
    edited = await client.post(
        f"/admin/quotations/{quote_id}",
        data={"csrf_token": csrf, "version": version, **QUOTE_FORM, "item-1-quantity": "20"},
    )
    assert edited.status_code == 303
    stale = await client.post(
        f"/admin/quotations/{quote_id}",
        data={"csrf_token": csrf, "version": version, **QUOTE_FORM},
    )
    assert stale.status_code == 409
    async with get_sessionmaker()() as session:
        quote = await session.get(Quote, quote_id)
        assert quote.total_cents == 60000 + 190000

    dept_page = await client.get(f"/admin/departments/{dept_id}")
    assert f"/admin/quotations/{quote_id}" in dept_page.text and "Draft" in dept_page.text

    # Send with an edited, unsaved price: refused, nothing sent.
    page = await client.get(f"/admin/quotations/{quote_id}")
    unsaved = await client.post(
        f"/admin/quotations/{quote_id}/send",
        data={
            "csrf_token": csrf,
            "version": _version(page.text, f"/admin/quotations/{quote_id}"),
            **QUOTE_FORM,
            "item-1-quantity": "20",
            "item-0-price": "650",
        },
    )
    assert unsaved.status_code == 409 and "Save it, check the summary" in unsaved.text
    assert 'value="650"' in unsaved.text  # the edit is still in the box
    async with get_sessionmaker()() as session:
        assert (await session.get(Quote, quote_id)).status == "draft"

    await _send(client, quote_id, **{"item-1-quantity": "20"})
    page = await client.get(f"/admin/quotations/{quote_id}")
    assert "Waiting for the department" in page.text
    assert 'name="item-0-description"' not in page.text  # sent quotes are fixed
    changed = await client.post(
        f"/admin/quotations/{quote_id}",
        data={
            "csrf_token": csrf,
            "version": _version(page.text, f"/admin/quotations/{quote_id}/withdraw"),
            **QUOTE_FORM,
        },
    )
    assert changed.status_code == 409
    refused_delete = await client.post(
        f"/admin/quotations/{quote_id}/delete", data={"csrf_token": csrf}
    )
    assert refused_delete.status_code == 409

    copied = await client.post(f"/admin/quotations/{quote_id}/copy", data={"csrf_token": csrf})
    copy_id = int(copied.headers["location"].rsplit("/", 1)[1])
    async with get_sessionmaker()() as session:
        copy = await session.get(Quote, copy_id)
        assert (copy.status, copy.total_cents) == ("draft", 250000)
    copy_page = await client.get(f"/admin/quotations/{copy_id}")
    old_version = _version(copy_page.text, f"/admin/quotations/{copy_id}/delete")
    # Revise the copy (items only), then try Delete from the page opened before.
    revised = await client.post(
        f"/admin/quotations/{copy_id}",
        data={
            "csrf_token": csrf,
            "version": _version(copy_page.text, f"/admin/quotations/{copy_id}"),
            **QUOTE_FORM,
            "item-1-quantity": "20",
            "item-0-price": "650",
        },
    )
    assert revised.status_code == 303
    stale_delete = await client.post(
        f"/admin/quotations/{copy_id}/delete", data={"csrf_token": csrf, "version": old_version}
    )
    assert stale_delete.status_code == 409
    copy_page = await client.get(f"/admin/quotations/{copy_id}")
    deleted = await client.post(
        f"/admin/quotations/{copy_id}/delete",
        data={
            "csrf_token": csrf,
            "version": _version(copy_page.text, f"/admin/quotations/{copy_id}/delete"),
        },
    )
    assert deleted.status_code == 303
    async with get_sessionmaker()() as session:
        assert await session.get(Quote, copy_id) is None

    withdrawn = await client.post(
        f"/admin/quotations/{quote_id}/withdraw",
        data={
            "csrf_token": csrf,
            "version": _version(page.text, f"/admin/quotations/{quote_id}/withdraw"),
        },
    )
    assert withdrawn.status_code == 303


@integration
async def test_expired_drafts_cannot_be_sent(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    await _admin(client)
    yesterday = (utcnow().date() - timedelta(days=1)).isoformat()
    quote_id = await _draft(client, dept_id, valid_until=yesterday)
    page = await client.get(f"/admin/quotations/{quote_id}")
    refused = await client.post(
        f"/admin/quotations/{quote_id}/send",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            "version": _version(page.text, f"/admin/quotations/{quote_id}"),
            **QUOTE_FORM,
            "valid_until": yesterday,
        },
    )
    assert refused.status_code == 422 and "valid-until date has passed" in refused.text


@integration
async def test_department_accepts_a_quote_and_gets_the_hours(client) -> None:  # noqa: ANN001
    me, dept_id = await _signed_in_customer(client)
    customer_cookies = dict(client.cookies)
    other_dept = await _make_department("Elm Grove EMS")

    client.cookies.clear()
    await _admin(client)
    draft_id = await _draft(client, dept_id, title="Still a draft")
    quote_id = await _draft(client, dept_id)
    await _send(client, quote_id)
    declined_id = await _draft(client, dept_id, title="Training day")
    await _send(client, declined_id, title="Training day")
    theirs = await _draft(client, other_dept, title="Not yours")
    await _send(client, theirs, title="Not yours")

    client.cookies.clear()
    for name, value in customer_cookies.items():
        client.cookies.set(name, value)
    listed = (await client.get("/api/portal/quotes", headers=PORTAL)).json()["quotes"]
    assert [q["id"] for q in listed] == [declined_id, quote_id]
    for hidden in (draft_id, theirs):
        response = await client.get(f"/api/portal/quotes/{hidden}", headers=PORTAL)
        assert response.status_code == 404

    detail = (await client.get(f"/api/portal/quotes/{quote_id}", headers=PORTAL)).json()
    assert detail["quote"]["total_cents"] == 155000 and detail["quote"]["note"]
    assert [i["quantity"] for i in detail["items"]] == ["1", "10"]
    version = detail["quote"]["version"]

    no_csrf = await client.post(
        f"/api/portal/quotes/{quote_id}/decision",
        json={"decision": "accept", "version": version},
        headers=PORTAL,
    )
    assert no_csrf.status_code == 403
    stale = await client.post(
        f"/api/portal/quotes/{quote_id}/decision",
        json={"decision": "accept", "version": "old"},
        headers=_write(me),
    )
    assert stale.status_code == 409
    accepted = await client.post(
        f"/api/portal/quotes/{quote_id}/decision",
        json={"decision": "accept", "version": version},
        headers=_write(me),
    )
    assert accepted.status_code == 200
    assert accepted.json() == {"status": "accepted", "minutes_added": 600}
    again = await client.post(
        f"/api/portal/quotes/{quote_id}/decision",
        json={"decision": "decline", "version": version},
        headers=_write(me),
    )
    assert again.status_code == 409

    second = (await client.get(f"/api/portal/quotes/{declined_id}", headers=PORTAL)).json()
    declined = await client.post(
        f"/api/portal/quotes/{declined_id}/decision",
        json={"decision": "decline", "version": second["quote"]["version"]},
        headers=_write(me),
    )
    assert declined.json() == {"status": "declined", "minutes_added": 0}

    async with get_sessionmaker()() as session:
        blocks = list((await session.execute(select(HourBlock))).scalars())
    assert [(b.department_id, b.minutes, b.note) for b in blocks] == [
        (dept_id, 600, f"Quote #{quote_id}")
    ]
    plan = (await client.get("/api/portal/department", headers=PORTAL)).json()["plan"]
    assert plan["minutes_bought"] == 600


@integration
async def test_expired_quotes_cannot_be_accepted(client) -> None:  # noqa: ANN001
    me, dept_id = await _signed_in_customer(client)
    async with get_sessionmaker()() as session:
        quote = Quote(
            department_id=dept_id,
            title="Old offer",
            status="sent",
            valid_until=date(2020, 1, 1),
            note="",
            total_cents=100,
        )
        session.add(quote)
        await session.flush()
        session.add(
            QuoteItem(
                quote_id=quote.id,
                position=0,
                kind="service",
                description="Thing",
                quantity=Decimal(1),
                unit_cents=100,
                line_cents=100,
            )
        )
        await session.commit()
        quote_id = quote.id
    detail = (await client.get(f"/api/portal/quotes/{quote_id}", headers=PORTAL)).json()
    assert detail["quote"]["expired"] is True
    refused = await client.post(
        f"/api/portal/quotes/{quote_id}/decision",
        json={"decision": "accept", "version": detail["quote"]["version"]},
        headers=_write(me),
    )
    assert refused.status_code == 409 and "expired" in refused.json()["detail"]


@integration
async def test_locking_item_read_sees_edits_made_while_waiting(client) -> None:  # noqa: ANN001
    from sqlalchemy import update

    from app.quotes import quote_items

    dept_id = await _make_department()
    await _admin(client)
    quote_id = await _draft(client, dept_id)
    maker = get_sessionmaker()
    async with maker() as waiting, maker() as editor:
        # The waiting request's snapshot starts before the other edit commits.
        before = await quote_items(waiting, quote_id)
        assert before[0].description == "Remote install"
        await editor.execute(
            update(QuoteItem)
            .where(QuoteItem.quote_id == quote_id, QuoteItem.position == 0)
            .values(description="On-site install")
        )
        await editor.commit()
        assert (await quote_items(waiting, quote_id))[0].description == "Remote install"
        locked = await quote_items(waiting, quote_id, locking=True)
        assert locked[0].description == "On-site install"
        await waiting.rollback()


def test_a_total_the_database_cannot_hold_is_refused() -> None:
    row = {"item-0-description": "Setup", "item-0-quantity": "21", "item-0-price": "1000000"}
    items, errors = parse_items(row)
    assert not errors and items[0].line_cents == 2_100_000_000
    _, errors = parse_items({**row, "item-0-quantity": "22"})
    assert errors == {"items": "A quote can add up to $21,474,836.47 at most"}


@integration
async def test_a_quote_that_is_too_large_is_sent_back(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    await _admin(client)
    page = await client.get(f"/admin/departments/{dept_id}/quotes/new")
    refused = await client.post(
        f"/admin/departments/{dept_id}/quotes",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            **QUOTE_FORM,
            "item-0-quantity": "10000",
            "item-0-price": "1000000",
        },
    )
    assert refused.status_code == 422
    assert "A quote can add up to $21,474,836.47 at most" in refused.text


@integration
async def test_a_sent_quote_shows_whole_quantities(client) -> None:  # noqa: ANN001
    _, dept_id = await _signed_in_customer(client)
    client.cookies.clear()
    await _admin(client)
    quote_id = await _draft(client, dept_id)
    await _send(client, quote_id)
    page = await client.get(f"/admin/quotations/{quote_id}")
    assert '<td data-label="Quantity">10</td>' in page.text


@integration
async def test_a_mangled_version_counts_as_changed(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    await _admin(client)
    quote_id = await _draft(client, dept_id)
    csrf = _token((await client.get(f"/admin/quotations/{quote_id}")).text, "csrf_token")
    refused = await client.post(
        f"/admin/quotations/{quote_id}", data={"csrf_token": csrf, "version": "é", **QUOTE_FORM}
    )
    assert refused.status_code == 409
