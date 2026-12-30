"""Subject pages, menus and problem pages for /help (app.help_theme.library)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.help_theme.library import arrange, sort_pages, undate, write_nav
from app.help_theme.problems import Prose, table_rows, title_of
from app.help_theme.subjects import (
    DEVELOPERS,
    PROBLEM_SECTIONS,
    PROBLEM_STARTS,
    SUBJECTS,
)
from app.help_theme.task_titles import GUIDES

SCHEDULING = """# Shifts & Scheduling

## Shift Swap Requests _(2026-08-18)_

Members trade shifts.

1. Open **My Shifts**.
2. Choose **Swap**.

## Platoon Management

How platoons work. See [the settings](#platoon-management).

## Troubleshooting

| What happened | What it means / what to do |
| --- | --- |
| A swap is stuck on pending | An officer does it. See [Swaps](#shift-swap-requests-2026-08-18) |
| "Member is on leave" | The leave has to end first |
"""

TROUBLESHOOTING = """# Troubleshooting

## Table of Contents

1. [Scheduling](#scheduling-module)

## Scheduling Module

### Common Issues

#### Shift Swap: Request Denied Unexpectedly

**Symptoms**: Both members agreed.

**Causes**:

1. An officer must approve swaps
2. The seat needs a rank

**Solutions**:

1. Read the officer's note
2. Send the request again, unexpectedly or not, in Salesforce. The request was denied.

---

## Widget Trouble (2026-07-14 → 2026-07-16)

### Problem: The widget at "Out of Order" will not move _(2026-10-05)_

**Fix (Fixed 2026-09-30):** Turn it on. See [Scheduling](#scheduling-module) and
[swaps](#shift-swap-request-denied-unexpectedly).
"""

CODES = """# Error Codes

The member sees _"Could not validate credentials **(Error code: LB-AUTH-002)**"_.

## Authentication & session (LB-AUTH)

| Code | Meaning | What to do |
| --- | --- | --- |
| LB-AUTH-001 | Not signed in — no session cookie. | Sign in again. |
| LB-AUTH-002 | Session expired or invalid. | Sign in again. |

`LB-AUTH-002` can mean the key was changed.

## Automatic fallback (LB-API-\\<status\\>)

| Code | Meaning |
| --- | --- |
| LB-API-404 | Record not found. |
"""

MESSAGES = """# Error Messages

## Passwords

| Message | What it means | What to do |
| --- | --- | --- |
| `Link expired` / `Link \\| used` | It is old | Ask for another |
"""

NEWS = """# Recent changes: December 2026

## Recent changes: December 29 – 30, 2026

- **Rigs out of service.** A shift on a rig says so. See
  [Scheduling](Module-Scheduling#rigs).
- **Scheduling.** See [Scheduling](Module-Scheduling).
"""

NAV = """nav:
  - Help home: index.md
  - Training guides: docs/training
  - Setup & administration: wiki
  - Reference: docs
  - Videos: videos.md
"""

CONFIG = """site_name: Docs
exclude_docs: |
  *.sh
  /docs/rules/
  /wiki/README.md

plugins:
  - search
"""


@pytest.fixture
def docs_site(tmp_path: Path) -> Path:
    files = {
        "docs/training/03-scheduling.md": SCHEDULING,
        "docs/TROUBLESHOOTING.md": TROUBLESHOOTING,
        "docs/ERROR_CODES.md": CODES,
        "docs/ERROR_MESSAGES_COMPLETE.md": MESSAGES,
        "docs/CHANGE_AUDIT_2026-12.md": "# Audit\n\n## Pass (2026-12-01)\n",
        "docs/rules/secret.md": "# Not published\n",
        "docs/BRAND_NEW.md": "# A Brand New Page\n",
        "docs/UPGRADING.md": "# Upgrading\n\n## Before You Start (2026-10-01)\n\nRead it.\n",
        "wiki/README.md": "# Not published\n",
        "wiki/Module-Scheduling.md": "# Scheduling Module\n\n## Rigs\n",
        "wiki/Integration-New-Service.md": "# New Service Integration\n",
        "wiki/Recent-Changes-2026-12.md": NEWS,
        "docs-site/content/index.md": "---\ntemplate: home.html\n---\n",
        "docs-site/nav/root.nav.yml": NAV,
        "docs-site/mkdocs.base.yml": CONFIG,
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    assert arrange(tmp_path / "docs-site")
    return tmp_path / "docs-site"


def _in_order(page: str, *texts: str) -> None:
    places = [page.index(text) for text in texts]
    assert places == sorted(places)


def test_a_subject_has_its_tasks_problems_and_guides_on_one_page(docs_site: Path) -> None:
    page = (docs_site / "content/tasks/shifts/index.md").read_text("utf-8")
    _in_order(
        page,
        "[Use the app](../../use/index.md)",
        "# Shifts and scheduling",
        "## Do something",
        "[Swap a shift](swap-a-shift.md)",
        "## Fix a problem",
        # What members say comes before the notes for administrators.
        "[A swap is stuck on pending](../../fix/shifts/a-swap-is-stuck-on-pending.md)",
        "[Shift swap&#58; request denied unexpectedly]",
        "## Learn how it works",
        "03-scheduling.md#platoon-management) <small>1 min</small>",
        "[Scheduling Module](../../../../wiki/Module-Scheduling.md)",
        "## What changed lately",
        "[Rigs out of service](../../../../wiki/Recent-Changes-2026-12.md"
        "#recent-changes-december-29--30-2026) <small>Dec 30</small>",
    )
    # A change named only "Scheduling" says nothing.
    assert page.count("<small>Dec 30</small>") == 1


def test_a_problem_has_a_page_with_its_cause_and_steps(docs_site: Path) -> None:
    folder = docs_site / "content" / "fix"
    page = (folder / "shifts/shift-swap-request-denied-unexpectedly.md").read_text("utf-8")
    _in_order(
        page,
        "[Fix a problem](../index.md) / [Shifts and scheduling](index.md)",
        "# Shift swap&#58; request denied unexpectedly",
        "\nBoth members agreed.",
        "## Why it happens",
        "1. An officer must approve swaps",
        "## How to fix it",
        '<div class="lb-steps" markdown>',
        "1. Read the officer's note",
        "## Similar problems",
        "[More on shifts and scheduling](../../tasks/shifts/index.md)",
        "docs/TROUBLESHOOTING.md#shift-swap-request-denied-unexpectedly)",
    )
    assert "\n---\n\n" not in page.split("# Shift swap", 1)[1]

    row = (folder / "shifts/a-swap-is-stuck-on-pending.md").read_text("utf-8")
    assert "## What to do" in row
    # The link still finds the task, whose heading had a date.
    assert "[Swaps](../../tasks/shifts/swap-a-shift.md)" in row

    message = (folder / "getting-started/link-expired.md").read_text("utf-8")
    assert "Also shown as: `Link | used`." in message and "## What it means" in message


def test_a_section_nobody_sorted_is_still_listed(docs_site: Path) -> None:
    folder = docs_site / "content" / "fix"
    page = (folder / "other/the-widget-at-out-of-order-will-not-move.md").read_text("utf-8")
    assert '"Out of Order"'.replace('"', "&#34;") in page  # as the screen shows it
    assert "Fixed 2026-09-30. Turn it on." in page
    assert "[swaps](../shifts/shift-swap-request-denied-unexpectedly.md)" in page
    assert "[Everything else](other/index.md)" in (folder / "index.md").read_text("utf-8")
    # Contents and headings with nothing under them are not problems.
    assert not list(folder.rglob("*contents*")) and not list(folder.rglob("common-issues*"))


def test_each_error_code_has_a_page(docs_site: Path) -> None:
    folder = docs_site / "content" / "fix" / "codes"
    assert sorted(p.name for p in folder.iterdir()) == [
        "index.md",
        "lb-api-404.md",
        "lb-auth-001.md",
        "lb-auth-002.md",
    ]
    page = (folder / "lb-auth-002.md").read_text("utf-8")
    _in_order(
        page,
        "# LB-AUTH-002&#58; Session expired or invalid",
        "## What to do",
        "Sign in again.",
        "can mean the key was changed.",
    )
    # An anchor it cannot be sure of is left off: a wrong one stops the build.
    fallback = (folder / "lb-api-404.md").read_text("utf-8")
    assert "(../../../../docs/ERROR_CODES.md)" in fallback


def test_menus_go_by_what_people_came_for(docs_site: Path) -> None:
    nav = (docs_site / "nav/root.nav.yml").read_text("utf-8")
    _in_order(
        nav,
        "  - Help home: index.md",
        '  - "Use the app":\n      - use/index.md',
        '      - "Shifts and scheduling":\n          - tasks/shifts/index.md',
        '          - "The full guide": docs/training/03-scheduling.md',
        '  - "Run your server":',
        "docs/UPGRADING.md",
        '  - "Fix a problem":',
        "fix/codes/index.md",
        '  - "Developers":',
        "docs/BRAND_NEW.md",
        "  - Videos: videos.md",
    )
    assert "docs/training\n" not in nav and "CHANGE_AUDIT" not in nav
    # A page with a usual name finds its subject without being listed.
    assert '"New Service": wiki/Integration-New-Service.md' in nav
    assert write_nav("nav:\n  - Home: index.md\n", [], [], [], [], []) == (
        "nav:\n  - Home: index.md\n"
    )


def test_the_projects_own_records_are_out_of_the_way(docs_site: Path) -> None:
    repo = docs_site.parent
    audit = (repo / "docs/CHANGE_AUDIT_2026-12.md").read_text("utf-8")
    assert audit.startswith("---\nsearch:\n  exclude: true\n---\n\n# Audit\n")
    assert "## Pass (2026-12-01)" in audit  # its dates are what it is about
    records = (docs_site / "content/developers/records.md").read_text("utf-8")
    assert "docs/CHANGE_AUDIT_2026-12.md" in records and "exclude: true" in records
    everything = "".join(p.read_text("utf-8") for p in (docs_site / "content").rglob("*.*"))
    assert "Not published" not in everything
    assert "CHANGE_AUDIT" not in (docs_site / "content/tasks/search.json").read_text("utf-8")


def test_documents_keep_their_text_and_their_anchors(docs_site: Path) -> None:
    repo = docs_site.parent
    guide = (repo / "docs/training/03-scheduling.md").read_text("utf-8")
    assert "## Shift Swap Requests { #shift-swap-requests-2026-08-18 data-search-exclude }" in guide
    assert "## Troubleshooting { data-search-exclude }" in guide
    assert "\n## Platoon Management\n" in guide
    long = (repo / "docs/TROUBLESHOOTING.md").read_text("utf-8")
    assert "#### Shift Swap: Request Denied Unexpectedly { data-search-exclude }" in long
    assert "\n### Common Issues\n" in long
    upgrading = (repo / "docs/UPGRADING.md").read_text("utf-8")
    assert "## Before You Start { #before-you-start-2026-10-01 }" in upgrading


def test_undate_leaves_other_text_alone() -> None:
    text = (
        "# X\n\n## Same (2026-01-02)\n\n## Same (2026-01-02)\n\n```\n## In code (2026-01-02)\n```\n"
    )
    assert undate(text) == (
        "# X\n\n## Same { #same-2026-01-02 }\n\n## Same { #same-2026-01-02-1 }\n\n"
        "```\n## In code (2026-01-02)\n```\n"
    )
    for same in ("# X\n\n## Plan (draft)\n", "# X\n\n## Kept (2026-01-02) { #mine }\n", "No title"):
        assert undate(same) == same


def test_what_the_search_looks_in(docs_site: Path) -> None:
    entries = json.loads((docs_site / "content/tasks/search.json").read_text("utf-8"))
    by_title = {entry["t"]: entry for entry in entries}
    code = by_title["LB-AUTH-002: Session expired or invalid"]
    assert code["y"] == "code" and code["u"] == "fix/codes/lb-auth-002/"
    assert code["q"] == "Could not validate credentials"
    assert by_title["A swap is stuck on pending"]["y"] == "problem"
    assert by_title["Shifts and scheduling"]["y"] == "subject"
    assert by_title["Upgrade your server"]["u"] == "docs/UPGRADING/"
    assert "y" not in by_title["Swap a shift"]
    content = docs_site / "content"
    for entry in entries:
        path = entry["u"].partition("#")[0].rstrip("/")
        roots = (
            content / f"{path}.md",
            content / path / "index.md",
            docs_site.parent / f"{path}.md",
        )
        assert any(root.is_file() for root in roots), entry["u"]


def test_titles_keep_names_and_what_the_screen_shows() -> None:
    prose = Prose("Connect it in Salesforce. The request was `Denied`. Then open the calendar.")
    assert title_of("Problem: Salesforce Request Denied — Calendar", prose) == (
        "Salesforce request denied: calendar"
    )
    assert title_of('Error: "Not Found" on a Page _(2026-10-05)_', prose) == (
        '"Not Found" on a page'
    )
    assert title_of("Scheduling Settings", prose) == "Scheduling settings"


def test_table_rows() -> None:
    assert table_rows("| A | B |\n| --- | :-: |\n| `x \\| y` | z |") == [
        ["A", "B"],
        ["`x | y`", "z"],
    ]
    assert table_rows("| A | B |\n| C | D |\n| E | F |") == []
    assert table_rows("Some text") == []


def test_subjects_are_consistent() -> None:
    slugs = [subject.slug for subject in SUBJECTS]
    assert len(slugs) == len(set(slugs))
    assert {slug for slug, _, _ in GUIDES.values()} <= set(slugs)
    known = {*slugs, "developers", "other"}
    assert {*PROBLEM_SECTIONS.values(), *(area for _, area in PROBLEM_STARTS)} <= known
    named = [
        page
        for patterns in [
            *(p for s in SUBJECTS for p in (s.learn, s.setup, s.developers)),
            *(patterns for _, patterns in DEVELOPERS),
        ]
        for page in patterns
        if "*" not in page
    ]
    assert len(named) == len(set(named))
    assert sort_pages({}, [])[1:] == ([], [])
