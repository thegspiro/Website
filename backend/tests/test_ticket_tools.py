from __future__ import annotations

import re
from datetime import date, timedelta

import pyotp
import pytest
from sqlalchemy import select

from app.admin_auth import utcnow
from app.db import get_sessionmaker
from app.models import (
    AdminAuditLog,
    AdminUser,
    CannedReply,
    HourBlock,
    ResponseTarget,
    Ticket,
    TicketNote,
    TimeEntry,
)
from app.security import hash_password
from app.support import hours_text
from tests.test_admin import _make_admin, _sign_in, _token
from tests.test_portal import PORTAL, _make_department, _signed_in_customer, _write

pytestmark = pytest.mark.integration


async def _admin(client) -> int:  # noqa: ANN001
    secret = pyotp.random_base32()
    admin_id = await _make_admin(secret)
    await _sign_in(client, secret)
    return admin_id


async def _csrf(client, path: str = "/admin/tickets") -> str:  # noqa: ANN001
    return _token((await client.get(path)).text, "csrf_token")


async def _ticket(dept_id: int, **fields: object) -> int:
    async with get_sessionmaker()() as session:
        values: dict[str, object] = {"subject": "Backups fail", "status": "new", **fields}
        ticket = Ticket(department_id=dept_id, **values)
        session.add(ticket)
        await session.commit()
        return ticket.id


def _version(html: str, action: str) -> str:
    """The version field of the form that posts to `action`."""
    match = re.search(
        rf'action="{re.escape(action)}"[^>]*>.*?name="version" value="([^"]*)"', html, re.S
    )
    assert match, action
    return match.group(1)


async def _get(ticket_id: int) -> Ticket:
    async with get_sessionmaker()() as session:
        ticket = await session.get(Ticket, ticket_id)
        assert ticket is not None
        return ticket


async def _actions() -> list[str]:
    async with get_sessionmaker()() as session:
        return list((await session.execute(select(AdminAuditLog.action))).scalars())


def test_hours_text() -> None:
    assert hours_text(60) == "1 h"
    assert hours_text(90) == "1.5 h"
    assert hours_text(20) == "0.33 h"
    assert hours_text(0) == "0 h"


# The response clock --------------------------------------------------------


async def test_response_clock_follows_who_owes_a_reply(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    created = await client.post(
        "/api/portal/tickets", json={"subject": "Backups", "body": "How?"}, headers=_write(me)
    )
    ticket_id = created.json()["id"]
    opened = await _get(ticket_id)
    assert opened.priority == "P3" and opened.waiting_since is not None
    customer_cookies = dict(client.cookies)

    client.cookies.clear()
    await _admin(client)
    page = await client.get(f"/admin/tickets/{ticket_id}")
    answered = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            "version": _token(page.text, "version"),
            "body": "Try this.",
            "status": "waiting_on_customer",
        },
    )
    assert answered.status_code == 303
    assert (await _get(ticket_id)).waiting_since is None

    client.cookies.clear()
    for name, value in customer_cookies.items():
        client.cookies.set(name, value)
    replied = await client.post(
        f"/api/portal/tickets/{ticket_id}/messages",
        json={"body": "Still broken"},
        headers=_write(me),
    )
    assert replied.status_code == 201
    assert (await _get(ticket_id)).waiting_since is not None


async def test_support_reply_that_stays_waiting_restarts_the_clock(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    old = utcnow() - timedelta(hours=30)
    ticket_id = await _ticket(dept_id, status="waiting_on_us", waiting_since=old)
    await _admin(client)
    page = await client.get(f"/admin/tickets/{ticket_id}")
    saved = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            "version": _token(page.text, "version"),
            "body": "Looking into it now.",
            "status": "waiting_on_us",
        },
    )
    assert saved.status_code == 303
    assert (await _get(ticket_id)).waiting_since > old


# Ticket details, notes and time ---------------------------------------------


