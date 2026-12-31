from __future__ import annotations

import re
from html import unescape

import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.forms import QuoteForm
from app.models import ContactMessage, QuoteRequest

pytestmark = pytest.mark.integration

VALID_QUOTE = {
    "department_name": "Maple Ridge Volunteer Fire Company",
    "department_type": "volunteer",
    "member_count": "35",
    "location": "Maple Ridge, PA",
    "contact_name": "Pat Doe",
    "contact_role": "IT volunteer",
    "email": "pat@example.org",
    "phone": "(555) 010-0000",
    "hosting": "unraid",
    "services": ["install", "retainer"],
    "timeline": "Before spring",
    "message": "We want to move off spreadsheets and need install help.",
}

VALID_CONTACT = {
    "name": "Pat Doe",
    "email": "pat@example.org",
    "organization": "Maple Ridge VFC",
    "subject": "A question",
    "message": "Does The Logbook run on a Raspberry Pi?",
}


async def _token(client, path: str) -> str:  # noqa: ANN001
    page = await client.get(path)
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    match = re.search(r'name="form_token" value="([^"]+)"', page.text)
    assert match
    return match.group(1)


async def _count(model) -> int:  # noqa: ANN001
    async with get_sessionmaker()() as session:
        return len(list((await session.execute(select(model))).scalars()))


