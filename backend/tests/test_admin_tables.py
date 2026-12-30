"""Admin tables on phones: each row becomes a small card, and every value is
named by its cell's data-label (site.css), so a cell without one loses its
heading there."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ADMIN = Path(__file__).resolve().parent.parent / "app" / "templates" / "admin"
TABLE_RE = re.compile(r'<table class="[^"]*\badmin-table\b.*?</table>', re.S)
WITH_TABLES = sorted(p for p in ADMIN.glob("*.html") if TABLE_RE.search(p.read_text("utf-8")))


def test_the_admin_has_tables() -> None:
    assert WITH_TABLES


@pytest.mark.parametrize("path", WITH_TABLES, ids=lambda p: p.stem)
def test_every_cell_names_its_column(path: Path) -> None:
    for table in TABLE_RE.findall(path.read_text("utf-8")):
        body = re.sub(r"<tfoot>.*?</tfoot>", "", table, flags=re.S)
        for cell in re.findall(r"<td\b[^>]*>", body):
            # A message across the whole row stands for no single column.
            assert "data-label=" in cell or "colspan=" in cell, cell