async def test_ticket_details_are_validated_and_audited(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    ticket_id = await _ticket(dept_id)
    admin_id = await _admin(client)
    page = await client.get(f"/admin/tickets/{ticket_id}")
    csrf = _token(page.text, "csrf_token")
    url = f"/admin/tickets/{ticket_id}/details"
    version = _version(page.text, url)

    for bad in (
        {"priority": "P9"},
        {"priority": "P1", "category": "made_up"},
        {"priority": "P1", "assignee": "²"},
        {"priority": "P1", "assignee": "999999"},
    ):
        response = await client.post(url, data={"csrf_token": csrf, "version": version, **bad})
        assert response.status_code == 422, bad
    assert (await client.post(url, data={"priority": "P1"})).status_code == 403

    saved = await client.post(
        url,
        data={
            "csrf_token": csrf,
            "version": version,
            "priority": "P1",
            "category": "upgrade",
            "assignee": admin_id,
        },
    )
    assert saved.status_code == 303
    # A page opened before that save must not quietly undo it.
    stale = await client.post(url, data={"csrf_token": csrf, "version": version, "priority": "P4"})
    assert stale.status_code == 409
    ticket = await _get(ticket_id)
    assert (ticket.priority, ticket.category, ticket.assignee_id) == ("P1", "upgrade", admin_id)
    assert "ticket_details" in await _actions()

    page = await client.get(f"/admin/tickets/{ticket_id}")
    assert "P1 · Urgent" in page.text
    version = _version(page.text, url)

    async with get_sessionmaker()() as session:
        session.add(
            AdminUser(
                email="former@example.org",
                password_hash=hash_password("another long password"),
                totp_enabled=False,
                failed_logins=0,
                is_active=False,
            )
        )
        await session.commit()
        former = (
            await session.execute(
                select(AdminUser.id).where(AdminUser.email == "former@example.org")
            )
        ).scalar_one()
    refused = await client.post(
        url, data={"csrf_token": csrf, "version": version, "priority": "P2", "assignee": former}
    )
    assert refused.status_code == 422


async def test_internal_notes_never_reach_the_portal(client) -> None:  # noqa: ANN001
    me, dept_id = await _signed_in_customer(client)
    created = await client.post(
        "/api/portal/tickets", json={"subject": "Login", "body": "Help"}, headers=_write(me)
    )
    ticket_id = created.json()["id"]
    customer_cookies = dict(client.cookies)

    client.cookies.clear()
    await _admin(client)
    csrf = await _csrf(client)
    empty = await client.post(
        f"/admin/tickets/{ticket_id}/notes", data={"csrf_token": csrf, "body": "   "}
    )
    assert empty.status_code == 422
    added = await client.post(
        f"/admin/tickets/{ticket_id}/notes",
        data={"csrf_token": csrf, "body": "Chief prefers phone calls"},
    )
    assert added.status_code == 303
    page = await client.get(f"/admin/tickets/{ticket_id}")
    assert "Chief prefers phone calls" in page.text
    async with get_sessionmaker()() as session:
        assert len(list((await session.execute(select(TicketNote))).scalars())) == 1

    client.cookies.clear()
    for name, value in customer_cookies.items():
        client.cookies.set(name, value)
    detail = await client.get(f"/api/portal/tickets/{ticket_id}", headers=PORTAL)
    assert detail.status_code == 200
    assert "Chief prefers phone calls" not in detail.text


async def test_time_is_logged_and_checked(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    ticket_id = await _ticket(dept_id)
    await _admin(client)
    csrf = await _csrf(client)
    url = f"/admin/tickets/{ticket_id}/time"
    today = utcnow().date()

    for bad in (
        {"minutes": "0", "work_date": today.isoformat()},
        {"minutes": "1441", "work_date": today.isoformat()},
        {"minutes": "abc", "work_date": today.isoformat()},
        {"minutes": "30", "work_date": "yesterday"},
        {"minutes": "30", "work_date": (today + timedelta(days=1)).isoformat()},
    ):
        response = await client.post(url, data={"csrf_token": csrf, **bad})
        assert response.status_code == 422, bad

    billed = await client.post(
        url,
        data={
            "csrf_token": csrf,
            "minutes": "90",
            "work_date": today.isoformat(),
            "billable": "on",
            "note": "Restored backup",
        },
    )
    assert billed.status_code == 303
    free = await client.post(
        url, data={"csrf_token": csrf, "minutes": "30", "work_date": today.isoformat()}
    )
    assert free.status_code == 303
    async with get_sessionmaker()() as session:
        entries = list((await session.execute(select(TimeEntry).order_by(TimeEntry.id))).scalars())
    assert [(e.minutes, e.billable) for e in entries] == [(90, True), (30, False)]
    page = await client.get(f"/admin/tickets/{ticket_id}")
    assert "2 h" in page.text and "1.5 h billable" in page.text


# Plans and purchased hours ---------------------------------------------------


async def test_plan_and_hours_show_totals_to_the_department(client) -> None:  # noqa: ANN001
    me, dept_id = await _signed_in_customer(client)
    customer_cookies = dict(client.cookies)
    ticket_id = await _ticket(dept_id)

    client.cookies.clear()
    admin_id = await _admin(client)
    page = await client.get(f"/admin/departments/{dept_id}")
    csrf = _token(page.text, "csrf_token")
    plan_url = f"/admin/departments/{dept_id}/plan"
    version = _version(page.text, plan_url)
    bad_plan = await client.post(
        plan_url,
        data={
            "csrf_token": csrf,
            "version": version,
            "plan_renews_on": "next year",
            "logbook_version": "<b>",
        },
    )
    assert bad_plan.status_code == 422
    assert "Enter a date as YYYY-MM-DD" in bad_plan.text
    plan = await client.post(
        plan_url,
        data={
            "csrf_token": csrf,
            "version": version,
            "plan_name": "Standard monthly",
            "plan_renews_on": "2027-06-01",
            "logbook_version": "3.4.1",
        },
    )
    assert plan.status_code == 303
    stale = await client.post(
        plan_url, data={"csrf_token": csrf, "version": version, "plan_name": "Basic"}
    )
    assert stale.status_code == 409

    for hours in ("0", "0.1", "1001", "NaN", "Infinity", "ten"):
        response = await client.post(
            f"/admin/departments/{dept_id}/hours",
            data={"csrf_token": csrf, "hours": hours, "purchased_on": "2026-12-01"},
        )
        assert response.status_code == 422, hours
    added = await client.post(
        f"/admin/departments/{dept_id}/hours",
        data={
            "csrf_token": csrf,
            "hours": "2.49",
            "purchased_on": "2026-12-01",
            "hours_note": "INV-1001",
        },
    )
    assert added.status_code == 303
    async with get_sessionmaker()() as session:
        block = (await session.execute(select(HourBlock))).scalar_one()
        # 2.49 h is 149.4 minutes: the nearest minute, so 149.
        assert (block.minutes, block.note, block.created_by) == (149, "INV-1001", admin_id)
        block.minutes = 150
        session.add_all(
            [
                TimeEntry(
                    ticket_id=ticket_id,
                    admin_user_id=admin_id,
                    minutes=60,
                    work_date=date(2026, 12, 2),
                    billable=True,
                    note="secret detail",
                ),
                TimeEntry(
                    ticket_id=ticket_id,
                    admin_user_id=admin_id,
                    minutes=45,
                    work_date=date(2026, 12, 2),
                    billable=False,
                    note="",
                ),
            ]
        )
        await session.commit()
    page = await client.get(f"/admin/departments/{dept_id}")
    assert "1.5 h left" in page.text and "Standard monthly" in page.text
    assert "1 h used of 2.5 h bought" in page.text

    client.cookies.clear()
    for name, value in customer_cookies.items():
        client.cookies.set(name, value)
    data = (await client.get("/api/portal/department", headers=PORTAL)).json()
    assert data["plan"] == {
        "name": "Standard monthly",
        "renews_on": "2027-06-01",
        "minutes_bought": 150,
        "minutes_used": 60,
    }
    assert "secret detail" not in str(data) and "INV-1001" not in str(data)
    assert me["user"]["email"] == "chief@example.org"


# Saved replies and response targets -----------------------------------------


async def test_saved_replies(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    ticket_id = await _ticket(dept_id)
    await _admin(client)
    csrf = await _csrf(client, "/admin/canned")
    made = await client.post(
        "/admin/canned",
        data={"csrf_token": csrf, "title": "Ask for logs", "body": "Please send <the> log."},
    )
    assert made.status_code == 303
    dup = await client.post(
        "/admin/canned", data={"csrf_token": csrf, "title": "Ask for logs", "body": "Again"}
    )
    assert dup.status_code == 422 and "already has this title" in dup.text
    async with get_sessionmaker()() as session:
        reply = (await session.execute(select(CannedReply))).scalar_one()

    used = await client.get(f"/admin/tickets/{ticket_id}?canned={reply.id}")
    assert "Please send &lt;the&gt; log.</textarea>" in used.text
    missing = await client.get(f"/admin/tickets/{ticket_id}?canned=999999")
    assert missing.status_code == 200

    listing = await client.get("/admin/canned")
    version = _version(listing.text, f"/admin/canned/{reply.id}")
    edited = await client.post(
        f"/admin/canned/{reply.id}",
        data={"csrf_token": csrf, "version": version, "title": "Ask for the log", "body": "Hi"},
    )
    assert edited.status_code == 303
    stale = await client.post(
        f"/admin/canned/{reply.id}",
        data={"csrf_token": csrf, "version": version, "title": "Old title", "body": "Old"},
    )
    assert stale.status_code == 409
    # Delete from the page opened before the edit: refused, nothing lost.
    old_delete = await client.post(
        f"/admin/canned/{reply.id}/delete", data={"csrf_token": csrf, "version": version}
    )
    assert old_delete.status_code == 409
    fresh = _version((await client.get("/admin/canned")).text, f"/admin/canned/{reply.id}/delete")
    deleted = await client.post(
        f"/admin/canned/{reply.id}/delete", data={"csrf_token": csrf, "version": fresh}
    )
    assert deleted.status_code == 303
    async with get_sessionmaker()() as session:
        assert (await session.execute(select(CannedReply))).first() is None
    assert {"canned_saved", "canned_deleted"} <= set(await _actions())


async def test_targets_drive_overdue_lists_and_the_dashboard(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    await _ticket(
        dept_id,
        subject="Server down",
        priority="P1",
        status="waiting_on_us",
        waiting_since=utcnow() - timedelta(hours=5),
    )
    await _ticket(
        dept_id,
        subject="Question",
        priority="P1",
        status="new",
        waiting_since=utcnow() - timedelta(minutes=10),
    )
    await _ticket(
        dept_id,
        subject="Someday",
        priority="P4",
        status="new",
        waiting_since=utcnow() - timedelta(days=30),
    )
    await _admin(client)
    page = await client.get("/admin/targets")
    # The browser's own number check stays on, so a half-typed number is
    # never sent as an empty box (which would clear that target).
    assert 'action="/admin/targets">' in page.text and "novalidate" not in page.text
    csrf = _token(page.text, "csrf_token")
    version = _version(page.text, "/admin/targets")
    for bad in ("0", "721", "²", "1.5", "-3"):
        response = await client.post(
            "/admin/targets", data={"csrf_token": csrf, "version": version, "P1": bad, "P2": "8"}
        )
        assert response.status_code == 422, bad
    saved = await client.post(
        "/admin/targets",
        data={"csrf_token": csrf, "version": version, "P1": "4", "P2": "8", "P3": "", "P4": ""},
    )
    assert saved.status_code == 303
    # A page opened before that save would blank P1 and P2, so it is refused.
    stale = await client.post(
        "/admin/targets", data={"csrf_token": csrf, "version": version, "P3": "24"}
    )
    assert stale.status_code == 409
    async with get_sessionmaker()() as session:
        targets = {
            t.priority: t.hours for t in (await session.execute(select(ResponseTarget))).scalars()
        }
    assert targets == {"P1": 4, "P2": 8}

    overdue = await client.get("/admin/tickets?overdue=1")
    assert "Server down" in overdue.text
    assert "Question" not in overdue.text and "Someday" not in overdue.text
    waiting = await client.get("/admin/tickets?status=waiting&priority=P1")
    assert "Server down" in waiting.text and "Question" in waiting.text
    assert "Someday" not in waiting.text
    unassigned = await client.get("/admin/tickets?assignee=none")
    assert "Someday" in unassigned.text
    assert (await client.get("/admin/tickets?assignee=²")).status_code == 200

    dashboard = await client.get("/admin")
    assert "3 open with nobody handling" in dashboard.text
    assert "/admin/tickets?status=open&amp;assignee=none" in dashboard.text
    assert "style=" not in dashboard.text.split("<main", 1)[-1]


async def test_tickets_of_a_disabled_admin_count_as_unassigned(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    async with get_sessionmaker()() as session:
        gone = AdminUser(
            email="gone@example.org",
            password_hash=hash_password("another long password"),
            totp_enabled=False,
            failed_logins=0,
            is_active=False,
        )
        session.add(gone)
        await session.commit()
        gone_id = gone.id
    await _ticket(dept_id, subject="Orphaned ticket", assignee_id=gone_id)
    await _ticket(dept_id, subject="Finished ticket", status="closed")
    admin_id = await _admin(client)
    await _ticket(dept_id, subject="Mine to do", assignee_id=admin_id)

    nobody = await client.get("/admin/tickets?status=open&assignee=none")
    assert "Orphaned ticket" in nobody.text
    assert "Finished ticket" not in nobody.text and "Mine to do" not in nobody.text
    dashboard = await client.get("/admin")
    assert "1 open with nobody handling" in dashboard.text


# Categories -----------------------------------------------------------------


async def test_a_fresh_install_has_the_seven_categories(client) -> None:  # noqa: ANN001
    await _admin(client)
    page = await client.get("/admin/categories")
    for label in (
        "Install",
        "Upgrade",
        "Something broken",
        "How do I…",
        "Moving records in",
        "Training",
        "Other",
    ):
        assert f'value="{label}"' in page.text


async def test_admins_add_rename_and_hide_categories(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    ticket_id = await _ticket(dept_id, category="training")
    other_id = await _ticket(dept_id, subject="Other ticket")
    await _admin(client)
    page = await client.get("/admin/categories")
    csrf = _token(page.text, "csrf_token")

    for bad in ("", "x", "y" * 61, "install"):
        response = await client.post("/admin/categories", data={"csrf_token": csrf, "label": bad})
        assert response.status_code == 422, bad
    added = await client.post(
        "/admin/categories", data={"csrf_token": csrf, "label": "Radio <programming>"}
    )
    assert added.status_code == 303
    page = await client.get("/admin/categories")
    assert 'value="Radio &lt;programming&gt;"' in page.text
    assert 'action="/admin/categories/radio_programming"' in page.text

    # Renaming keeps the key, so tickets in it show the new name.
    version = _version(page.text, "/admin/categories/training")
    renamed = await client.post(
        "/admin/categories/training",
        data={"csrf_token": csrf, "version": version, "label": "Officer training"},
    )
    assert renamed.status_code == 303
    stale = await client.post(
        "/admin/categories/training",
        data={"csrf_token": csrf, "version": version, "label": "Training again"},
    )
    assert stale.status_code == 409
    taken = await client.post(
        "/admin/categories/upgrade",
        data={
            "csrf_token": csrf,
            "version": _version(page.text, "/admin/categories/upgrade"),
            "label": "officer TRAINING",
        },
    )
    assert taken.status_code == 422 and "already has this name" in taken.text
    listing = await client.get("/admin/tickets")
    assert "Officer training" in listing.text

    page = await client.get("/admin/categories")
    hidden = await client.post(
        "/admin/categories/training/active",
        data={
            "csrf_token": csrf,
            "version": _version(page.text, "/admin/categories/training"),
            "active": "0",
        },
    )
    assert hidden.status_code == 303
    assert (
        await client.post("/admin/categories/NOPE/active", data={"csrf_token": csrf})
    ).status_code == 404

    # A ticket already in the hidden category keeps it and can still save.
    page = await client.get(f"/admin/tickets/{ticket_id}")
    assert 'value="training" selected' in page.text
    kept = await client.post(
        f"/admin/tickets/{ticket_id}/details",
        data={
            "csrf_token": csrf,
            "version": _version(page.text, f"/admin/tickets/{ticket_id}/details"),
            "priority": "P2",
            "category": "training",
        },
    )
    assert kept.status_code == 303
    assert (await _get(ticket_id)).category == "training"

    # Other tickets cannot pick a hidden or unknown category.
    page = await client.get(f"/admin/tickets/{other_id}")
    assert 'value="training"' not in page.text
    details = f"/admin/tickets/{other_id}/details"
    for category in ("training", "made_up"):
        refused = await client.post(
            details,
            data={
                "csrf_token": csrf,
                "version": _version(page.text, details),
                "priority": "P3",
                "category": category,
            },
        )
        assert refused.status_code == 422, category
    chosen = await client.post(
        details,
        data={
            "csrf_token": csrf,
            "version": _version(page.text, details),
            "priority": "P3",
            "category": "radio_programming",
        },
    )
    assert chosen.status_code == 303
    assert {"category_added", "category_renamed", "category_hidden"} <= set(await _actions())


async def test_a_refused_time_entry_keeps_what_was_typed(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    ticket_id = await _ticket(dept_id)
    await _admin(client)
    csrf = await _csrf(client, f"/admin/tickets/{ticket_id}")
    refused = await client.post(
        f"/admin/tickets/{ticket_id}/time",
        data={"csrf_token": csrf, "minutes": "30", "work_date": "yesterday", "note": "Call"},
    )
    assert refused.status_code == 422
    form = refused.text.split(f'action="/admin/tickets/{ticket_id}/time"', 1)[1].split("</form>")[0]
    assert 'value="30"' in form and 'value="yesterday"' in form and 'value="Call"' in form
    # Billable was left unticked, so it stays unticked.
    assert 'name="billable">' in form and "checked" not in form
    fresh = await client.get(f"/admin/tickets/{ticket_id}")
    fresh_form = fresh.text.split(f'action="/admin/tickets/{ticket_id}/time"', 1)[1]
    assert 'name="billable" checked>' in fresh_form.split("</form>")[0]


async def test_saving_details_keeps_a_disabled_owner(client) -> None:  # noqa: ANN001
    dept_id = await _make_department()
    async with get_sessionmaker()() as session:
        gone = AdminUser(
            email="riley@example.org",
            password_hash=hash_password("another long password"),
            totp_enabled=False,
            failed_logins=0,
            is_active=False,
        )
        session.add(gone)
        await session.commit()
        gone_id = gone.id
    ticket_id = await _ticket(dept_id, assignee_id=gone_id)
    await _admin(client)
    page = await client.get(f"/admin/tickets/{ticket_id}")
    assert f'<option value="{gone_id}" selected>riley@example.org (disabled)</option>' in page.text
    url = f"/admin/tickets/{ticket_id}/details"
    data = {
        "csrf_token": _token(page.text, "csrf_token"),
        "version": _version(page.text, url),
        "priority": "P2",
        "assignee": str(gone_id),
    }
    assert (await client.post(url, data=data)).status_code == 303
    async with get_sessionmaker()() as session:
        ticket = await session.get(Ticket, ticket_id)
        assert ticket is not None and ticket.assignee_id == gone_id and ticket.priority == "P2"
    # But a disabled admin can't be newly chosen for another ticket.
    other = await _ticket(dept_id)
    page = await client.get(f"/admin/tickets/{other}")
    url = f"/admin/tickets/{other}/details"
    data.update(version=_version(page.text, url), csrf_token=_token(page.text, "csrf_token"))
    assert (await client.post(url, data=data)).status_code == 422


async def test_a_refused_note_keeps_what_was_typed(client) -> None:  # noqa: ANN001
    ticket_id = await _ticket(await _make_department())
    await _admin(client)
    csrf = await _csrf(client)
    url = f"/admin/tickets/{ticket_id}/notes"
    refused = await client.post(url, data={"csrf_token": csrf, "body": "Call back " + "x" * 10000})
    assert refused.status_code == 422
    assert 'rows="3">Call back xxx' in refused.text
    empty = await client.post(url, data={"csrf_token": csrf, "body": " "})
    assert empty.status_code == 422 and "Write something first" in empty.text


async def test_a_reply_the_database_cannot_hold_is_sent_back(client) -> None:  # noqa: ANN001
    ticket_id = await _ticket(await _make_department())
    await _admin(client)
    page = await client.get(f"/admin/tickets/{ticket_id}")
    refused = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={
            "csrf_token": _token(page.text, "csrf_token"),
            "version": _token(page.text, "version"),
            "status": "waiting_on_us",
            "body": "🚒" * 17000,  # under 20,000 characters, over 65,535 bytes
        },
    )
    assert refused.status_code == 422
    assert "The reply is too long." in refused.text


async def test_a_mistyped_ticket_address_is_a_missing_page(client) -> None:  # noqa: ANN001
    await _admin(client)
    missing = await client.get("/admin/tickets/abc")
    assert missing.status_code == 404 and "Page not found" in missing.text
    bad_page = await client.get("/admin/tickets?page=0")
    assert bad_page.status_code == 422
    assert bad_page.headers["content-type"].startswith("text/html")
