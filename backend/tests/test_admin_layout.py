"""The admin workspace: its own shell with a sidebar, counts beside the links,
and pages that keep working without script or style attributes."""

from __future__ import annotations

import re

import pytest

from tests.test_portal import _make_department
from tests.test_ticket_tools import _admin, _ticket

pytestmark = pytest.mark.integration


def _sidebar(html: str) -> str:
    return html.split('<div class="admin-side-wide">', 1)[1].split("</nav>", 1)[0]


async def test_admin_has_its_own_shell(client) -> None:  # noqa: ANN001
    await _admin(client)
    html = (await client.get("/admin/tickets")).text
    # Not the public site's header or footer.
    assert 'class="site-header"' not in html and 'class="site-footer"' not in html
    assert "<script" not in html and "style=" not in html
    side = _sidebar(html)
    for href in (
        "/admin",
        "/admin/tickets",
        "/admin/inquiries",
        "/admin/sales",
        "/admin/follow-ups",
        "/admin/departments",
        "/admin/canned",
        "/admin/categories",
        "/admin/prices",
        "/admin/targets",
        "/admin/legal",
        "/admin/passkeys",
    ):
        assert f'href="{href}"' in side, href
    assert side.count('aria-current="page"') == 1
    assert 'href="/admin/tickets" aria-current="page"' in side
    # The phone menu carries the same links.
    menu = html.split('<details class="admin-menu">', 1)[1].split("</details>", 1)[0]
    assert 'href="/admin/departments"' in menu


async def test_sidebar_counts_waiting_tickets_and_new_requests(client) -> None:  # noqa: ANN001
    await _admin(client)
    dept_id = await _make_department()
    await _ticket(dept_id, status="new")
    await _ticket(dept_id, status="waiting_on_us")
    await _ticket(dept_id, status="waiting_on_customer")
    side = _sidebar((await client.get("/admin/departments")).text)
    tickets_link = side.split('href="/admin/tickets"', 1)[1].split("</a>", 1)[0]
    assert (
        '<span class="side-count">2<span class="visually-hidden"> waiting</span></span>'
        in tickets_link
    )
    # No new quote requests or messages: the Inquiries link shows no count.
    inquiries_link = side.split('href="/admin/inquiries"', 1)[1].split("</a>", 1)[0]
    assert "side-count" not in inquiries_link


async def test_signed_out_pages_use_the_small_card(client) -> None:  # noqa: ANN001
    html = (await client.get("/admin/login")).text
    assert '<main id="main" class="admin-signin">' in html
    assert "admin-side" not in html
    assert '<meta name="robots" content="noindex, nofollow">' in html


async def test_ticket_conversation_reads_like_a_chat(client) -> None:  # noqa: ANN001
    await _admin(client)
    dept_id = await _make_department()
    ticket_id = await _ticket(dept_id)
    html = (await client.get(f"/admin/tickets/{ticket_id}")).text
    assert '<div class="thread">' in html
    assert '<section class="composer" aria-labelledby="reply">' in html


async def test_sidebar_counts_skip_a_made_up_cookie(db) -> None:  # noqa: ANN001
    # A cookie that names no session must not trigger the count queries.
    from starlette.requests import Request

    from app.admin_auth import cookie_name
    from app.admin_nav import admin_nav
    from app.config import get_settings
    from app.db import get_sessionmaker

    settings = get_settings()
    cookie = f"{cookie_name(settings)}=not-a-real-session".encode()
    request = Request(
        {"type": "http", "method": "GET", "path": "/admin/login", "headers": [(b"cookie", cookie)]}
    )
    async with get_sessionmaker()() as session:
        await admin_nav(request, session, settings)
    assert not hasattr(request.state, "admin_nav")


async def test_department_fields_are_named_by_their_own_labels(client) -> None:  # noqa: ANN001
    # The "Support hours" card and the "Hours" field once shared an id, so
    # clicking the field's label did nothing.
    await _admin(client)
    dept_id = await _make_department()
    html = (await client.get(f"/admin/departments/{dept_id}")).text
    ids = re.findall(r'\sid="([^"]+)"', html)
    assert len(ids) == len(set(ids)), sorted({i for i in ids if ids.count(i) > 1})
    fields = set(re.findall(r'<(?:input|select|textarea)\b[^>]*\sid="([^"]+)"', html))
    assert set(re.findall(r'<label for="([^"]+)"', html)) <= fields
    assert "hours-bought" in fields and 'name="hours"' in html
    # The dashboard and the form's redirect still link to the card.
    assert '<div class="card stack" id="hours">' in html
