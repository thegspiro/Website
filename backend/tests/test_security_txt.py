from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.config import Settings, get_settings

URL = "/.well-known/security.txt"


@pytest.mark.parametrize(
    "value",
    [
        "security@example.org",
        "first.o'neil+sec@mail.example.co.uk",
        "https://example.org/security",
        "https://[2001:db8::10]/report",
        "https://docs.google.com/forms/d/e/" + "x" * 300 + "/viewform",
        "  a@b.co  ",
        "",
    ],
)
def test_security_contact_accepts_addresses(value: str) -> None:
    assert Settings(security_contact=value).security_contact == value.strip()


@pytest.mark.parametrize(
    "value",
    [
        "not an address",
        "http://example.org/security",
        "a@b.co\nExpires: never",
        "a@@b.co",
        "javascript:alert(1)",
        "https://",
        "mailto:a@b.co",
        "security@",
        "@example.org",
        "security@localhost",
        "security#reports@example.org",
        "security?x@example.org",
        "https://#report",
        "https:///path",
        "https://example.org:99999/",
        "https://example.org/" + "x" * 2048,
    ],
)
def test_security_contact_refuses_other_values(value: str) -> None:
    with pytest.raises(ValidationError):
        Settings(security_contact=value)


@pytest.mark.integration
async def test_not_served_without_a_contact(client) -> None:  # noqa: ANN001
    assert (await client.get(URL)).status_code == 404
    assert (await client.get("/security.txt")).status_code == 404


@pytest.mark.integration
@pytest.mark.parametrize(
    ("contact", "line"),
    [
        ("security@example.org", "Contact: mailto:security@example.org"),
        ("https://example.org/report", "Contact: https://example.org/report"),
    ],
)
async def test_served_once_set(
    client, monkeypatch, contact: str, line: str
) -> None:  # noqa: ANN001
    monkeypatch.setattr(get_settings(), "security_contact", contact)
    response = await client.get(URL)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    lines = response.text.splitlines()
    assert lines[0] == line
    assert f"Canonical: {get_settings().public_base_url}/.well-known/security.txt" in lines
    expires = next(v for v in lines if v.startswith("Expires: "))[len("Expires: ") :]
    assert expires.endswith("Z")
    when = datetime.fromisoformat(expires.replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)
    # RFC 9116 asks for less than a year ahead.
    assert now + timedelta(days=170) < when < now + timedelta(days=365)
    legacy = await client.get("/security.txt", follow_redirects=False)
    assert legacy.status_code == 301
    assert legacy.headers["location"] == URL
