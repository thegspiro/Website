from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pyotp
import pytest

from app import legal
from app.config import get_settings
from tests.test_admin import _make_admin, _sign_in


def test_fill_in_fields_are_found() -> None:
    text = (
        "By [BUSINESS NAME], [ENTITY TYPE]. Keep [RETENTION PERIOD, e.g. 3 years]. "
        "[IF ANALYTICS ARE USED: x.] [BUSINESS NAME] again; "
        "a [link](https://x) and [lowercase] stay, as do link labels such as "
        "[ACME Fire Systems](https://example.org) and [MIT][1]. "
        "Write to [PRIVACY EMAIL]: we answer.\n\n"
        "[ABC LLC]: https://example.org\n"
    )
    assert legal.placeholders(text) == [
        "[BUSINESS NAME]",
        "[ENTITY TYPE]",
        "[RETENTION PERIOD, e.g. 3 years]",
        "[IF ANALYTICS ARE USED: x.]",
        "[PRIVACY EMAIL]",
    ]


def test_the_shipped_drafts_still_need_filling_in() -> None:
    for name in legal.PAGES:
        assert "[BUSINESS NAME]" in legal.placeholders(legal.legal_text(name))


@pytest.fixture
def filled(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Pretend the terms were filled in; the privacy policy still has gaps."""
    (tmp_path / "legal").mkdir()
    (tmp_path / "legal" / "terms.md").write_text("# Terms of Service\n\nBy Acme LLC.\n")
    (tmp_path / "legal" / "privacy.md").write_text("# Privacy Policy\n\nBy [BUSINESS NAME].\n")
    monkeypatch.setattr(legal, "CONTENT_DIR", tmp_path)
    legal.legal_text.cache_clear()
    yield
    legal.legal_text.cache_clear()


@pytest.mark.integration
async def test_pages_stay_hidden_until_switched_on(client) -> None:  # noqa: ANN001
    for path in ("/terms", "/privacy"):
        assert (await client.get(path)).status_code == 404
        assert (await client.head(path)).status_code == 404
    home = await client.get("/")
    assert 'href="/terms"' not in home.text
    sitemap = (await client.get("/sitemap-site.xml")).text
    assert "/terms</loc>" not in sitemap and "/privacy</loc>" not in sitemap


@pytest.mark.integration
async def test_only_finished_pages_go_live(client, filled, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(get_settings(), "legal_pages_enabled", True)
    terms = await client.get("/terms")
    assert terms.status_code == 200 and "By Acme LLC." in terms.text
    assert (await client.head("/terms")).status_code == 200
    assert (await client.get("/privacy")).status_code == 404
    assert (await client.head("/privacy")).status_code == 404
    home = await client.get("/")
    assert '<a href="/terms">Terms of Service</a>' in home.text
    assert 'href="/privacy"' not in home.text
    sitemap = (await client.get("/sitemap-site.xml")).text
    assert "/terms</loc>" in sitemap and "/privacy</loc>" not in sitemap


@pytest.mark.integration
async def test_admin_preview_lists_what_is_missing(client, filled) -> None:  # noqa: ANN001
    assert (await client.get("/admin/legal")).status_code == 303
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _sign_in(client, secret)
    page = await client.get("/admin/legal")
    assert page.status_code == 200
    assert "<strong>off</strong>" in page.text
    assert "<code>[BUSINESS NAME]</code>" in page.text
    assert "By Acme LLC." in page.text
