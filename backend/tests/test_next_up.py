"""The admin dashboard: what to answer next, soonest first."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest

from app.admin_auth import utcnow
from app.db import get_sessionmaker
from app.models import (
    ContactMessage,
    EmailOutbox,
    InquiryReply,
    QuoteRequest,
    ResponseTarget,
    SyncState,
)
from app.next_up import GROUP_SIZE, span_text
from tests.test_portal import _make_department
from tests.test_ticket_tools import _admin, _ticket

integration = pytest.mark.integration


@pytest.mark.parametrize(
    ("minutes", "text"),
    [
        (0, "1 min"),
        (40, "40 min"),
        (60, "1 h"),
        (110, "1 h 50 min"),
        (-110, "1 h 50 min"),
        (1440, "1 d"),
        (1445, "1 d"),
        (3120, "2 d 4 h"),
    ],
)
def test_span_text(minutes: int, text: str) -> None:
    assert span_text(timedelta(minutes=minutes)) == text


async def _add(*rows: object) -> None:
    async with get_sessionmaker()() as session:
        session.add_all(rows)
        await session.commit()


def _ago(hours: float) -> datetime:
    """Half a minute over, so a slow test or MySQL's rounding to whole
    seconds cannot change the text."""
    return utcnow() - timedelta(hours=hours, seconds=30)


async def _targets() -> None:
    await _add(ResponseTarget(priority="P1", hours=4), ResponseTarget(priority="P3", hours=48))


def _message(subject: str, hours_ago: int, **values: object) -> ContactMessage:
    return ContactMessage(
        name="Pat",
        email="pat@example.org",
        subject=subject,
        message="Hello",
        created_at=_ago(hours_ago),
        **values,
    )


def _groups(html: str) -> dict[str, list[tuple[str, str]]]:
    """Each group's name and count, with every row's title and time."""
    groups = {}
    for part in html.split('<section class="next-group')[1:]:
        part = part.split("</section>", 1)[0]
        name, total = re.search(r"<h2[^>]*>(.*?) <span>(\d+)</span>", part).groups()  # type: ignore
        titles = re.findall(r"<b>(.*?)</b>", part)
        whens = [
            re.sub(r"<svg.*?</svg>", "", w)
            for w in re.findall(r'class="next-when[^>]*>(.*?)</(?:time|span)>', part)
        ]
        groups[f"{name} {total}"] = list(zip(titles, whens, strict=True))
    return groups


@integration
async def test_tickets_are_grouped_by_deadline(client) -> None:  # noqa: ANN001
    await _targets()
    dept = await _make_department()
    now = utcnow() + timedelta(seconds=30)
    admin_id = await _admin(client)

    async def ticket(subject: str, priority: str, hours: float, **values: object) -> None:
        values = {"status": "waiting_on_us", **values}
        since = now - timedelta(hours=hours)
        await _ticket(dept, subject=subject, priority=priority, waiting_since=since, **values)

    await ticket("Just late", "P1", 5, assignee_id=admin_id)
    await ticket("Very late", "P1", 9)
    await ticket("Due soon", "P1", 1)
    await ticket("Has days", "P3", 2)
    await ticket("No target set", "P4", 900)
    await ticket("Their turn", "P1", 90, status="waiting_on_customer")
    await ticket("<b>Done</b>", "P1", 90, status="closed")

    html = (await client.get("/admin")).text
    assert _groups(html) == {
        "Late 2": [("Very late", "4 h 59 min late"), ("Just late", "59 min late")],
        "Due within a day 1": [("Due soon", "Due in 3 h")],
        "Later 2": [("Has days", "Due in 1 d 22 h"), ("No target set", "No target")],
    }
    assert "<p>2 late, 1 due within a day</p>" in html
    late = html.split("Very late", 1)[1].split("Due soon", 1)[0]
    assert "Nobody yet" in late.split("Just late", 1)[0]
    assert ">You<" in late.split("Just late", 1)[1]
    assert "style=" not in html and "<script" not in html


@integration
async def test_new_inquiries_share_the_list(client) -> None:  # noqa: ANN001
    await _admin(client)
    quote = QuoteRequest(
        department_name="Maple <i>Ridge</i>",
        department_type="volunteer",
        contact_name="Dana",
        contact_role="Chief",
        email="dana@example.org",
        hosting="unsure",
        services=["install", "annual"],
        message="Hi",
        created_at=_ago(3),
    )
    answered = _message("Answered us today", 200)
    await _add(quote, answered, _message("Oldest", 30), _message("Handled", 5, status="replied"))
    # Pat's wait starts at their newest answer, not at the first message.
    await _add(
        InquiryReply(
            contact_message_id=answered.id,
            author_type="admin",
            body="Hi",
            created_at=_ago(100),
        ),
        InquiryReply(
            contact_message_id=answered.id,
            author_type="sender",
            body="Thanks",
            created_at=_ago(1),
        ),
    )
    html = (await client.get("/admin")).text
    assert _groups(html) == {
        "New inquiries 3": [
            ("Oldest", "1 d 6 h ago"),
            ("Maple &lt;i&gt;Ridge&lt;/i&gt;", "3 h ago"),
            ("Answered us today", "1 h ago"),
        ]
    }
    assert "Dana, Chief · Install help, Annual support" in html
    assert f'href="/admin/quotes/{quote.id}"' in html
    assert "<p>3 new inquiries</p>" in html


@integration
async def test_answered_inquiries_do_not_crowd_out_a_longer_wait(client) -> None:  # noqa: ANN001
    await _admin(client)
    reopened = [_message(f"Reopened {i}", 500) for i in range(GROUP_SIZE + 1)]
    await _add(*reopened, _message("Waiting longest", 24))
    for author, hours in (("admin", 90), ("sender", 1)):
        await _add(
            *(
                InquiryReply(
                    contact_message_id=item.id,
                    author_type=author,
                    body="Hi",
                    created_at=_ago(hours),
                )
                for item in reopened
            )
        )
    [rows] = _groups((await client.get("/admin")).text).values()
    assert rows[0] == ("Waiting longest", "1 d ago") and len(rows) == GROUP_SIZE


@integration
async def test_an_answer_to_a_reply_sent_elsewhere_restarts_the_wait(
    client,
) -> None:  # noqa: ANN001
    await _admin(client)
    item = _message("Answered by hand", 200)
    await _add(item)
    await _add(
        InquiryReply(
            contact_message_id=item.id, author_type="sender", body="Yes", created_at=_ago(2)
        )
    )
    [rows] = _groups((await client.get("/admin")).text).values()
    assert rows == [("Answered by hand", "2 h ago")]


@integration
async def test_without_targets_tickets_come_first(client) -> None:  # noqa: ANN001
    await _admin(client)
    await _add(_message("A question", 90))
    await _ticket(await _make_department(), subject="Help", status="new", waiting_since=utcnow())
    html = (await client.get("/admin")).text
    assert list(_groups(html)) == ["Tickets waiting on you 1", "New inquiries 1"]
    assert "<p>1 ticket waiting on you, 1 new inquiry</p>" in html
    assert 'Set <a href="/admin/targets">response targets</a>' in html


@integration
async def test_a_long_group_links_to_the_rest(client) -> None:  # noqa: ANN001
    await _admin(client)
    await _targets()
    dept = await _make_department()
    for _ in range(GROUP_SIZE + 2):
        await _ticket(dept, priority="P1", status="new", waiting_since=_ago(9))
    html = (await client.get("/admin")).text
    assert len(_groups(html)[f"Late {GROUP_SIZE + 2}"]) == GROUP_SIZE
    assert '<a href="/admin/tickets?overdue=1">2 more</a>' in html


@integration
async def test_nothing_waiting(client) -> None:  # noqa: ANN001
    await _admin(client)
    html = (await client.get("/admin")).text
    assert "Nothing is waiting on you." in html and _groups(html) == {}


@integration
async def test_system_status_opens_when_something_fails(client) -> None:  # noqa: ANN001
    from app.config import get_settings
    from app.mail import outbox_status
    from app.routes.admin import _system_status

    await _admin(client)
    html = (await client.get("/admin")).text
    assert '<details class="system-status has-problem" open>' in html
    assert "<span>Email is off</span>" in html

    async def failures() -> dict[str, object]:
        async with get_sessionmaker()() as session:
            return {**await outbox_status(session, get_settings()), "enabled": True}

    ran = SyncState(job="content", last_success_at=utcnow())
    broken = SyncState(job="help", last_error="boom")

    def email(days: int) -> EmailOutbox:
        gave_up = utcnow() - timedelta(days=days)
        return EmailOutbox(
            to_addr="a@example.org", subject="S", body_text="B", kind="test", gave_up_at=gave_up
        )

    await _add(email(30))
    assert _system_status(await failures(), None, [ran]) == (
        True,
        "Email and site updates are working",
    )
    assert _system_status(await failures(), None, [])[1].endswith("have not run yet")
    await _add(email(1))
    assert _system_status(await failures(), broken, [ran, broken]) == (
        False,
        "Some email could not be sent. Mailbox not read. Site updates are failing",
    )
