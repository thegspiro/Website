"""A department's history: one dated list, and the notes kept in it."""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest

from app.admin_auth import utcnow
from app.db import get_sessionmaker
from app.history import department_history, parse_note
from app.models import (
    CustomerUser,
    DepartmentNote,
    FollowUp,
    HourBlock,
    Quote,
    Ticket,
)
from app.routes.admin_customers import TICKET_LABELS
from tests.test_follow_ups import _save
from tests.test_inquiries import _admin, _all, _contact, _form, _quote, _send
from tests.test_portal import PORTAL, _make_customer, _make_department, _signed_in_customer

integration = pytest.mark.integration
TODAY = date(2026, 12, 30)


def test_notes_are_checked() -> None:
    good = {"kind": "call", "happened_on": "2026-12-31", "body": " Rang\r\nback "}
    fields, errors = parse_note(good, TODAY)
    assert errors == {}
    assert fields == {"kind": "call", "happened_on": date(2026, 12, 31), "body": "Rang\nback"}
    for name, bad in (
        ("kind", "fax"),
        ("happened_on", ""),
        ("happened_on", "2027-01-01"),
        ("happened_on", "1999-12-31"),
        ("body", " \n"),
        ("body", "x" * 5001),
    ):
        assert set(parse_note({**good, name: bad}, TODAY)[1]) == {name}, bad
    assert set(parse_note({}, TODAY)[1]) == {"kind", "happened_on", "body"}


async def _history(dept_id: int, limit: int = 50, offset: int = 0) -> tuple[list, bool]:
    async with get_sessionmaker()() as session:
        return await department_history(session, dept_id, TICKET_LABELS, limit=limit, offset=offset)


def _labels(entries: list) -> list[str]:
    return [e["label"] for e in entries]


@integration
async def test_everything_is_in_one_list_newest_first(client) -> None:  # noqa: ANN001
    dept, other = await _make_department(), await _make_department("Elsewhere FD")
    now = utcnow().replace(microsecond=0)

    def ago(days: int):  # noqa: ANN202
        return now - timedelta(days=days)

    request = await _quote(created_at=ago(9), email="nobody@example.org")
    both = {"department_id": dept, "total_cents": 95000}
    await _save(
        Quote(
            **both,
            title="Setup",
            quote_request_id=request,
            status="declined",
            sent_at=ago(8),
            decided_at=ago(5),
            lost_note="Over budget",
        ),
        Quote(**both, title="Smaller setup", status="draft", created_at=ago(4)),
        Quote(department_id=other, title="Not theirs", status="draft"),
        Ticket(department_id=dept, subject="Backup fails", status="closed", created_at=ago(7)),
        Ticket(department_id=other, subject="Not theirs", status="new"),
        HourBlock(department_id=dept, minutes=600, purchased_on=ago(6).date(), note="Invoice 7"),
        DepartmentNote(department_id=dept, kind="call", happened_on=ago(2).date(), body="Rang"),
        DepartmentNote(department_id=other, kind="note", happened_on=ago(2).date(), body="No"),
        FollowUp(department_id=dept, due_on=ago(3).date(), note="Ask", done_at=ago(3)),
        FollowUp(quote_request_id=request, due_on=ago(1).date(), note="Chase", done_at=ago(1)),
        FollowUp(department_id=dept, due_on=ago(1).date(), note="Still open"),
    )
    entries, older = await _history(dept)
    assert not older
    assert _labels(entries) == [
        "Follow-up done",
        "Call",
        "Follow-up done",
        "Quote started",
        "Quote declined",
        "Hours bought",
        "Ticket opened",
        "Quote sent",
        "Quote request",
    ]
    assert entries[4]["text"] == "Over budget"
    # Declining has its own line, so the sent one doesn't repeat it.
    assert entries[7]["about"] == "$950.00"
    assert set(_labels((await _history(other))[0])) == {"Quote started", "Ticket opened", "Note"}

    first, more = await _history(dept, limit=4)
    rest, end = await _history(dept, limit=5, offset=4)
    assert more and not end and first + rest == entries


