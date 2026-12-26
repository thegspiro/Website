from __future__ import annotations

from pathlib import Path


def test_site_copy_has_no_em_dashes() -> None:
    """The house style for everything visitors and customers read. The admin
    pages are left out."""
    backend = Path(__file__).resolve().parent.parent
    portal = backend.parent / "frontend" / "src"
    files = [
        *(backend / "app" / "templates").glob("*.html"),
        *(backend / "content").glob("*.md"),
        *(path for path in portal.rglob("*.tsx") if ".test." not in path.name),
    ]
    assert len(files) > 40
    found = [str(path) for path in files if "\u2014" in path.read_text("utf-8")]
    assert not found