async def test_quote_is_stored(client) -> None:  # noqa: ANN001
    token = await _token(client, "/quote")
    response = await client.post(
        "/quote",
        data={**VALID_QUOTE, "form_token": token},
        headers={"cf-connecting-ip": "203.0.113.7"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/thanks"
    async with get_sessionmaker()() as session:
        stored = (await session.execute(select(QuoteRequest))).scalar_one()
    assert stored.department_name == VALID_QUOTE["department_name"]
    assert stored.services == ["install", "retainer"]
    assert stored.member_count == 35
    assert stored.status == "new"
    assert stored.ip_hash and "203.0.113.7" not in stored.ip_hash


async def test_quote_needs_only_four_answers(client) -> None:  # noqa: ANN001
    page = (await client.get("/quote")).text
    assert '<details class="card form-more">' in page
    # The page as a browser sends it: the optional fields are there but blank.
    blank = {
        name: ""
        for name in ("department_type", "member_count", "location", "contact_role", "phone")
    }
    token = await _token(client, "/quote")
    data = {
        "contact_name": "Pat Doe",
        "email": "pat@example.org",
        "department_name": "Maple Ridge VFC",
        "services": ["install"],
        "message": "",
        "hosting": "",
        **blank,
        "form_token": token,
    }
    response = await client.post("/quote", data=data)
    assert response.status_code == 303
    async with get_sessionmaker()() as session:
        stored = (await session.execute(select(QuoteRequest))).scalar_one()
    assert (stored.department_type, stored.hosting, stored.message) == ("", "", "")


@pytest.mark.parametrize("name", ["contact_name", "email", "department_name", "services"])
async def test_quote_required_answers(client, name: str) -> None:  # noqa: ANN001
    token = await _token(client, "/quote")
    data = {k: v for k, v in VALID_QUOTE.items() if k != name}
    response = await client.post("/quote", data={**data, "form_token": token})
    assert response.status_code == 422
    assert f'id="{name}-error"' in response.text


async def test_quote_opens_the_optional_part_when_it_has_an_error(client) -> None:  # noqa: ANN001
    token = await _token(client, "/quote")
    data = {**VALID_QUOTE, "hosting": "the moon", "form_token": token}
    response = await client.post("/quote", data=data)
    assert response.status_code == 422
    assert '<details class="card form-more" open>' in response.text


@pytest.mark.parametrize(
    ("name", "value"),
    [
        *(
            ("member_count", v)
            for v in (".", "12.5", "35.0", "-5", "+35", "1e3", "abc", "0", "1000000")
        ),
        *(("phone", v) for v in ("sdfdsf", "555-010-0000 ext", ".", "()-", "12345")),
    ],
)
async def test_quote_number_fields_refuse_other_text(
    client, name: str, value: str  # noqa: ANN001
) -> None:
    token = await _token(client, "/quote")
    response = await client.post("/quote", data={**VALID_QUOTE, name: value, "form_token": token})
    assert response.status_code == 422
    assert f'id="{name}-error"' in response.text
    # What was typed comes back beside the error, so it can be corrected.
    assert f'name="{name}" type="{"tel" if name == "phone" else "text"}" value="{value}"' in (
        response.text
    )
    assert await _count(QuoteRequest) == 0


@pytest.mark.parametrize("phone", ["5550100000", "+1 (555) 010-0000", "555.010.0000", "010-0000"])
async def test_quote_accepts_usual_phone_formats(client, phone: str) -> None:  # noqa: ANN001
    token = await _token(client, "/quote")
    data = {**VALID_QUOTE, "phone": phone, "member_count": " 120 ", "form_token": token}
    assert (await client.post("/quote", data=data)).status_code == 303
    async with get_sessionmaker()() as session:
        stored = (await session.execute(select(QuoteRequest))).scalar_one()
    assert (stored.phone, stored.member_count) == (phone, 120)


async def test_member_count_is_not_cut_short_by_the_browser(client) -> None:  # noqa: ANN001
    """A short maxlength would turn a pasted " 100000" into 10000, unnoticed."""
    page = (await client.get("/quote")).text
    field = re.search(r'<input id="member_count"[^>]*>', page)
    assert field and 'maxlength="200"' in field.group(0)


async def test_quote_page_loads_its_typing_filter(client) -> None:  # noqa: ANN001
    page = (await client.get("/quote")).text
    src = re.search(r'<script src="(/static/v-[0-9a-f]{12}/js/[^"]+)" defer>', page)
    assert src
    script = await client.get(src.group(1))
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]


async def test_timeline_from_an_older_form_survives_a_correction(client) -> None:  # noqa: ANN001
    assert 'name="timeline"' not in (await client.get("/quote")).text
    token = await _token(client, "/quote")
    first = {**VALID_QUOTE, "timeline": 'Before "spring"', "email": "oops", "form_token": token}
    page = await client.post("/quote", data=first)
    assert page.status_code == 422
    kept = re.search(r'type="hidden" name="timeline" value="([^"]*)"', page.text)
    assert kept
    token = re.search(r'name="form_token" value="([^"]+)"', page.text).group(1)
    again = {**VALID_QUOTE, "timeline": unescape(kept.group(1)), "form_token": token}
    assert (await client.post("/quote", data=again)).status_code == 303
    async with get_sessionmaker()() as session:
        stored = (await session.execute(select(QuoteRequest))).scalar_one()
    assert stored.timeline == 'Before "spring"'


async def test_timeline_that_is_too_long_can_be_corrected(client) -> None:  # noqa: ANN001
    token = await _token(client, "/quote")
    data = {**VALID_QUOTE, "timeline": "x" * 201, "form_token": token}
    page = await client.post("/quote", data=data)
    assert page.status_code == 422
    assert 'id="timeline-error"' in page.text
    assert 'type="hidden" name="timeline"' not in page.text


async def test_missing_token_is_refused(client) -> None:  # noqa: ANN001
    response = await client.post("/quote", data=VALID_QUOTE)
    assert response.status_code == 400
    assert "expired" in response.text
    assert await _count(QuoteRequest) == 0


async def test_token_from_another_visitor_is_refused(client) -> None:  # noqa: ANN001
    token = await _token(client, "/quote")
    client.cookies.clear()
    response = await client.post("/quote", data={**VALID_QUOTE, "form_token": token})
    assert response.status_code == 400


async def test_validation_errors_are_shown_and_escaped(client) -> None:  # noqa: ANN001
    token = await _token(client, "/quote")
    bad = {
        **VALID_QUOTE,
        "email": "not-an-email",
        "department_type": "pirates",
        "services": [],
        "department_name": '<script>alert("x")</script>',
        "form_token": token,
    }
    response = await client.post("/quote", data=bad)
    assert response.status_code == 422
    assert "Enter a valid email address" in response.text
    assert "Choose a department type" in response.text
    assert "<script>alert" not in response.text
    assert "&lt;script&gt;" in response.text
    assert await _count(QuoteRequest) == 0


async def test_each_pricing_card_preselects_its_service(client) -> None:  # noqa: ANN001
    pricing = (await client.get("/pricing")).text
    services = re.findall(r'href="/quote\?service=([a-z]+)"', pricing)
    assert services == ["install", "setup", "hourly", "block", "retainer"]
    for service in services:
        page = (await client.get(f"/quote?service={service}")).text
        assert re.findall(r'value="([a-z]+)" checked', page) == [service]
    page = await client.get("/quote?service=%3Cscript%3E")
    assert page.status_code == 200
    assert " checked" not in page.text and "<script>" not in page.text

    token = await _token(client, "/quote?service=setup")
    data = {**VALID_QUOTE, "services": ["setup"], "form_token": token}
    assert (await client.post("/quote", data=data)).status_code == 303
    async with get_sessionmaker()() as session:
        stored = (await session.execute(select(QuoteRequest))).scalar_one()
    assert stored.services == ["setup"]


async def test_unknown_service_is_rejected(client) -> None:  # noqa: ANN001
    token = await _token(client, "/quote")
    data = {**VALID_QUOTE, "services": ["install", "free-pizza"], "form_token": token}
    assert (await client.post("/quote", data=data)).status_code == 422


async def test_honeypot_drops_silently(client) -> None:  # noqa: ANN001
    token = await _token(client, "/contact")
    response = await client.post(
        "/contact", data={**VALID_CONTACT, "website": "http://spam", "form_token": token}
    )
    assert response.status_code == 303
    assert await _count(ContactMessage) == 0


async def test_contact_is_stored_and_rate_limited(client) -> None:  # noqa: ANN001
    headers = {"cf-connecting-ip": "198.51.100.20"}
    for _ in range(3):
        token = await _token(client, "/contact")
        response = await client.post(
            "/contact", data={**VALID_CONTACT, "form_token": token}, headers=headers
        )
        assert response.status_code == 303
    token = await _token(client, "/contact")
    response = await client.post(
        "/contact", data={**VALID_CONTACT, "form_token": token}, headers=headers
    )
    assert response.status_code == 400
    assert "Too many messages" in response.text
    assert await _count(ContactMessage) == 3

    other = {"cf-connecting-ip": "198.51.100.21"}
    token = await _token(client, "/contact")
    response = await client.post(
        "/contact", data={**VALID_CONTACT, "form_token": token}, headers=other
    )
    assert response.status_code == 303


def test_email_rules() -> None:
    from app.forms import EMAIL_RE

    assert EMAIL_RE.match("o'brien@example.org")
    assert not EMAIL_RE.match("pat@exa'mple.org")
    assert not EMAIL_RE.match("pat@example")
    assert not EMAIL_RE.match("<pat>@example.org")


async def test_empty_forms_say_what_to_enter_and_link_to_it(client) -> None:  # noqa: ANN001
    """The summary lists each problem in the order of the page, goes to the
    field, and has the focus when the page opens."""
    for path, expected in (
        (
            "/quote",
            [
                ("contact_name", "Enter your name"),
                ("email", "Enter your email address"),
                ("department_name", "Enter your department's name"),
                ("services", "Choose at least one kind of help"),
            ],
        ),
        (
            "/contact",
            [
                ("name", "Enter your name"),
                ("email", "Enter your email address"),
                ("subject", "Enter a subject"),
                ("message", "Enter a message"),
            ],
        ),
    ):
        token = await _token(client, path)
        page = await client.post(path, data={"form_token": token})
        assert page.status_code == 422
        summary = re.search(
            r'<div class="notice error-summary"([^>]*)>(.*?)</div>', page.text, re.S
        )
        assert summary and "autofocus" in summary.group(1) and 'tabindex="-1"' in summary.group(1)
        links = re.findall(r'<a href="#([a-z_]+)">([^<]+)</a>', summary.group(2))
        assert [(name, unescape(text)) for name, text in links] == expected
        for name, _ in links:
            assert page.text.count(f' id="{name}"') == 1


async def test_every_quote_field_can_appear_in_the_summary(client) -> None:  # noqa: ANN001
    token = await _token(client, "/quote")
    long = {name: "x" * 5001 for name in QuoteForm.model_fields if name != "services"}
    page = await client.post("/quote", data={**long, "form_token": token})
    linked = set(re.findall(r'<li><a href="#([a-z_]+)">', page.text))
    assert linked == set(QuoteForm.model_fields)


async def test_a_short_answer_is_not_called_empty(client) -> None:  # noqa: ANN001
    token = await _token(client, "/contact")
    page = await client.post(
        "/contact", data={**VALID_CONTACT, "message": "Hi", "form_token": token}
    )
    assert "Message: Use at least 10 characters" in page.text
    assert "Enter a message" not in page.text


async def test_annual_support_is_kept_only_where_it_was_chosen(client) -> None:  # noqa: ANN001
    """Pricing has no plan by that name, so the form doesn't offer it. A form
    or link from before still works."""
    assert "Annual support" not in (await client.get("/quote")).text
    page = (await client.get("/quote?service=annual")).text
    assert 'value="annual" checked' in page
    token = await _token(client, "/quote")
    data = {**VALID_QUOTE, "services": ["annual"], "form_token": token}
    assert (await client.post("/quote", data=data)).status_code == 303
