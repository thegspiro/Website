"""The price list, and quotes with lines paid every month or year."""

from __future__ import annotations

import pytest

from app.config import Settings
from app.models import EmailOutbox, PriceItem, Quote, QuoteItem
from app.quotes import parse_items, recurring_text
from tests.test_admin import _token
from tests.test_inquiries import _admin, _all, _send, mail_on  # noqa: F401
from tests.test_portal import PORTAL, _make_department, _signed_in_customer

integration = pytest.mark.integration


def test_hours_cannot_repeat() -> None:
    row = {"item-0-description": "Hours", "item-0-price": "95", "item-0-billing": "monthly"}
    items, errors = parse_items(row)
    assert errors == {} and items[0].billing == "monthly"
    _, errors = parse_items({**row, "item-0-kind": "hours"})
    assert errors == {"item-0-billing": "Support hours are paid once"}
    _, errors = parse_items({**row, "item-0-billing": "weekly"})
    assert errors == {"item-0-billing": "Choose how often it is paid"}


def test_recurring_text() -> None:
    def line(billing: str, cents: int) -> QuoteItem:
        return QuoteItem(billing=billing, line_cents=cents)

    assert recurring_text([line("once", 500)]) == ""
    lines = [line("yearly", 90000), line("monthly", 2000), line("monthly", 3000), line("once", 1)]
    assert recurring_text(lines) == "$50.00 a month and $900.00 a year"


ITEM = {"description": "Annual <b>support</b>", "price": "1,200", "billing": "yearly"}


async def _add(client, **values: str):  # noqa: ANN001, ANN202
    page = (await client.get("/admin/prices")).text
    data = {"csrf_token": _token(page, "csrf_token"), "kind": "service", **ITEM, **values}
    return await client.post("/admin/prices", data=data)


@integration
async def test_the_list_is_kept_by_admins(client) -> None:  # noqa: ANN001
    assert (await client.get("/admin/prices")).status_code in (303, 401)
    await _admin(client)
    assert (await _add(client)).status_code == 303
    html = (await client.get("/admin/prices")).text
    assert "Annual &lt;b&gt;support&lt;/b&gt;</strong> · $1,200.00 a year" in html
    for bad in ({"price": "lots"}, {"description": ""}, {"kind": "hours"}, {"billing": "x"}):
        assert (await _add(client, **bad)).status_code == 422, bad
    assert (await _add(client, csrf_token="no")).status_code == 403

    [item] = await _all(PriceItem)
    page = f"/admin/prices/{item.id}"
    token = _token(html, "csrf_token")
    old = {"csrf_token": token, "version": _token(html, "version"), "kind": "service"}
    changed = {**old, "description": "Yearly support", "price": "1300", "billing": "yearly"}
    assert (await client.post(page, data={**changed, "price": ""})).status_code == 422
    assert (await client.post(page, data=changed)).status_code == 303
    assert (await client.post(page, data=changed)).status_code == 409
    assert (await client.post(f"{page}/delete", data=old)).status_code == 409
    [item] = await _all(PriceItem)
    assert (item.description, item.unit_cents) == ("Yearly support", 130000)
    fresh = _token((await client.get("/admin/prices")).text, "version")
    gone = await client.post(f"{page}/delete", data={"csrf_token": token, "version": fresh})
    assert gone.status_code == 303 and await _all(PriceItem) == []


@integration
async def test_items_are_added_to_a_quote_from_the_list(client) -> None:  # noqa: ANN001
    dept = await _make_department()
    await _admin(client)
    await _add(client)
    [price] = await _all(PriceItem)
    new = f"/admin/departments/{dept}/quotes"
    html = (await client.get(f"{new}/new")).text
    typed = {
        "csrf_token": _token(html, "csrf_token"),
        "title": "First year",
        "item-0-description": "Install",
        "item-0-price": "500",
        "price_item": str(price.id),
    }
    shown = await client.post(f"{new}/add-item", data=typed)
    assert shown.status_code == 200 and await _all(Quote) == []
    # What was typed is still there, and the item is in the next empty row.
    assert 'value="First year"' in shown.text and "It is not saved yet" in shown.text
    assert 'name="item-1-description" type="text" maxlength="255" value="Annual &lt;b&gt;' in (
        shown.text
    )
    assert 'name="item-1-price" type="text" inputmode="decimal" maxlength="14" value="1200.00"' in (
        shown.text
    )
    assert (
        await client.post(f"{new}/add-item", data={**typed, "price_item": "9"})
    ).status_code == (422)
    full = {f"item-{n}-description": "x" for n in range(8)}
    refused = await client.post(f"{new}/add-item", data={**typed, **full})
    assert refused.status_code == 422 and "A quote holds 8 items" in refused.text

    row = {"item-1-description": "Support", "item-1-price": "1200", "item-1-billing": "yearly"}
    made = await client.post(new, data={**typed, **row})
    draft = made.headers["location"]
    html = (await client.get(draft)).text
    assert "$1,700.00" in html and "Then $1,200.00 a year." in html
    assert "Total to start" in html
    again = {"csrf_token": typed["csrf_token"], "price_item": str(price.id)}
    stale = await client.post(f"{draft}/add-item", data={**again, "version": "old"})
    assert stale.status_code == 409
    version = _token(html, "version")
    assert (await client.post(f"{draft}/add-item", data={**again, "version": version})).is_success
    assert len(await _all(QuoteItem)) == 2


@integration
async def test_the_department_sees_what_repeats(client, mail_on: Settings) -> None:  # noqa
    _, dept = await _signed_in_customer(client)
    cookies = dict(client.cookies)
    client.cookies.clear()
    await _admin(client)
    form = {
        "title": "Monthly support",
        "item-0-kind": "service",
        "item-0-description": "Support",
        "item-0-quantity": "2",
        "item-0-price": "50.00",
        "item-0-billing": "monthly",
    }
    new = f"/admin/departments/{dept}/quotes"
    token = _token((await client.get(f"{new}/new")).text, "csrf_token")
    draft = (await client.post(new, data={"csrf_token": token, **form})).headers["location"]
    # Changing only how often it is paid counts as an unsaved change.
    version = _token((await client.get(draft)).text, "version")
    data = {"csrf_token": token, "version": version, **form}
    unsaved = await client.post(f"{draft}/send", data={**data, "item-0-billing": "yearly"})
    assert unsaved.status_code == 409
    assert (await client.post(f"{draft}/send", data=data)).status_code == 303
    assert any(
        "for $100.00 to start, then $100.00 a month." in " ".join(e.body_text.split())
        for e in await _all(EmailOutbox)
    )
    # A copy keeps it.
    assert (await _send(client, draft, "copy")).status_code == 303
    assert [i.billing for i in await _all(QuoteItem)] == ["monthly", "monthly"]

    client.cookies.clear()
    client.cookies.update(cookies)
    quote_id = draft.rsplit("/", 1)[1]
    seen = (await client.get(f"/api/portal/quotes/{quote_id}", headers=PORTAL)).json()
    assert seen["items"][0]["billing"] == "monthly"