@integration
async def test_whose_inquiry_it_is(client) -> None:  # noqa: ANN001
    dept, other = await _make_department(), await _make_department("Elsewhere FD")
    await _make_customer(dept, "pat@example.org")
    ticket = Ticket(department_id=other, subject="Moved", status="new")
    await _save(ticket)
    # From a contact's address, in any case; a stranger; and one that became
    # another department's ticket.
    await _contact(subject="Theirs", email="Pat@Example.org")
    await _contact(subject="A stranger's", email="x@example.org")
    await _contact(subject="Now a ticket", email="pat@example.org", ticket_id=ticket.id)
    await _quote(contact_name="Plain", email="pat@example.org")
    quoted = await _quote(contact_name="Quoted elsewhere", email="pat@example.org")
    await _save(Quote(department_id=other, title="Q", status="draft", quote_request_id=quoted))

    titles = {e["title"] for e in (await _history(dept))[0]}
    assert titles == {"Theirs", "From Plain"}
    titles = {e["title"] for e in (await _history(other))[0]}
    assert {"Now a ticket", "From Quoted elsewhere", "Moved"} < titles
    assert not titles & {"Theirs", "A stranger's", "From Plain"}


@integration
async def test_notes_are_added_changed_and_deleted(client) -> None:  # noqa: ANN001
    dept = await _make_department()
    page = f"/admin/departments/{dept}"
    assert (await client.post(f"{page}/notes", data={})).status_code in (303, 401, 403)
    await _admin(client)
    today = utcnow().date().isoformat()
    note = {"kind": "call", "happened_on": today, "body": "Rang <b>Dana</b>"}
    assert (await _send(client, page, "notes", **note)).headers["location"] == f"{page}#history"
    html = (await client.get(page)).text
    assert "Rang &lt;b&gt;Dana&lt;/b&gt;" in html and "See all of it" not in html

    refused = await _send(client, page, "notes", **{**note, "body": ""}, csrf_token="no")
    assert refused.status_code == 403
    refused = await _send(client, page, "notes", **{**note, "happened_on": "soon"})
    assert refused.status_code == 422
    assert "Rang &lt;b&gt;" in refused.text and "Enter a date as YYYY-MM-DD" in refused.text

    [saved] = await _all(DepartmentNote)
    assert saved.created_by is not None
    own = f"/admin/notes/{saved.id}"
    assert f'href="{own}"' in html
    old = _form((await client.get(own)).text, own)
    changed = {**note, "kind": "meeting", "body": "Met"}
    assert (await _send(client, own, "", **{**changed, "body": " "})).status_code == 422
    assert (await _send(client, own, "", **changed)).status_code == 303
    # A page opened before that change can neither overwrite nor delete it.
    assert (await client.post(own, data={**old, **note})).status_code == 409
    assert (await client.post(f"{own}/delete", data=old)).status_code == 409
    assert [(n.kind, n.body) for n in await _all(DepartmentNote)] == [("meeting", "Met")]

    assert (await _send(client, own, "delete")).headers["location"] == f"{page}#history"
    assert await _all(DepartmentNote) == []
    assert (await client.get(own)).status_code == 404
    assert (await client.get("/admin/departments/999999/history")).status_code == 404


@integration
async def test_the_full_list_has_pages(client) -> None:  # noqa: ANN001
    dept = await _make_department()
    day = utcnow().date()
    await _save(
        *(
            DepartmentNote(
                department_id=dept,
                kind="note",
                happened_on=day - timedelta(days=n),
                body=f"Note {n}.",
            )
            for n in range(51)
        )
    )
    await _admin(client)
    page = f"/admin/departments/{dept}"
    html = (await client.get(page)).text
    assert "Note 9." in html and "Note 10." not in html and f'href="{page}/history"' in html
    first = (await client.get(f"{page}/history")).text
    assert "Note 49." in first and "Note 50." not in first and "history?page=2" in first
    last = (await client.get(f"{page}/history?page=2")).text
    assert re.findall(r"Note \d+\.", last) == ["Note 50."] and "history?page=3" not in last
    assert (await client.get(f"{page}/history?page=0")).status_code == 422


@integration
async def test_the_department_never_sees_notes(client) -> None:  # noqa: ANN001
    me, dept = await _signed_in_customer(client)
    await _save(
        DepartmentNote(department_id=dept, kind="note", happened_on=TODAY, body="Hard to reach")
    )
    export = await client.post(
        "/api/portal/department/export", headers={**PORTAL, "X-CSRF-Token": me["csrf_token"]}
    )
    assert "Hard to reach" not in export.text
    assert "Hard to reach" not in (await client.get("/api/portal/me", headers=PORTAL)).text
    assert len(await _all(CustomerUser)) == 1
