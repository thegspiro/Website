"""Follow-up dates, sales gone quiet and plan renewals."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.admin_auth import utcnow
from app.db import get_sessionmaker
from app.follow_ups import is_late, parse_due
from app.models import AdminAuditLog, Department, FollowUp, InquiryReply, Quote
from tests.test_admin import _token
from tests.test_inquiries import _admin, _all, _contact, _convert, _quote
from tests.test_next_up import _groups
from tests.test_portal import _make_department

integration = pytest.mark.integration
NOW = datetime(2026, 12, 30, 2, 0)


def test_dates_are_checked() -> None:
    assert parse_due("2026-12-30", NOW) == date(2026, 12, 30)
    # Still the 29th in the Americas.
    assert parse_due("2026-12-29", NOW) == date(2026, 12, 29)
    for bad in ("", "tomorrow", "2026-02-30", "2026-12-28", "2032-06-01", "9999-12-31"):
        with pytest.raises(ValueError):
            parse_due(bad, NOW)


def test_late_only_once_the_day_is_over_everywhere() -> None:
    assert not is_late(date(2026, 12, 29), NOW)
    assert is_late(date(2026, 12, 28), NOW)


async def _save(*rows: object) -> None:
    async with get_sessionmaker()() as session:
        session.add_all(rows)
        await session.commit()


async def _sent_quote(dept_id: int, days: float, **values: object) -> int:
    quote = Quote(
        department_id=dept_id,
        title="Remote install",
        status="sent",
        sent_at=utcnow() - timedelta(days=days, minutes=5),
        **values,
    )
    await _save(quote)
    return quote.id


def _day(days: int) -> str:
    return (utcnow().date() + timedelta(days=days)).isoformat()


async def _set(client, target: str, target_id: object, **data: str):  # noqa: ANN001, ANN202
    html = (await client.get("/admin/follow-ups")).text
    return await client.post(
        "/admin/follow-ups",
        data={
            "csrf_token": _token(html, "csrf_token"),
            "target": target,
            "target_id": str(target_id),
            "due_on": _day(0),
            "note": "",
            **data,
        },
    )


async def _next(client) -> dict[str, list[tuple[str, str]]]:  # noqa: ANN001
    return _groups((await client.get("/admin")).text)


@integration
async def test_a_follow_up_can_be_set_on_each_kind_of_page(client) -> None:  # noqa: ANN001
    dept = await _make_department()
    targets = {
        "quote": await _quote(status="reviewed"),
        "contact": await _contact(status="replied"),
        "quotation": await _sent_quote(dept, 1),
        "department": dept,
    }
    await _admin(client)
    for name, item_id in targets.items():
        page = f"/admin/{name}s/{item_id}"
        html = (await client.get(page)).text
        assert f'name="target" value="{name}"' in html, name
        assert f'name="due_on" type="date" required value="{_day(7)}"' in html
        saved = await _set(client, name, item_id, note=f"Call <{name}>")
        assert saved.status_code == 303
        assert saved.headers["location"] == f"{page}#follow-up"
        assert f"Call &lt;{name}&gt;" in (await client.get(page)).text
    html = (await client.get("/admin")).text
    rows = _groups(html)["Follow-ups due 4"]
    assert {title for title, _ in rows} == {f"Call &lt;{n}&gt;" for n in targets}
    assert {when for _, when in rows} == {f"Due {_day(0)}"}
    assert "4 follow-ups due" in html
    # The menu counts them, and the full list has them all.
    assert "4" in html.split('href="/admin/follow-ups"', 1)[1].split("</a>", 1)[0]
    assert (await client.get("/admin/follow-ups")).text.count("/done") == 4


@integration
async def test_later_dates_wait_and_done_ones_go(client) -> None:  # noqa: ANN001
    dept = await _make_department()
    await _admin(client)
    await _set(client, "department", dept, due_on=_day(3))
    await _save(FollowUp(department_id=dept, due_on=utcnow().date() - timedelta(days=4)))
    html = (await client.get("/admin")).text
    [(title, when)] = _groups(html)["Follow-ups due 1"]
    assert title.startswith("Follow up with ") and when == f"Due {_day(-4)}"
    assert "1 follow-up due" in html
    assert 'class="next-when is-late"' in html
    listed = (await client.get("/admin/follow-ups")).text
    assert _day(3) in listed and _day(-4) in listed

    late = (await _all(FollowUp))[1]
    token = _token(listed, "csrf_token")
    for _ in range(2):  # pressing it twice changes nothing more
        done = await client.post(
            f"/admin/follow-ups/{late.id}/done", data={"csrf_token": token, "from": "list"}
        )
        assert done.headers["location"] == "/admin/follow-ups"
    assert await _next(client) == {}
    async with get_sessionmaker()() as session:
        entries = await session.execute(
            select(AdminAuditLog.target).where(AdminAuditLog.action == "follow_up_done")
        )
        assert list(entries.scalars()) == [f"department:{dept}"]


@integration
async def test_bad_input_is_refused(client) -> None:  # noqa: ANN001
    dept = await _make_department()
    await _admin(client)
    wrong = await _set(client, "department", dept, due_on="soon", note="<b>Hi</b>")
    assert wrong.status_code == 422
    assert "Enter a date as YYYY-MM-DD" in wrong.text and "&lt;b&gt;Hi" in wrong.text
    assert (await _set(client, "department", dept, due_on=_day(-3))).status_code == 422
    assert (await _set(client, "department", dept, note="x" * 201)).status_code == 422
    assert (await _set(client, "department", dept + 999)).status_code == 404
    assert (await _set(client, "ticket", 1)).status_code == 404
    assert (await _set(client, "department", "1 OR 1=1")).status_code == 404
    assert (await _set(client, "department", dept, csrf_token="no")).status_code == 403
    assert (await client.post("/admin/follow-ups/999/done", data={})).status_code == 403
    assert await _all(FollowUp) == []


@integration
async def test_signed_out_visitors_are_sent_away(client) -> None:  # noqa: ANN001
    assert (await client.get("/admin/follow-ups")).status_code in (303, 401)
    assert (await client.post("/admin/follow-ups", data={})).status_code in (303, 401)


@integration
async def test_answered_inquiries_go_quiet(client) -> None:  # noqa: ANN001
    old = utcnow() - timedelta(days=9, minutes=5)
    await _contact(subject="Old", status="replied", updated_at=old)
    await _contact(subject="Fresh", status="replied", updated_at=utcnow())
    await _contact(subject="Shut", status="closed", updated_at=old)
    talking = await _contact(subject="Talking", status="replied", updated_at=old)
    await _save(
        InquiryReply(
            contact_message_id=talking,
            author_type="admin",
            body="Hi",
            created_at=utcnow() - timedelta(days=1),
        )
    )
    request = await _quote(status="quoted", updated_at=old - timedelta(days=1))
    await _admin(client)
    assert await _next(client) == {
        "Gone quiet 2": [("Pine Hollow VFD", "Quiet for 10 days"), ("Old", "Quiet for 9 days")]
    }
    # A date takes it off until then, and doing it starts a new quiet spell.
    await _set(client, "quote", request, due_on=_day(4))
    assert [t for t, _ in (await _next(client))["Gone quiet 1"]] == ["Old"]
    token = _token((await client.get("/admin/follow-ups")).text, "csrf_token")
    [follow_up] = await _all(FollowUp)
    await client.post(f"/admin/follow-ups/{follow_up.id}/done", data={"csrf_token": token})
    assert [t for t, _ in (await _next(client))["Gone quiet 1"]] == ["Old"]


@integration
async def test_sent_quotes_go_quiet_or_expire(client) -> None:  # noqa: ANN001
    dept = await _make_department()
    today = utcnow().date()
    await _sent_quote(dept, 12)
    await _sent_quote(dept, 3, valid_until=today + timedelta(days=1))
    await _sent_quote(dept, 2, valid_until=today - timedelta(days=1))
    await _sent_quote(dept, 1, valid_until=today + timedelta(days=20))
    await _save(Quote(department_id=dept, title="Draft", status="draft"))
    answered = await _sent_quote(dept, 30)
    async with get_sessionmaker()() as session:
        quote = await session.get(Quote, answered)
        assert quote is not None
        quote.status = "accepted"
        await session.commit()
    await _admin(client)
    assert await _next(client) == {
        "Gone quiet 3": [
            ("Remote install", "Quiet for 12 days"),
            ("Remote install", f"Expires {_day(1)}"),
            ("Remote install", f"Expired {_day(-1)}"),
        ]
    }


@integration
async def test_renewals_show_a_month_ahead(client) -> None:  # noqa: ANN001
    today = utcnow().date()

    def dept(name: str, days: int | None) -> Department:
        return Department(
            name=name,
            department_type="volunteer",
            hosting="unraid",
            plan_renews_on=None if days is None else today + timedelta(days=days),
        )

    await _save(dept("Missed", -5), dept("Soon", 30), dept("Far", 31), dept("None", None))
    await _admin(client)
    html = (await client.get("/admin")).text
    assert _groups(html) == {
        "Renewals soon 2": [("Missed", f"Due {_day(-5)}"), ("Soon", f"Due {_day(30)}")]
    }
    assert "2 renewals soon" in html


@integration
async def test_a_ticket_hands_its_follow_up_to_the_department(client) -> None:  # noqa: ANN001
    item = await _contact()
    await _admin(client)
    await _set(client, "contact", item, note="Send the guide")
    assert (await _convert(client, f"/admin/contacts/{item}")).status_code == 303
    [follow_up], [dept] = await _all(FollowUp), await _all(Department)
    assert (follow_up.contact_message_id, follow_up.department_id) == (None, dept.id)
    assert 'id="follow-up"' not in (await client.get(f"/admin/contacts/{item}")).text
    refused = await _set(client, "contact", item)
    assert refused.status_code == 409


@integration
async def test_deleting_an_inquiry_takes_its_follow_ups(client) -> None:  # noqa: ANN001
    item = await _contact()
    await _admin(client)
    await _set(client, "contact", item)
    html = (await client.get(f"/admin/inquiries/delete?contact={item}")).text
    data = {name: _token(html, name) for name in ("csrf_token", "item")}
    assert (await client.post("/admin/inquiries/delete", data=data)).status_code == 303
    assert await _all(FollowUp) == []
