"""Task pages cut from the training guides for /help (app.help_theme.tasks)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.config import get_settings
from app.help_theme import apply_overlay, overlay_files
from app.help_theme.library import arrange
from app.help_theme.task_titles import (
    ALSO_FIND,
    ALSO_TASKS,
    COMMON,
    GUIDES,
    MAIN_STEPS,
    NOT_TASKS,
    TITLES,
)
from app.help_theme.tasks import (
    _take_videos,
    blocks,
    first_steps,
    parse_guide,
    slugify,
    title_from_heading,
)

ELECTIONS = """# Elections & Voting

Intro.

## Table of Contents

1. [Casting Votes](#casting-votes)
2. [Tie Handling](#tie-handling)

---

## Casting Votes

<!-- video: 12-elections-04-voting.mp4 -->

> **Video:** [The Voting Experience](https://www.youtube.com/watch?v=rRIihPM2NQA)

<!-- /video -->

### In the App

One ballot for every item.

1. Open **Elections**. See [Tie Handling](#tie-handling),
   [by email](#from-the-ballot-email-2026-11-13)
   and `[code](#in-the-app)`.
2. Select **Cast Ballot** _(2026-12-05)_; it then shows a receipt.

![The receipt](./images/14-27-vote-receipt.png)

3. Save it. [Swap a shift](./03-scheduling.md#shift-swap-requests) or read the
   [glossary](./GLOSSARY.md#ballot) and [upgrade notes](../UPGRADING.md).

### From the Ballot Email _(2026-11-13)_

1. Open the email.
2. Select the link.

#### What if …?

It says **You've already voted**: see [the app](#in-the-app).

### Vote Receipts

1. Only one step.

## Tie Handling

Nothing to follow here.

## Realistic Example: Election Night

### Part 1

1. One.
2. Two.
"""

SCHEDULING = """# Shifts & Scheduling

## Shift Swap Requests

1. Go to **My Shifts**.
2. Select **Swap**.

```text
## Not a heading
1. Not a step
```
"""

INDEX = "---\ntemplate: home.html\n---\n\n## Start here\n"


def _clone(tmp_path: Path) -> Path:
    guides = tmp_path / "docs" / "training"
    guides.mkdir(parents=True)
    (guides / "14-elections.md").write_text(ELECTIONS, "utf-8")
    (guides / "03-scheduling.md").write_text(SCHEDULING, "utf-8")
    (guides / "21-october-2026-release-changes.md").write_text(SCHEDULING, "utf-8")
    (guides / "README.md").write_text("# Training\n", "utf-8")
    (tmp_path / "docs" / "UPGRADING.md").write_text("# Upgrading\n", "utf-8")
    content = tmp_path / "docs-site" / "content"
    content.mkdir(parents=True)
    (content / "index.md").write_text(INDEX, "utf-8")
    return tmp_path / "docs-site"


def test_each_section_with_steps_gets_a_page(tmp_path: Path) -> None:
    docs_site = _clone(tmp_path)
    assert arrange(docs_site)
    tasks = docs_site / "content" / "tasks"
    assert sorted(p.relative_to(tasks).as_posix() for p in tasks.rglob("*.*")) == [
        "elections/cast-your-vote-in-the-app.md",
        "elections/index.md",
        "elections/vote-from-the-ballot-email.md",
        "getting-started/index.md",
        "search.json",
        "shifts/index.md",
        "shifts/swap-a-shift.md",
    ]


def test_a_task_page_has_the_video_then_the_steps(tmp_path: Path) -> None:
    docs_site = _clone(tmp_path)
    arrange(docs_site)
    page = (docs_site / "content/tasks/elections/cast-your-vote-in-the-app.md").read_text("utf-8")
    # The video belongs to the section around this one.
    order = [
        "[Help](../../index.md) / [Elections](index.md)",
        "# Cast your vote in the app",
        "One ballot for every item.",
        "!youtube rRIihPM2NQA The Voting Experience",
        '<div class="lb-steps" markdown>',
        "1. Open **Elections**",
        "3. Save it.",
        "## Related",
        "[Vote from the ballot email](vote-from-the-ballot-email.md)",
    ]
    places = [page.index(text) for text in order]
    assert places == sorted(places)
    assert "<!--" not in page
    # The picture between two steps stays between them.
    assert page.index("2. Select") < page.index("![The receipt]") < page.index("3. Save it.")
    # Dates of changes are for the full guide.
    assert "**Cast Ballot**; it then shows a receipt." in page


def test_links_on_a_task_page(tmp_path: Path) -> None:
    docs_site = _clone(tmp_path)
    arrange(docs_site)
    folder = docs_site / "content" / "tasks" / "elections"
    page = (folder / "cast-your-vote-in-the-app.md").read_text("utf-8")
    guides = "../../../../docs/training"
    assert f"[Tie Handling]({guides}/14-elections.md#tie-handling)" in page
    assert "[by email](vote-from-the-ballot-email.md)" in page
    assert "`[code](#in-the-app)`" in page  # an example, not a link
    assert f"![The receipt]({guides}/images/14-27-vote-receipt.png)" in page
    assert "[Swap a shift](../shifts/swap-a-shift.md)" in page
    assert f"[glossary]({guides}/GLOSSARY.md#ballot)" in page
    assert "[upgrade notes](../../../../docs/UPGRADING.md)" in page
    assert f"[Read this in the full guide]({guides}/14-elections.md#in-the-app)" in page

    email = (folder / "vote-from-the-ballot-email.md").read_text("utf-8")
    assert "## If something goes wrong { #what-if- }" in email
    assert "[the app](cast-your-vote-in-the-app.md)" in email
    assert "14-elections.md#from-the-ballot-email-2026-11-13)" in email


def test_the_guide_stays_and_leads_to_its_tasks(tmp_path: Path) -> None:
    docs_site = _clone(tmp_path)
    arrange(docs_site)
    guide = (tmp_path / "docs/training/14-elections.md").read_text("utf-8")
    assert "[Elections tasks](../../docs-site/content/tasks/elections/index.md)" in guide
    # Found once in the search: on the task page.
    assert "### In the App { data-search-exclude }\n" in guide
    assert "\n## Tie Handling\n" in guide
    kept = [line for line in guide.splitlines() if "For one job at a time" not in line]
    text = "\n".join(kept).replace(" { data-search-exclude }", "")
    # A date leaves the heading and stays in its address.
    assert "### From the Ballot Email { #from-the-ballot-email-2026-11-13 data-" in guide
    text = text.replace(
        "Email { #from-the-ballot-email-2026-11-13 data-search-exclude }", "Email _(2026-11-13)_"
    )
    assert text.replace("\n\n{ .lb-guide-note }", "").split() == ELECTIONS.split()
    release_notes = tmp_path / "docs/training/21-october-2026-release-changes.md"
    # One of the project's own records: out of the search, and not cut up.
    assert release_notes.read_text("utf-8").endswith(f"---\n\n{SCHEDULING}")


def test_the_help_home_page_and_search(tmp_path: Path) -> None:
    docs_site = _clone(tmp_path)
    arrange(docs_site)
    home = (docs_site / "content" / "index.md").read_text("utf-8")
    assert "template: home.html" in home
    assert "[Swap a shift](tasks/shifts/swap-a-shift.md)" in home
    assert "[Upgrade your server](../../docs/UPGRADING.md)" in home
    # Pages and tasks the repository does not have are left out.
    assert "Installation.md" not in home and "Sign in for the first time" not in home
    assert "[Elections](tasks/elections/index.md) <span>2 tasks</span>" in home

    entries = json.loads((docs_site / "content/tasks/search.json").read_text("utf-8"))
    swap = next(e for e in entries if e["t"] == "Swap a shift")
    assert swap["u"] == "tasks/shifts/swap-a-shift/"
    assert swap["s"] == 2 and swap["c"] == 1 and "v" not in swap
    assert "trade" in swap["k"].split()
    vote = next(e for e in entries if e["t"] == "Cast your vote in the app")
    assert vote["s"] == 3 and vote["v"] == 1
    assert "docs/UPGRADING/" in [e["u"] for e in entries]


def test_long_notes_are_folded_and_a_table_in_the_steps_is_not(tmp_path: Path) -> None:
    docs_site = _clone(tmp_path)
    long = "word " * 200
    (tmp_path / "docs/training/03-scheduling.md").write_text(
        f"# Shifts\n\n## Standing shifts\n\n{long}\n\nGo to **Shifts**, then:\n\n"
        "1. Choose a type (see the table below).\n2. Save.\n\n"
        f"| Type | Meaning |\n| --- | --- |\n| A | B |\n\n{long}\n",
        "utf-8",
    )
    arrange(docs_site)
    page = (docs_site / "content/tasks/shifts/set-up-a-standing-shift.md").read_text("utf-8")
    order = [
        "<summary>Before you start</summary>",
        "</details>",
        "Go to **Shifts**, then:",
        "1. Choose a type",
        "| Type | Meaning |",
        "<summary>More details</summary>",
    ]
    places = [page.index(text) for text in order]
    assert places == sorted(places)


def test_every_list_of_steps_is_in_sight(tmp_path: Path) -> None:
    docs_site = _clone(tmp_path)
    long = "word " * 200
    parts = [
        "# Training",
        "## Asking to Be Excused from a Training Session _(2026-11-11)_",
        "A member can ask.",
        "**Turning it on**:",
        "1. Tick it: see **Limits** below.\n2. Save it.",
        "**Asking**:",
        "1. Open the session.\n2. Send the request (next section).",
        long,
        "Fill in the file:",
        "| Column | Holds |\n| --- | --- |\n| A | B |",
        "1. Open the request.\n2. Approve it.",
        "## Afterwards",
        "Nothing to do.",
    ]
    guide = tmp_path / "docs/training/02-training.md"
    guide.write_text("\n\n".join(parts) + "\n", "utf-8")
    arrange(docs_site)
    page = (docs_site / "content/tasks/training/ask-to-be-excused-from-training.md").read_text(
        "utf-8"
    )
    # The member's own steps first, and only the long note is folded.
    order = [
        "A member can ask.",
        "**Asking**:",
        "1. Open the session.",
        "<summary>More details</summary>",
        "</details>",
        "Fill in the file:",
        "| Column | Holds |",
        "1. Open the request.",
        "**Turning it on**:",
        '1. Tick it: see **Limits** (under "More details" above).',
    ]
    places = [page.index(text) for text in order]
    assert places == sorted(places)
    assert page.count("<details") == 1
    assert "([next section](../../../../docs/training/02-training.md#afterwards))" in page


def test_without_guides_nothing_changes(tmp_path: Path) -> None:
    content = tmp_path / "docs-site" / "content"
    content.mkdir(parents=True)
    (content / "index.md").write_text(INDEX)
    assert not arrange(tmp_path / "docs-site")
    guides = tmp_path / "docs" / "training"
    guides.mkdir(parents=True)
    (guides / "01-notes.md").write_text("No heading.\n\n1. One\n2. Two\n")
    (guides / "02-more.md").write_text("# More\n\n## Words\n\nNo steps.\n")
    assert not arrange(tmp_path / "docs-site")
    assert (content / "index.md").read_text() == INDEX
    assert not (content / "tasks").exists()


def test_apply_overlay_writes_the_task_pages(tmp_path: Path) -> None:
    docs_site = _clone(tmp_path)
    (docs_site / "mkdocs.yml").write_text("site_name: The Logbook Docs\n")
    apply_overlay(docs_site, overlay_files(get_settings()))
    assert (docs_site / "content/tasks/shifts/swap-a-shift.md").is_file()


@pytest.mark.parametrize(
    ("heading", "anchor"),
    [
        ("What if …?", "what-if-"),
        ("Voter Eligibility & Overrides", "voter-eligibility--overrides"),
        ("Voter Rules by Member Type _(2026-11-13)_", "voter-rules-by-member-type-2026-11-13"),
        ("Using `snake_case` names", "using-snake_case-names"),
        ("Seven `default_*` Settings", "seven-default_-settings"),
        (r"MODULE\_\*\_ENABLED Flags", "module__enabled-flags"),
        (r"Fallback (LB-API-\<status\>)", "fallback-lb-api-"),
    ],
)
def test_anchors_match_the_build(heading: str, anchor: str) -> None:
    assert slugify(heading) == anchor


def test_titles_from_headings() -> None:
    prose = "a fiscal year begins in July; send it to QuickBooks"
    assert title_from_heading("Creating a Fiscal Year _(2026-11-04)_", prose) == (
        "Create a fiscal year"
    )
    assert title_from_heading("Sending to QuickBooks and Slack", prose) == (
        "Send to QuickBooks and Slack"
    )


def test_blocks_and_steps() -> None:
    parts = blocks("Intro\n\n1. One\n\n   more\n\n2. Two\n\n```\na\n\nb\n```\n\nEnd")
    assert parts == ["Intro", "1. One\n\n   more", "2. Two", "```\na\n\nb\n```", "End"]
    assert first_steps(parts) == (1, 3, 2)
    assert first_steps(["No list", "2. Not the start"]) == (0, 0, 0)
    # A second list begins again at 1.
    assert first_steps(["1. A\n2. B", "Or:", "1. C\n2. D"]) == (0, 1, 2)


def test_a_repeated_heading_gets_a_numbered_anchor() -> None:
    guide = parse_guide("x", "# X\n\n## Setup\n\n## Setup\n")
    assert guide is not None
    assert [s.anchor for s in guide.sections] == ["setup", "setup-1"]


def test_named_sections_are_in_known_guides() -> None:
    keys = {*TITLES, *MAIN_STEPS, *NOT_TASKS, *ALSO_TASKS, *ALSO_FIND, *(key for _, key in COMMON)}
    assert {key.partition("#")[0] for key in keys} <= set(GUIDES)
    assert not NOT_TASKS & {*TITLES, *ALSO_TASKS}
    folders = [slug for slug, _, _ in GUIDES.values()]
    assert len(folders) == len(set(folders))


def test_a_short_in_a_section_is_a_vertical_player() -> None:
    text = "> **Short:** [RSVP in 30 Seconds](https://www.youtube.com/shorts/_zK4iIi1I0Y)\n\n1. Go."
    body, videos = _take_videos(text)
    assert body == "1. Go."
    assert [video.line for video in videos] == ["!youtube-short _zK4iIi1I0Y RSVP in 30 Seconds"]


def test_a_short_follows_the_steps_and_a_guide_video_leads(tmp_path: Path) -> None:
    docs_site = _clone(tmp_path)
    guide = docs_site.parent / "docs" / "training" / "14-elections.md"
    text = guide.read_text("utf-8")
    line = "> **Video:** [The Voting Experience](https://www.youtube.com/watch?v=rRIihPM2NQA)"
    assert line in text
    short = "> **Short:** [RSVP in 30 Seconds](https://www.youtube.com/shorts/_zK4iIi1I0Y)"
    guide.write_text(text.replace(line, f"{short}\n\n{line}"), "utf-8")
    arrange(docs_site)
    page = (docs_site / "content/tasks/elections/cast-your-vote-in-the-app.md").read_text("utf-8")
    assert (
        page.index("!youtube rRIihPM2NQA")
        < page.index('<div class="lb-steps" markdown>')
        < page.index("!youtube-short _zK4iIi1I0Y")
    )
