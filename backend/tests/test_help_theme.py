"""The website's look laid over the /help build (app.help_theme)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import get_settings
from app.help_theme import (
    BASE_CONFIG,
    HIDDEN_PAGES,
    OverlayError,
    apply_overlay,
    filter_nav,
    fingerprint,
    overlay_files,
    render_chrome,
)

ROOT_NAV = """# Top-level tabs.
nav:
  - Home: index.md
  - Features: features.md
  - Why The Logbook: why.md
  - Training guides: docs/training
  - Setup & administration: wiki
  - Reference: docs
  - Videos: videos.md
  - FAQ: faq.md
"""


def test_nav_drops_the_pages_the_site_has_and_renames_home() -> None:
    assert filter_nav(ROOT_NAV) == """# Top-level tabs.
nav:
  - Help home: index.md
  - Training guides: docs/training
  - Setup & administration: wiki
  - Reference: docs
  - Videos: videos.md
"""


def test_nav_in_a_layout_it_does_not_know_is_left_alone() -> None:
    other = "nav:\n  - Features:\n      - features.md\n"
    assert filter_nav(other) == other


def test_hidden_pages_go_to_the_sites_own_pages() -> None:
    assert HIDDEN_PAGES == {"features": "/features", "why": "/", "faq": "/faq"}


def test_chrome_is_the_sites_header_and_footer_with_help_current() -> None:
    chrome = render_chrome(get_settings())
    header = chrome["overrides/partials/lb-site-header.html"]
    footer = chrome["overrides/partials/lb-site-footer.html"]
    # MkDocs reads these as templates, so they are kept literal.
    for part in (header, footer):
        assert part.startswith("{% raw %}") and part.rstrip().endswith("{% endraw %}")
    assert 'class="site-header"' in header
    assert '<a href="/help/" aria-current="page">Help</a>' in header
    assert 'href="/quote"' in header
    assert "skip-link" not in header  # Material has its own skip link
    assert 'class="site-footer"' in footer
    assert f"https://github.com/{get_settings().source_repo}" in footer


def test_overlay_files_and_fingerprint() -> None:
    files = overlay_files(get_settings())
    assert {
        "mkdocs.yml",
        "overrides/main.html",
        "overrides/home.html",
        "overrides/partials/header.html",
        "overrides/partials/lb-site-header.html",
        "overrides/partials/lb-site-footer.html",
    } <= set(files)
    assert files["mkdocs.yml"].count(f"INHERIT: {BASE_CONFIG}") == 1
    assert "site_name: The Logbook Help" in files["mkdocs.yml"]
    assert "/static/css/help.css" in files["overrides/main.html"]
    assert fingerprint(files) == fingerprint(dict(files))
    changed = {**files, "overrides/main.html": files["overrides/main.html"] + " "}
    assert fingerprint(changed) != fingerprint(files)


def _docs_site(tmp_path: Path) -> Path:
    docs_site = tmp_path / "docs-site"
    (docs_site / "nav").mkdir(parents=True)
    (docs_site / "overrides").mkdir()
    (docs_site / "mkdocs.yml").write_text("site_name: The Logbook Docs\n")
    (docs_site / "nav" / "root.nav.yml").write_text(ROOT_NAV)
    (docs_site / "overrides" / "home.html").write_text("their home page")
    return docs_site


def test_apply_overlay(tmp_path: Path) -> None:
    docs_site = _docs_site(tmp_path)
    files = overlay_files(get_settings())
    apply_overlay(docs_site, files)
    assert (docs_site / BASE_CONFIG).read_text() == "site_name: The Logbook Docs\n"
    assert (docs_site / "mkdocs.yml").read_text() == files["mkdocs.yml"]
    assert (docs_site / "overrides" / "home.html").read_text() == files["overrides/home.html"]
    assert (docs_site / "overrides" / "partials" / "lb-site-footer.html").is_file()
    nav = (docs_site / "nav" / "root.nav.yml").read_text()
    assert "faq.md" not in nav and "Help home: index.md" in nav


def test_apply_overlay_refuses_a_docs_site_it_does_not_expect(tmp_path: Path) -> None:
    files = overlay_files(get_settings())
    docs_site = _docs_site(tmp_path)
    (docs_site / BASE_CONFIG).write_text("already here")
    with pytest.raises(OverlayError):
        apply_overlay(docs_site, files)

    bare = tmp_path / "bare"
    bare.mkdir()
    with pytest.raises(OverlayError):
        apply_overlay(bare, files)


def test_apply_overlay_stays_inside_docs_site(tmp_path: Path) -> None:
    docs_site = _docs_site(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    for child in (docs_site / "overrides").iterdir():
        child.unlink()
    (docs_site / "overrides").rmdir()
    (docs_site / "overrides").symlink_to(outside)
    with pytest.raises(OverlayError):
        apply_overlay(docs_site, overlay_files(get_settings()))
    assert not any(outside.iterdir())
