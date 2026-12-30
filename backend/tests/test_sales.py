"""The sales board, the list of quotes, leads added by hand, and quotes
started from a request."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.admin_auth import utcnow
from app.config import Settings
from app.db import get_sessionmaker
from app.models import (
    CustomerUser,
    Department,
    EmailOutbox,
    FollowUp,
    InquiryReply,
    Quote,
    QuoteRequest,
    Ticket,
    TicketMessage,
    TicketNote,
)
from app.sales import sale_cards
from tests.test_admin import _token
from tests.test_inquiries import _admin, _all, _convert, _form, _quote, _send, mail_on  # noqa: F401
from tests.test_portal import PORTAL, _make_department, _signed_in_customer, _write

integration = pytest.mark.integration
NOW = utcnow()


def _request(status: str = "reviewed", **values: object) -> QuoteRequest:
    return QuoteRequest(
        **{
            "id": 1,
            "department_name": "Pine Hollow",
            "contact_name": "Sam",
            "status": status,
            "created_at": NOW,
            "updated_at": NOW,
            **values,
        }
    )


def _priced(id: int, status: str, cents: int = 100) -> tuple[Quote, str]:
    quote = Quote(
        id=id,
        title=f"Q{id}",
        status=status,
        total_cents=cents,
        created_at=NOW,
        updated_at=NOW,
        sent_at=NOW,
        decided_at=NOW,
    )
    return quote, "Pine Hollow VFD"


@pytest.mark.parametrize(
    ("status", "ticket", "is_open", "quotes", "stages"),
    [
        ("new", None, False, [], ["new"]),
        ("reviewed", None, False, [], ["talking"]),
        ("closed", None, False, [], ["lost"]),
        ("closed", 5, True, [], ["talking"]),
        ("closed", 5, False, [], []),
        ("reviewed", None, False, ["draft"], ["draft"]),
        ("quoted", None, False, ["withdrawn", "sent", "draft"], ["sent"]),
        ("quoted", None, False, ["withdrawn"], ["talking"]),
        ("quoted", None, False, ["declined"], ["lost"]),
        ("new", None, False, ["declined"], ["new"]),
        ("closed", 5, False, ["accepted"], ["won"]),
        ("quoted", None, False, ["accepted", "sent", "declined"], ["won", "sent"]),
    ],
)
def test_stage_follows_the_records(
    status: str, ticket: int | None, is_open: bool, quotes: list[str], stages: list[str]
) -> None:
    rows = [_priced(n, s) for n, s in enumerate(quotes, start=1)]
    cards = sale_cards(_request(status, ticket_id=ticket), rows, is_open)
    assert [c["stage"] for c in cards] == stages


def test_a_draft_on_an_unanswered_request_opens_the_draft() -> None:
    [card] = sale_cards(_request("new"), [_priced(3, "draft")], False)
    assert (card["href"], card["waiting"]) == ("/admin/quotations/3", True)
    [card] = sale_cards(_request("new"), [_priced(3, "sent")], False)
    assert (card["href"], card["waiting"]) == ("/admin/quotes/1", True)


def _board(html: str) -> dict[str, list[str]]:
    """Every column's name, with its cards' titles."""
    columns = {}
    for name, rest in re.findall(r'<h2 id="stage-(\w+)">.*?</h2>(.*?)</section>', html, re.S):
        columns[name] = re.findall(r"<b>(.*?)</b>", rest)
    return columns


async def _get(client, path: str) -> str:  # noqa: ANN001
    response = await client.get(path)
    assert response.status_code == 200, path
    return response.text


@integration
async def test_a_sale_from_request_to_won(client) -> None:  # noqa: ANN001
    item = await _quote(email="Sam@Example.org")
    await _admin(client)
    page = f"/admin/quotes/{item}"
    assert _board(await _get(client, "/admin/sales"))["new"] == ["Pine Hollow VFD"]

    started = await _send(
        client, page, "quotation", department="new", department_name="Pine Hollow VFD"
    )
    [dept] = await _all(Department)
    [contact] = await _all(CustomerUser)
    assert (contact.email, contact.is_primary) == ("sam@example.org", True)
    new_page = f"/admin/departments/{dept.id}/quotes/new"
    assert started.headers["location"] == f"{new_page}?request={item}"
    html = await _get(client, started.headers["location"])
    assert "Install help, Monthly support" in html
    # Their contact cannot sign in, so sending would reach nobody.
    assert "Nobody at Pine Hollow VFD can open this quote yet" in html

    action = f"/admin/departments/{dept.id}/quotes"
    fields = _form(html, action)
    assert fields["request"] == str(item)
    made = await client.post(
        action,
        data={**fields, "title": "Install", "item-0-description": "Install", "item-0-price": "500"},
    )
    [quote] = await _all(Quote)
    assert quote.quote_request_id == item
    board = _board(await _get(client, "/admin/sales"))
    assert (board["new"], board["draft"]) == ([], ["Pine Hollow VFD"])

    quote_page = made.headers["location"]
    html = await _get(client, quote_page)
    sent = await client.post(
        f"{quote_page}/send",
        data={
            "csrf_token": _token(html, "csrf_token"),
            "version": _token(html, "version"),
            "title": "Install",
            "item-0-kind": "service",
            "item-0-description": "Install",
            "item-0-quantity": "1",
            "item-0-price": "500.00",
        },
    )
    assert sent.status_code == 303
    assert (await _all(QuoteRequest))[0].status == "quoted"
    html = await _get(client, "/admin/sales")
    assert _board(html)["sent"] == ["Pine Hollow VFD"]
    assert "$500.00" in html and "No follow-up set" in html
    assert f'href="{quote_page}"' in await _get(client, page)

    async with get_sessionmaker()() as session:
        row = await session.get(Quote, quote.id)
        assert row is not None
        row.status, row.decided_at = "accepted", utcnow()
        await session.commit()
    board = _board(await _get(client, "/admin/sales"))
    assert board["won"] == ["Pine Hollow VFD"] and board["sent"] == []


@integration
async def test_a_known_contact_keeps_their_department(client) -> None:  # noqa: ANN001
    dept = await _make_department()
    async with get_sessionmaker()() as session:
        session.add(CustomerUser(department_id=dept, name="Sam", email="sam@example.org"))
        await session.commit()
    item = await _quote()
    await _admin(client)
    started = await _send(client, f"/admin/quotes/{item}", "quotation")
    assert started.headers["location"] == f"/admin/departments/{dept}/quotes/new?request={item}"
    assert len(await _all(Department)) == 1
    # A request cannot be tied to a department its sender isn't part of.
    other = await _make_department("Elsewhere")
    path = f"/admin/departments/{other}/quotes/new?request={item}"
    assert (await client.get(path)).status_code == 404


@integration
async def test_a_wrong_department_is_refused(client) -> None:  # noqa: ANN001
    item = await _quote()
    await _admin(client)
    page = f"/admin/quotes/{item}"
    for bad in ({"department": "new", "department_name": "x"}, {"department": "999"}):
        refused = await _send(client, page, "quotation", **bad)
        assert refused.status_code == 422
        assert 'class="field-error"' in refused.text
    assert await _all(Department) == [] and await _all(CustomerUser) == []


@integration
async def test_quotes_without_a_request_are_on_the_board(client) -> None:  # noqa: ANN001
    dept = await _make_department("Oakville")
    now = utcnow()
    async with get_sessionmaker()() as session:
        for title, status, days in (
            ("Open", "sent", 200),
            ("Fresh win", "accepted", 5),
            ("Old win", "accepted", 200),
            ("Taken back", "withdrawn", 5),
        ):
            then = now - timedelta(days=days)
            decided = then if status == "accepted" else None
            session.add(
                Quote(
                    department_id=dept,
                    title=title,
                    status=status,
                    total_cents=1000,
                    sent_at=then,
                    decided_at=decided,
                )
            )
        await session.commit()
        first = (await _all(Quote))[0].id
        session.add(FollowUp(quote_id=first, due_on=now.date() - timedelta(days=5)))
        await session.commit()
    await _admin(client)
    html = await _get(client, "/admin/sales")
    assert "Open" in html and "Fresh win" in html
    assert "Old win" not in html and "Taken back" not in html
    assert '<em class="is-late">Follow up' in html

    listed = await _get(client, "/admin/quotations")
    assert all(t in listed for t in ("Open", "Fresh win", "Old win", "Taken back"))
    only = await _get(client, "/admin/quotations?status=withdrawn")
    assert "Taken back" in only and "Fresh win" not in only
    assert "Taken back" in await _get(client, "/admin/quotations?status=nonsense")


LEAD = {
    "department_name": "Elm City FD",
    "contact_name": "Robin Shaw",
    "phone": "555 123 4567",
    "source": "phone",
}


async def _add_lead(client, **values: object):  # noqa: ANN001, ANN202
    token = _token(await _get(client, "/admin/leads/new"), "csrf_token")
    return await client.post("/admin/leads", data={"csrf_token": token, **LEAD, **values})


@integration
async def test_a_lead_is_added_by_hand(client, mail_on: Settings) -> None:  # noqa
    await _admin(client)
    due = (utcnow().date() + timedelta(days=3)).isoformat()
    added = await _add_lead(
        client, notes="Cheap <b>skate</b>", due_on=due, services=["install", "annual"]
    )
    [lead] = await _all(QuoteRequest)
    page = f"/admin/quotes/{lead.id}"
    assert added.headers["location"] == page
    assert (lead.source, lead.status, lead.message) == ("phone", "reviewed", "")
    assert lead.admin_notes == "Cheap <b>skate</b>" and lead.services == ["install", "annual"]
    assert [f.due_on.isoformat() for f in await _all(FollowUp)] == [due]
    assert await _all(EmailOutbox) == []
    assert _board(await _get(client, "/admin/sales"))["talking"] == ["Elm City FD"]

    # Without an email address there is nobody to write to, quote or ticket.
    html = await _get(client, page)
    assert "You have no email address for Robin Shaw" in html and f"{page}/ticket" not in html
    token = {"csrf_token": _token(html, "csrf_token"), "thread_version": "0:0"}
    assert (await client.post(f"{page}/reply", data={**token, "body": "Hi"})).status_code == 422
    assert (await client.post(f"{page}/quotation", data=token)).status_code == 422
    refused = await client.post(f"{page}/ticket", data={**token, "subject": "Hello"})
    assert refused.status_code == 422 and await _all(CustomerUser) == []

    edit = f"/admin/leads/{lead.id}"
    html = await _get(client, edit)
    data = {**_form(html, edit), **LEAD, "email": "robin@example.org"}
    assert (await client.post(edit, data=data)).status_code == 303
    assert (await client.post(edit, data=data)).status_code == 409  # an old page
    assert (await _send(client, page, "reply", body="Good to talk.")).status_code == 303
    [email] = await _all(EmailOutbox)
    assert "skate" not in email.body_text and "you wrote" not in email.body_text

    # The private notes stay private when it becomes a ticket.
    assert (await _convert(client, page)).status_code == 303
    first = (await _all(TicketMessage))[0]
    assert first.body.startswith("Quote request (phone call)") and "skate" not in first.body
    assert [n.body for n in await _all(TicketNote)] == ["Cheap <b>skate</b>"]
    assert len(await _all(Ticket)) == 1 and len(await _all(InquiryReply)) == 1


@integration
async def test_bad_leads_are_refused(client) -> None:  # noqa: ANN001
    await _admin(client)
    for bad, says in (
        ({"phone": ""}, "Give an email address or a phone number"),
        ({"email": "nope"}, "Enter a valid email address"),
        ({"source": "website"}, "Choose where they came from"),
        ({"services": ["free"]}, "Choose from the list"),
        ({"due_on": "soon"}, "Enter a date as YYYY-MM-DD"),
        ({"department_name": ""}, 'id="department_name-error"'),
        ({"notes": "x" * 10001}, "Keep the notes under"),
    ):
        refused = await _add_lead(client, **bad)
        assert refused.status_code == 422 and says in refused.text, bad
    assert (await _add_lead(client, csrf_token="no")).status_code == 403
    assert await _all(QuoteRequest) == []
    # What someone sent through the website is not editable.
    item = await _quote()
    assert (await client.get(f"/admin/leads/{item}")).status_code == 404


@integration
async def test_a_request_with_its_quote_out_is_not_quiet_twice(client) -> None:  # noqa: ANN001
    old = utcnow() - timedelta(days=20)
    item = await _quote(status="quoted", updated_at=old)
    dept = await _make_department()
    async with get_sessionmaker()() as session:
        session.add(
            Quote(
                department_id=dept,
                quote_request_id=item,
                title="Setup",
                status="sent",
                sent_at=old,
            )
        )
        await session.commit()
    await _admin(client)
    html = await _get(client, "/admin")
    assert "1 gone quiet" in html and f'href="/admin/quotes/{item}"' not in html


# Why a sale was lost --------------------------------------------------------


def test_a_withdrawn_quote_is_lost_only_with_a_reason() -> None:
    quote, name = _priced(1, "withdrawn")
    assert [c["stage"] for c in sale_cards(_request(), [(quote, name)], False)] == ["talking"]
    quote.lost_reason = "no_reply"
    [card] = sale_cards(_request(), [(quote, name)], False)
    assert (card["stage"], card["reason"]) == ("lost", "Stopped answering")


async def _sent(dept: int, title: str = "Setup") -> int:
    async with get_sessionmaker()() as session:
        quote = Quote(
            department_id=dept, title=title, status="sent", total_cents=100, sent_at=utcnow()
        )
        session.add(quote)
        await session.commit()
        return quote.id


@integration
async def test_a_department_says_why_it_declined(client, mail_on: Settings) -> None:  # noqa
    me, dept = await _signed_in_customer(client)
    said, silent = await _sent(dept), await _sent(dept, "Training")

    async def decline(quote_id: int, **values: str):  # noqa: ANN202
        shown = (await client.get(f"/api/portal/quotes/{quote_id}", headers=PORTAL)).json()
        return await client.post(
            f"/api/portal/quotes/{quote_id}/decision",
            json={"decision": "decline", "version": shown["quote"]["version"], **values},
            headers=_write(me),
        )

    assert (await decline(said, reason="no_reply")).status_code == 422
    assert (await decline(said, comment="x" * 501)).status_code == 422
    answered = await decline(said, reason="price", comment=" Over <b>budget</b>\nthis year ")
    assert answered.json() == {"status": "declined", "minutes_added": 0}
    assert (await decline(silent)).status_code == 200  # a page from before this existed
    emails = [e.body_text for e in await _all(EmailOutbox)]
    assert any("Why: Price. Over <b>budget</b> this year" in text for text in emails)

    client.cookies.clear()
    await _admin(client)
    html = await _get(client, "/admin/sales")
    assert "Price: Over &lt;b&gt;budget&lt;/b&gt; this year" in html
    assert "Reason not recorded" in html
    assert "Not recorded 1 · Price 1" in html

    page = f"/admin/quotations/{silent}"
    saved = await _send(client, page, "reason", lost_reason="timing", lost_note="")
    assert saved.status_code == 303
    assert "Not the right time 1" in await _get(client, "/admin/sales")
    assert (await _send(client, page, "reason", lost_reason="aliens")).status_code == 422
    stale = {"csrf_token": _token(await _get(client, page), "csrf_token"), "version": "old"}
    assert (await client.post(f"{page}/reason", data=stale)).status_code == 409


@integration
async def test_withdrawing_with_a_reason_is_a_loss(client) -> None:  # noqa: ANN001
    dept = await _make_department()
    lost, replaced = await _sent(dept, "Lost"), await _sent(dept, "Old")
    still_open = await _sent(dept, "Open")
    await _admin(client)
    page = "/admin/quotations/{}".format
    await _send(client, page(lost), "withdraw", lost_reason="no_reply", lost_note="Three calls")
    await _send(client, page(replaced), "withdraw")
    html = await _get(client, "/admin/sales")
    assert "Stopped answering: Three calls" in html and ">Old<" not in html
    html = await _get(client, page(still_open))
    token = _token(html, "csrf_token")
    assert "/reason" not in html
    refused = await client.post(f"{page(still_open)}/reason", data={"csrf_token": token})
    assert refused.status_code == 409


@integration
async def test_a_request_closed_as_lost_keeps_the_reason(client) -> None:  # noqa: ANN001
    item = await _quote(status="reviewed")
    await _admin(client)
    page = f"/admin/quotes/{item}"
    lost = {"lost_reason": "elsewhere", "lost_note": "Went with spreadsheets"}
    assert (await _send(client, page, "", status="closed", **lost)).status_code == 303
    assert "Chose something else: Went with spreadsheets" in await _get(client, "/admin/sales")
    bad = await _send(client, page, "", status="closed", lost_reason="aliens")
    assert bad.status_code == 422
    # Opened again, it is not lost any more.
    await _send(client, page, "", status="reviewed", **lost)
    [request] = await _all(QuoteRequest)
    assert (request.lost_reason, request.lost_note) == ("", "")


@integration
async def test_a_follow_up_counts_for_the_whole_sale(client) -> None:  # noqa: ANN001
    old = utcnow() - timedelta(days=20)
    item = await _quote(status="quoted", updated_at=old)
    dept = await _make_department()
    later = (utcnow() + timedelta(days=5)).date()
    async with get_sessionmaker()() as session:
        both = {"department_id": dept, "quote_request_id": item}
        sent = Quote(**both, title="Setup", status="sent", sent_at=old)
        session.add_all(
            [sent, FollowUp(quote_request_id=item, due_on=later, note="After their meeting")]
        )
        await session.commit()
        quote_id = sent.id
    await _admin(client)
    # Set on the request, so its quote has not gone quiet, and shows it.
    assert "gone quiet" not in await _get(client, "/admin")
    quote_page = await _get(client, f"/admin/quotations/{quote_id}")
    assert "After their meeting" in quote_page
    assert f'Set on <a href="/admin/quotes/{item}">their request</a>' in quote_page
    assert "Set on" not in await _get(client, f"/admin/quotes/{item}")

    # The other way round: set on the draft, for a request that was answered.
    async with get_sessionmaker()() as session:
        quote = await session.get(Quote, quote_id)
        quote.status = "draft"
        [follow_up] = (await session.execute(select(FollowUp))).scalars()
        follow_up.quote_request_id, follow_up.quote_id = None, quote_id
        await session.commit()
    assert "gone quiet" not in await _get(client, "/admin")
    request_page = await _get(client, f"/admin/quotes/{item}")
    assert f'Set on <a href="/admin/quotations/{quote_id}">quote #{quote_id}</a>' in request_page
    # Done just now counts as activity on both.
    async with get_sessionmaker()() as session:
        [follow_up] = (await session.execute(select(FollowUp))).scalars()
        follow_up.done_at = utcnow()
        await session.commit()
    assert "gone quiet" not in await _get(client, "/admin")


@integration
async def test_a_lost_sale_does_not_go_quiet(client) -> None:  # noqa: ANN001
    old = utcnow() - timedelta(days=20)
    item = await _quote(status="quoted", updated_at=old)
    dept = await _make_department()
    async with get_sessionmaker()() as session:
        both = {"department_id": dept, "quote_request_id": item, "created_at": old}
        session.add(Quote(**both, title="Setup", status="declined", sent_at=old, decided_at=old))
        await session.commit()
    await _admin(client)
    assert "gone quiet" not in await _get(client, "/admin")
    # Writing another quote opens it again.
    async with get_sessionmaker()() as session:
        session.add(Quote(**both, title="Smaller setup", status="draft"))
        await session.commit()
    assert "1 gone quiet" in await _get(client, "/admin")


@integration
async def test_a_renewal_copied_from_a_won_quote_is_its_own_sale(client) -> None:  # noqa: ANN001
    item = await _quote(status="quoted")
    dept = await _make_department()
    now = utcnow()
    async with get_sessionmaker()() as session:
        both = {"department_id": dept, "quote_request_id": item, "sent_at": now}
        won = Quote(**both, title="Year 1", status="accepted", decided_at=now, total_cents=100)
        declined = Quote(**both, title="Too much", status="declined", decided_at=now)
        session.add_all([won, declined])
        await session.commit()
        pages = [f"/admin/quotations/{q.id}" for q in (won, declined)]
    await _admin(client)
    for page in pages:
        assert (await _send(client, page, "copy")).status_code == 303
    assert [q.quote_request_id for q in await _all(Quote)] == [item, item, None, item]


@integration
async def test_an_expired_quote_says_so_on_the_board(client) -> None:  # noqa: ANN001
    dept = await _make_department()
    today = utcnow().date()
    async with get_sessionmaker()() as session:
        both = {"department_id": dept, "status": "sent", "sent_at": utcnow()}
        session.add(Quote(**both, title="Open", valid_until=today))
        await session.commit()
    await _admin(client)
    assert "Expired" not in await _get(client, "/admin/sales")
    async with get_sessionmaker()() as session:
        session.add(Quote(**both, title="Old", valid_until=today - timedelta(days=1)))
        await session.commit()
    assert (await _get(client, "/admin/sales")).count("Expired") == 1


@integration
async def test_a_sale_given_up_on_does_not_go_quiet(client) -> None:  # noqa: ANN001
    old = utcnow() - timedelta(days=20)
    item = await _quote(status="quoted", updated_at=old)
    dept = await _make_department()
    async with get_sessionmaker()() as session:
        both = {"department_id": dept, "quote_request_id": item, "sent_at": old}
        session.add(Quote(**both, title="Setup", status="withdrawn"))
        await session.commit()
    await _admin(client)
    assert "1 gone quiet" in await _get(client, "/admin")
    [quote] = await _all(Quote)
    page = f"/admin/quotations/{quote.id}"
    saved = await _send(client, page, "reason", lost_reason="no_reply", lost_note="")
    assert saved.status_code == 303
    assert "gone quiet" not in await _get(client, "/admin")
