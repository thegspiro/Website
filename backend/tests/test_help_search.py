from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.config import get_settings
from app.help_search import MAX_SUGGESTIONS, help_pages, parse_index, suggest, words_of
from tests.helpers import SHA_A, SHA_B, clear_help, make_release
from tests.test_portal import PORTAL, _signed_in_customer, _write

INDEX = {
    "config": {"lang": ["en"]},
    "docs": [
        {"location": "", "title": "The Logbook", "text": "<p>Welcome to the guides.</p>"},
        {
            "location": "install/",
            "title": "Installing on Unraid",
            "text": "<p>Install The Logbook on <strong>Unraid</strong> with Docker.</p>",
        },
        {
            "location": "install/#ports",
            "title": "Ports",
            "text": "<p>Change the web port if 8080 is taken.</p>",
        },
        {
            "location": "backups/",
            "title": "Backups and restore",
            "text": "<p>Nightly backups of the database &amp; uploads.</p>",
        },
        {
            "location": "training/",
            "title": "Training records",
            "text": "<p>Record training hours and certifications for members.</p>",
        },
        {"location": "../escape/", "title": "Outside", "text": "<p>backups unraid</p>"},
        {"location": "https://evil.example/", "title": "External", "text": "backups"},
        {"location": "orphan/#part", "title": "Orphan", "text": "backups restore"},
        "not a dict",
    ],
}


def _pages():  # noqa: ANN202
    return parse_index(json.dumps(INDEX).encode())


def test_words_drop_short_and_common_words() -> None:
    assert words_of("How do I restore the Backups on Unraid?") == ["restore", "backups", "unraid"]


def test_index_is_read_per_page_and_ignores_outside_links() -> None:
    pages = {p.url: p for p in _pages()}
    assert set(pages) == {"install/", "backups/", "training/"}
    # A section's words count for its page.
    assert "port" in pages["install/"].words or "8080" in pages["install/"].words
    assert pages["backups/"].snippet == "Nightly backups of the database & uploads."
    assert pages["install/"].title == "Installing on Unraid"


def test_suggestions_rank_title_matches_first() -> None:
    found = suggest(_pages(), "Nightly backups stopped after I changed the port")
    assert [s.url for s in found][0] == "/help/backups/"
    assert all(s.url.startswith("/help/") for s in found)


def test_a_section_match_finds_its_page() -> None:
    found = suggest(_pages(), "web port 8080 is taken by another container")
    assert [s.url for s in found] == ["/help/install/"]


def test_weak_or_empty_queries_suggest_nothing() -> None:
    assert suggest(_pages(), "") == []
    assert suggest(_pages(), "how do I do this please") == []
    # One shared body word is not enough.
    assert suggest(_pages(), "members") == []


def test_at_most_a_few_suggestions() -> None:
    many = {
        "docs": [
            {"location": f"p{n}/", "title": f"Backups guide {n}", "text": "backups restore"}
            for n in range(10)
        ]
    }
    found = suggest(parse_index(json.dumps(many).encode()), "backups restore")
    assert len(found) == MAX_SUGGESTIONS


def test_a_broken_index_is_rejected() -> None:
    with pytest.raises(ValueError):
        parse_index(b"{not json")
    with pytest.raises(ValueError):
        parse_index(b'{"docs": "nope"}')


# Served index ---------------------------------------------------------------


def test_pages_come_from_the_published_build(help_dir: Path) -> None:
    clear_help(help_dir)
    assert help_pages(get_settings()) == ()
    make_release(help_dir, SHA_A, {"index.html": "x"})
    assert help_pages(get_settings()) == ()
    make_release(help_dir, SHA_A, {"search/search_index.json": json.dumps(INDEX)}, build=1)
    assert {p.url for p in help_pages(get_settings())} == {"install/", "backups/", "training/"}
    make_release(help_dir, SHA_B, {"search/search_index.json": "{broken"})
    assert help_pages(get_settings()) == ()
    clear_help(help_dir)


@pytest.mark.integration
async def test_portal_suggests_guides(client, help_dir: Path) -> None:  # noqa: ANN001
    make_release(help_dir, SHA_A, {"search/search_index.json": json.dumps(INDEX)})
    try:
        anonymous = await client.post(
            "/api/portal/help-suggestions", json={"text": "backups"}, headers=PORTAL
        )
        assert anonymous.status_code == 401
        me, _ = await _signed_in_customer(client)
        found = await client.post(
            "/api/portal/help-suggestions",
            json={"text": "Our nightly backups stopped"},
            headers=_write(me),
        )
        assert found.status_code == 200
        assert found.headers["cache-control"] == "no-store"
        assert found.json()["suggestions"] == [
            {
                "url": "/help/backups/",
                "title": "Backups and restore",
                "snippet": "Nightly backups of the database & uploads.",
            }
        ]
        # Needs the CSRF token like any other change-shaped request.
        no_csrf = await client.post(
            "/api/portal/help-suggestions", json={"text": "backups"}, headers=PORTAL
        )
        assert no_csrf.status_code == 403
        too_long = await client.post(
            "/api/portal/help-suggestions", json={"text": "x" * 2001}, headers=_write(me)
        )
        assert too_long.status_code == 422
    finally:
        clear_help(help_dir)
