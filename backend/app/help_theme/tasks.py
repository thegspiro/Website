"""Give each task in The Logbook's training guides a short page of its own.

A training guide is one long page for a whole module; the scheduling guide
alone is over 50,000 words. split_tasks() reads the guides in the build's
clone, before MkDocs runs, and writes:

- tasks/<guide>/<task>.md: a page for every section with numbered steps. The
  section's video, if one is published, comes first, then the steps and their
  pictures. Longer notes are folded away, and "What if" sections follow.
- tasks/<guide>/index.md: the guide's tasks, in the guide's own order.
- index.md: the help home page's common tasks and guides.
- tasks/search.json: what the search box on the help home page looks in
  (static/js/help-tasks.js).

The text is the guides' own, so it needs no upkeep here; task_titles.py holds
better names for some sections. The guides stay as they are, at the same
addresses, with a line at the top that leads to their tasks. A section that
has a task page is left out of the help pages' search on the guide itself, so
the same text is not found twice.

Links are checked by the build, which fails on one that goes nowhere. So a
link to a section is only pointed at a task page whose anchor is written out
there; every other link still opens the guide it came from.
"""

from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path

from app.help_theme.task_titles import (
    ALSO_FIND,
    ALSO_TASKS,
    COMMON,
    COMMON_PAGES,
    DEFAULT_ICON,
    GUIDES,
    MAIN_STEPS,
    NOT_TASKS,
    PAGES,
    TITLES,
)

GUIDES_DIR = "docs/training"
TASKS_DIR = "tasks"
SEARCH_FILE = "search.json"
# Lists of what changed in a release, not of things to do.
_RELEASE_NOTES_RE = re.compile(r"-release-changes$")
# Sections whose numbered lists are contents, exercises or a worked example.
_NOT_TASK_PARENT_RE = re.compile(
    r"^(table of contents|lesson at a glance|check your understanding|realistic example"
    r"|worked example|walkthrough)",
    re.IGNORECASE,
)
_WHAT_IF_RE = re.compile(r"what if\b", re.IGNORECASE)

MIN_STEPS = 2
# Text before or after the steps is folded away past this many words.
FOLD_WORDS = 90
LEAD_WORDS = 60
LAST_WORDS = 45
# Sub-sections go on the page up to this many words; the guide has the rest.
CHILD_WORDS = 600
RELATED = 4
SEARCH_WORDS = 40

_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(\S.*?)\s*$")
_DATE_RE = re.compile(r"\s*_\([^()]*\d[^()]*\)_\s*$")
_ISO_DATE = r"_\(\d{4}-\d{2}-\d{2}\)_"
_INLINE_DATE_RE = re.compile(
    rf"(?m)\s*{_ISO_DATE}(?=[;,.:)])|^([ \t]*){_ISO_DATE}[ \t]*|[ \t]*{_ISO_DATE}"
)
# Not "your next section save", which is about the app.
_NEXT_SECTION_RE = re.compile(r"(?<=\()next section(?=\))|(?<=[Ss]ee )the next section\b")
_BELOW_RE = re.compile(r"\*\*\s+below\b")
_STEP_RE = re.compile(r"^(\d+)\.\s+\S")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_IMAGE_RE = re.compile(r"^!\[")
_VIDEO_RE = re.compile(
    r"^>\s*\*\*Video:\*\*\s*\[([^\]]+)\]\(https://(?:www\.)?(?:youtube\.com/(?:watch\?v=|(shorts)/)"
    r"|youtu\.be/)([A-Za-z0-9_-]{11})[^)]*\)\s*$"
)
_INLINE_CODE_RE = re.compile(r"(`+)(?:.+?)\1", re.DOTALL)
_LINK_RE = re.compile(r"(!?\[(?:[^\[\]]|\[[^\[\]]*\])*\]\()([^()\s]+)((?:\s+\"[^\"]*\")?\))")
_SCHEME_RE = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|/)")
_MARKUP_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")

_VERBS = {
    "Adding": "Add", "Adopting": "Adopt", "Advancing": "Advance", "Anonymizing": "Anonymize",
    "Answering": "Answer", "Applying": "Apply", "Asking": "Ask", "Assigning": "Assign",
    "Auditing": "Audit", "Authorizing": "Authorize", "Booking": "Book", "Browsing": "Browse",
    "Building": "Build", "Cancelling": "Cancel", "Casting": "Cast", "Changing": "Change",
    "Charging": "Charge", "Checking": "Check", "Choosing": "Choose", "Claiming": "Claim",
    "Closing": "Close", "Completing": "Complete", "Confirming": "Confirm",
    "Connecting": "Connect", "Converting": "Convert", "Correcting": "Correct",
    "Covering": "Cover", "Creating": "Create", "Crediting": "Credit", "Deciding": "Decide",
    "Deleting": "Delete", "Downloading": "Download", "Editing": "Edit", "Enabling": "Turn on",
    "Enrolling": "Enroll", "Entering": "Enter", "Exporting": "Export", "Filing": "File",
    "Finalizing": "Finalize", "Fixing": "Fix", "Generating": "Generate", "Handing": "Hand",
    "Importing": "Import", "Installing": "Install", "Issuing": "Issue", "Linking": "Link",
    "Logging": "Log", "Making": "Make", "Managing": "Manage", "Marking": "Mark",
    "Measuring": "Measure", "Moving": "Move", "Naming": "Name", "Nesting": "Nest",
    "Nominating": "Nominate", "Opening": "Open", "Paying": "Pay", "Picking": "Pick",
    "Placing": "Place", "Posting": "Post", "Postponing": "Postpone", "Printing": "Print",
    "Publishing": "Publish", "Putting": "Put", "Raising": "Raise", "Reading": "Read",
    "Recalling": "Recall", "Receiving": "Receive", "Recording": "Record",
    "Removing": "Remove", "Requesting": "Request", "Reversing": "Reverse",
    "Reviewing": "Review", "Running": "Run", "Saving": "Save", "Scanning": "Scan",
    "Scheduling": "Schedule", "Sending": "Send", "Setting": "Set", "Showing": "Show",
    "Signing": "Sign", "Submitting": "Submit", "Subscribing": "Subscribe", "Tagging": "Tag",
    "Telling": "Tell", "Tracking": "Track", "Turning": "Turn", "Undoing": "Undo",
    "Updating": "Update", "Uploading": "Upload", "Using": "Use", "Voiding": "Void",
    "Waiving": "Waive", "Working": "Work", "Writing": "Write",
}  # fmt: skip


@dataclass(frozen=True)
class Video:
    youtube_id: str
    title: str
    short: bool

    @property
    def line(self) -> str:
        return f"!youtube{'-short' if self.short else ''} {self.youtube_id} {self.title}"


@dataclass
class Section:
    level: int
    heading: str
    anchor: str
    start: int  # the heading's line in the guide
    body: str
    videos: list[Video]
    parent: Section | None = None
    children: list[Section] = field(default_factory=list)

    @property
    def steps(self) -> int:
        return first_steps(blocks(self.body))[2]

    @property
    def words(self) -> int:
        return len(self.body.split())


@dataclass
class Task:
    guide: Guide
    section: Section
    title: str
    slug: str
    # Sections on this page, the task's own first.
    sections: list[Section]

    @property
    def path(self) -> str:
        return f"{TASKS_DIR}/{self.guide.slug}/{self.slug}.md"

    @property
    def videos(self) -> list[Video]:
        """The section's videos, or else those of the sections around it."""
        found = list(dict.fromkeys(v for s in self.sections for v in s.videos))
        above = self.section.parent
        while not found and above is not None:
            found, above = list(above.videos), above.parent
        return found


@dataclass
class Guide:
    stem: str
    slug: str
    name: str
    icon: str
    lines: list[str]
    sections: list[Section]
    tasks: list[Task] = field(default_factory=list)

    @property
    def source(self) -> str:
        return f"{GUIDES_DIR}/{self.stem}.md"


def plain(text: str) -> str:
    """A line of Markdown without its markup."""
    text = _MARKUP_LINK_RE.sub(r"\1", text)
    return " ".join(re.sub(r"[*`]|(?<!\w)_|_(?!\w)", "", text).split())


def slugify(text: str) -> str:
    """A heading's anchor, as GitHub and the help build write it."""
    return re.sub(r"[^\w\- ]", "", plain(text).lower()).replace(" ", "-")


def _undated(text: str) -> str:
    """The text without the dates the guides put on what changed. A paragraph
    that speaks of "this date" keeps its own."""
    parts = re.split(r"(\n\s*\n)", text)
    return "".join(
        part if re.search(r"\b(?:this|that) date\b", part) else _INLINE_DATE_RE.sub(r"\1", part)
        for part in parts
    )


def _tidy_slug(text: str) -> str:
    """slugify() without the doubled dashes a dropped symbol leaves."""
    return re.sub(r"-{2,}", "-", slugify(text)).strip("-")


def _escape(text: str) -> str:
    """Plain text as Markdown that shows exactly that text."""
    return re.sub(r"[^\w\s,.'’?-]", lambda m: f"&#{ord(m.group())};", text)


def title_from_heading(heading: str, prose: str) -> str:
    """ "Creating a Fiscal Year _(2026-11-04)_" -> "Create a fiscal year".

    A word goes to lower case only where the guide's own text writes it that
    way, so names such as QuickBooks and Slack are left alone.
    """
    words = plain(_DATE_RE.sub("", heading)).split()
    if not words:
        return ""
    words[0] = _VERBS.get(words[0], words[0])
    for n, word in enumerate(words[1:], start=1):
        bare = word.strip("()?,.:'\"")
        if re.fullmatch(r"[A-Z][a-z'’]+(?:-[A-Z]?[a-z]+)*", bare) and re.search(
            rf"\b{re.escape(bare.lower())}\b", prose
        ):
            words[n] = word.replace(bare, bare.lower())
    return " ".join(words)


def blocks(text: str) -> list[str]:
    """The text's blocks: parts set apart by blank lines, keeping a fenced
    example, and a list item's indented parts, whole."""
    out: list[list[str]] = [[]]
    fence = ""
    for line in text.splitlines():
        mark = _FENCE_RE.match(line)
        if fence:
            if mark and mark.group(1).startswith(fence):
                fence = ""
        elif mark:
            fence = mark.group(1)
        if not line.strip() and not fence:
            out.append([])
        elif line.startswith((" ", "\t")) and not out[-1] and len(out) > 1 and out[-2]:
            out.pop()
            out[-1] += ["", line]
        else:
            out[-1].append(line)
        # Blank lines in a row are one gap.
        if len(out) > 1 and not out[-1] and not out[-2]:
            out.pop()
    return ["\n".join(block) for block in out if block]


def _step_numbers(block: str) -> list[int]:
    return [int(m.group(1)) for line in block.splitlines() if (m := _STEP_RE.match(line))]


def first_steps(parts: list[str]) -> tuple[int, int, int]:
    """Where the first list of steps is: (first block, block after the last,
    number of steps). Pictures and notes between two steps are part of it, and
    so are pictures straight after the last."""
    start = next(
        (
            n
            for n, part in enumerate(parts)
            if _step_numbers(part)[:1] == [1] and _STEP_RE.match(part)
        ),
        None,
    )
    if start is None:
        return 0, 0, 0
    count, end = 0, start
    for n in range(start, len(parts)):
        numbers = _step_numbers(parts[n]) if _STEP_RE.match(parts[n]) else []
        if numbers and n > start and numbers[0] != count + 1:
            break
        if numbers:
            count, end = count + len(numbers), n + 1
    while end < len(parts) and _IMAGE_RE.match(parts[end]):
        end += 1
    return start, end, count


def _take_videos(text: str) -> tuple[str, list[Video]]:
    kept, videos = [], []
    for line in _COMMENT_RE.sub("", text).splitlines():
        match = _VIDEO_RE.match(line)
        if match:
            videos.append(Video(match.group(3), plain(match.group(1)), bool(match.group(2))))
        else:
            kept.append(line)
    return "\n".join(kept).strip("\n"), videos


def parse_guide(stem: str, text: str) -> Guide | None:
    """A guide's sections, or None if it does not begin with its name."""
    lines = text.splitlines()
    heads: list[tuple[int, int, str]] = []
    fence, comment = "", False
    for n, line in enumerate(lines):
        mark = _FENCE_RE.match(line)
        if fence:
            if mark and mark.group(1).startswith(fence):
                fence = ""
            continue
        if comment or line.lstrip().startswith("<!--"):
            comment = "-->" not in line
            continue
        if mark:
            fence = mark.group(1)
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            heads.append((n, len(heading.group(1)), heading.group(2)))
    if not heads or heads[0][1] != 1:
        return None

    sections: list[Section] = []
    open_: list[Section] = []
    taken: set[str] = set()
    for i, (n, level, heading) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(lines)
        base = anchor = slugify(heading)
        number = 0
        while anchor in taken or not anchor:
            number += 1
            anchor = f"{base}-{number}"
        taken.add(anchor)
        body, videos = _take_videos("\n".join(lines[n + 1 : end]))
        body = re.sub(r"\n+(?:---|\*\*\*)\s*$", "", body).strip("\n")
        section = Section(level, heading, anchor, n, body, videos)
        while open_ and open_[-1].level >= level:
            open_.pop()
        if open_ and open_[-1].level > 1:
            section.parent = open_[-1]
            open_[-1].children.append(section)
        open_.append(section)
        sections.append(section)

    slug, name, icon = GUIDES.get(
        stem,
        (_tidy_slug(re.sub(r"^\d+-", "", stem)) or stem, plain(heads[0][2]), DEFAULT_ICON),
    )
    return Guide(stem, slug, name, icon, lines, sections[1:])


def _above(section: Section) -> list[Section]:
    out = []
    while section.parent is not None:
        section = section.parent
        out.append(section)
    return out


def _key(guide: Guide, section: Section) -> str:
    return f"{guide.stem}#{_tidy_slug(_DATE_RE.sub('', section.heading))}"


def find_tasks(guide: Guide) -> None:
    """Fill in guide.tasks: every section with steps of its own to follow, and
    the few in ALSO_TASKS."""

    def is_task(section: Section) -> bool:
        return (
            (section.steps >= MIN_STEPS or _key(guide, section) in ALSO_TASKS)
            and _key(guide, section) not in NOT_TASKS
            and not any(
                _NOT_TASK_PARENT_RE.match(plain(s.heading)) or _WHAT_IF_RE.match(plain(s.heading))
                for s in [section, *_above(section)]
            )
        )

    def with_children(section: Section) -> list[Section]:
        """The sub-sections that go on the same page."""
        found, room = [], CHILD_WORDS
        for child in section.children:
            if child.anchor in chosen:
                continue
            if _WHAT_IF_RE.match(plain(child.heading)):
                found.append(child)
            elif child.words <= room and not child.children:
                found.append(child)
                room -= child.words
        return found

    chosen = {s.anchor for s in guide.sections if is_task(s)}
    prose = "\n".join(s.body for s in guide.sections)
    slugs = {"index"}
    named: set[str] = set()
    for section in guide.sections:
        if section.anchor not in chosen:
            continue
        key = _key(guide, section)
        title = TITLES.get(key) if key not in named else None
        named.add(key)
        title = title or title_from_heading(section.heading, prose)
        base = slug = _tidy_slug(title) or section.anchor
        number = 1
        while slug in slugs:
            number += 1
            slug = f"{base}-{number}"
        slugs.add(slug)
        guide.tasks.append(Task(guide, section, title, slug, [section, *with_children(section)]))


class Links:
    """Points the links in a guide's text at the right place from a task page."""

    def __init__(self, guides: list[Guide]):
        self.guides = {guide.source: guide for guide in guides}
        # (guide file, anchor) -> the task page that shows the section.
        self.places = {
            (guide.source, section.anchor): (task, section is not task.section)
            for guide in guides
            for task in guide.tasks
            for section in task.sections
        }

    def target(self, task: Task, target: str) -> str:
        if _SCHEME_RE.match(target):
            return target
        path, mark, anchor = target.partition("#")
        source = task.guide.source
        if path:
            source = posixpath.normpath(posixpath.join(GUIDES_DIR, path))
        place = self.places.get((source, anchor)) if anchor else None
        if place:
            other, inner = place
            suffix = f"#{anchor}" if inner else ""
            if other is task:
                return suffix or f"{task.slug}.md"
            return posixpath.relpath(other.path, posixpath.dirname(task.path)) + suffix
        # The page stands for docs-site/content/tasks/<guide>/<task>.md, and
        # the build's own hook turns repository paths into the site's.
        up = posixpath.relpath(source, f"docs-site/content/{posixpath.dirname(task.path)}")
        return up + ("/" if path.endswith("/") else "") + mark + anchor

    def next_section(self, task: Task, section: Section, text: str) -> str:
        """ "The next section" means nothing on a page of its own: link it."""
        sections = task.guide.sections
        place = sections.index(section) + 1
        if place == len(sections):
            return text
        target = self.target(task, f"#{sections[place].anchor}")
        return _NEXT_SECTION_RE.sub(lambda m: f"[{m.group(0)}]({target})", text)

    def text(self, task: Task, text: str) -> str:
        """Every link in the text, leaving examples in code alone."""

        def prose(part: str) -> str:
            code = [m.span() for m in _INLINE_CODE_RE.finditer(part)]

            def replace(match: re.Match[str]) -> str:
                if any(start < match.start() < end for start, end in code):
                    return match.group(0)
                before, target, after = match.groups()
                return before + self.target(task, target) + after

            return _LINK_RE.sub(replace, part)

        out: list[str] = []
        run: list[str] = []
        fence = ""
        for line in text.splitlines():
            mark = re.match(r"^\s*(`{3,}|~{3,})", line)
            if not fence and not mark:
                run.append(line)
                continue
            if run:
                out.append(prose("\n".join(run)))
                run = []
            out.append(line)
            if not fence:
                fence = mark.group(1) if mark else ""
            elif mark and mark.group(1).startswith(fence):
                fence = ""
        if run:
            out.append(prose("\n".join(run)))
        return "\n".join(out)


_HIDE = "---\nhide:\n  - navigation\n  - toc\n---"


def _words(parts: list[str]) -> int:
    return sum(len(part.split()) for part in parts)


def _fold(summary: str, parts: list[str]) -> list[str]:
    if not parts:
        return []
    if _words(parts) <= FOLD_WORDS:
        return parts
    return [
        '<details class="lb-more" markdown>',
        f"<summary>{summary}</summary>",
        *parts,
        "</details>",
    ]


def _with_steps(parts: list[str]) -> list[str]:
    """The blocks, with each list of steps marked for the page's style."""
    out: list[str] = []
    while parts:
        start, end, count = first_steps(parts)
        if count < MIN_STEPS:
            return out + parts
        out += parts[:start]
        out += ['<div class="lb-steps" markdown>', *parts[start:end], "</div>"]
        parts = parts[end:]
    return out


def _intro_size(parts: list[str]) -> int:
    """How many of the last blocks lead into the list after them: a line such
    as "**Asking**:", or a table and the paragraph above it."""
    last = parts[-1:]
    if last and last[0].startswith("|"):
        above = parts[-2:-1]
        return 2 if above and not above[0].startswith(("|", "<", "!", "- ")) else 1
    if not last or last[0].startswith(("|", "<", "!", "- ")):
        return 0
    return int(_words(last) <= LAST_WORDS or last[0].rstrip("*").endswith(":"))


def _more(parts: list[str]) -> list[str]:
    """What follows the main steps. Any further steps stay in sight, with the
    line that leads into them; the notes between are folded when long."""
    out: list[str] = []
    while True:
        start, end, count = first_steps(parts)
        if count < MIN_STEPS:
            return out + _fold("More details", parts)
        intro = start - _intro_size(parts[:start])
        out += _fold("More details", parts[:intro])
        out += [*parts[intro:start], '<div class="lb-steps" markdown>', *parts[start:end], "</div>"]
        parts = parts[end:]


def _lead_with(parts: list[str], number: int) -> list[str]:
    """The blocks with the given list of steps moved to the front, after the
    first paragraph. The lists that came before it go to the end."""
    places, at = [], 0
    while True:
        start, end, count = first_steps(parts[at:])
        if count < MIN_STEPS:
            break
        places.append(at + start - _intro_size(parts[at : at + start]))
        at += end
    if not 1 < number <= len(places) or not places[0]:
        return parts
    first, main = places[0], places[number - 1]
    # What was below the moved steps is now above them, folded away.
    moved = [_BELOW_RE.sub('** (under "More details" above)', part) for part in parts[first:main]]
    return parts[:first] + parts[main:] + moved


def related(task: Task) -> list[Task]:
    """Tasks inside this one, then those beside it, then the guide's nearest."""
    tasks = task.guide.tasks
    inside = [t for t in tasks if task.section in _above(t.section)]
    beside = [t for t in tasks if t.section.parent is task.section.parent and t is not task]
    place = tasks.index(task)

    def near(found: list[Task]) -> list[Task]:
        return sorted(found, key=lambda t: (tasks.index(t) < place, abs(tasks.index(t) - place)))

    others = [t for t in tasks if t is not task]
    return list({t.slug: t for t in inside + near(beside) + near(others)}.values())[:RELATED]


def task_page(task: Task, links: Links) -> str:
    guide, section = task.guide, task.section
    body = links.next_section(task, section, links.text(task, _undated(section.body)))
    parts = _lead_with(blocks(body), MAIN_STEPS.get(_key(guide, section), 1))
    start, end, _ = first_steps(parts)
    if not end:
        start = end = 1  # no list: the first paragraph says what to do
    intro, steps, rest = parts[:start], parts[start:end], parts[end:]
    videos = task.videos

    out = [
        _HIDE,
        '<p class="lb-crumbs" markdown>[Help](../../index.md) / '
        f"[{_escape(guide.name)}](index.md)</p>",
        f"# {_escape(task.title)}",
        '<div class="lb-task" markdown>',
    ]
    # A short first paragraph says what the task is for, so it always shows.
    lead = intro[:1] if not steps or _words(intro[:1]) <= LEAD_WORDS else []
    out += lead
    if videos:
        out.append(videos[0].line)
    # So does a short line just before the steps, which often says where to go.
    before = intro[len(lead) :]
    last = before[-1:] if _words(before[-1:]) <= LAST_WORDS else []
    out += _fold("Before you start", _with_steps(before[: len(before) - len(last)]))
    out += last
    if steps:
        out += ['<div class="lb-steps" markdown>', *steps, "</div>"]

    # "See the table below" in a step needs the table in sight.
    table = next((n for n, part in enumerate(rest) if part.startswith("|")), -1) + 1
    shown = len(rest) if not steps else table if "below" in " ".join(steps) else 0
    out += rest[:shown]
    more = rest[shown:]
    what_ifs: list[str] = []
    for child in task.sections[1:]:
        body = blocks(links.next_section(task, child, links.text(task, _undated(child.body))))
        if _WHAT_IF_RE.match(plain(child.heading)):
            what_ifs += [f"## If something goes wrong {{ #{child.anchor} }}", *body]
        else:
            name = _DATE_RE.sub("", links.text(task, child.heading))
            more += [f"## {name} {{ #{child.anchor} }}", *body]
    out += _more(more)
    out += what_ifs
    out += [video.line for video in videos[1:]]

    out.append("## Related")
    out.append(
        '<div class="lb-links" markdown>\n\n'
        + "\n".join(
            [f"- [{_escape(t.title)}]({t.slug}.md)" for t in related(task)]
            + [
                f"- [Read this in the full guide]({links_up(task.path)}{guide.source}"
                f"#{section.anchor})"
            ]
        )
        + "\n\n</div>"
    )
    out.append("</div>")
    return "\n\n".join(out) + "\n"


def links_up(page: str) -> str:
    """From a page under docs-site/content/ to the top of the repository."""
    return "../" * (2 + page.count("/"))


def guide_index(guide: Guide) -> str:
    """The guide's tasks, under the headings they have in the guide."""
    groups: dict[str, list[Task]] = {}
    for task in guide.tasks:
        top = (_above(task.section) or [task.section])[-1]
        groups.setdefault(top.anchor if _above(task.section) else "", []).append(task)
    names = {s.anchor: plain(_DATE_RE.sub("", s.heading)) for s in guide.sections}
    out = [
        _HIDE,
        '<p class="lb-crumbs" markdown>[Help](../../index.md)</p>',
        f"# {_escape(guide.name)}",
    ]
    # A group of one says nothing its task does not.
    single = [t for g, tasks in groups.items() if not g or len(tasks) == 1 for t in tasks]
    single.sort(key=guide.tasks.index)
    for anchor, tasks in ([("", single)] if single else []) + [
        (g, tasks) for g, tasks in groups.items() if g and len(tasks) > 1
    ]:
        if anchor:
            out.append(f"## {_escape(names[anchor])}")
        out.append(_list("lb-links", [_link(t, f"{t.slug}.md") for t in tasks]))
    up = links_up(f"{TASKS_DIR}/{guide.slug}/index.md")
    out.append(f"[Read the full {_escape(guide.name)} guide]({up}{guide.source})")
    return "\n\n".join(out) + "\n"


def _list(css: str, items: list[str]) -> str:
    return f'<div class="{css}" markdown>\n\n' + "\n".join(f"- {i}" for i in items) + "\n\n</div>"


def _link(task: Task, href: str) -> str:
    video = " <span>Video</span>" if task.videos else ""
    return f"[{_escape(task.title)}]({href}){video}"


def home_page(guides: list[Guide], pages: list[tuple[str, str, str, str]]) -> str:
    by_key = {_key(guide, task.section): task for guide in guides for task in guide.tasks}
    common = [
        f":{icon}: [{_escape(by_key[key].title)}]({by_key[key].path})"
        for icon, key in COMMON
        if key in by_key
    ]
    wanted = {page for _, page, _, _ in PAGES[:COMMON_PAGES]}
    common += [
        f":{icon}: [{_escape(title)}](../../{page})"
        for icon, page, title, _ in pages
        if page in wanted
    ]
    out = ["---\ntemplate: home.html\nhide:\n  - navigation\n  - toc\n  - footer\n---"]
    if common:
        out += ["## Common tasks", _list("lb-grid", common)]
    out += [
        "## Browse by subject",
        _list(
            "lb-grid",
            [
                f":{g.icon}: [{_escape(g.name)}]({TASKS_DIR}/{g.slug}/index.md)"
                f" <span>{len(g.tasks)} task{'' if len(g.tasks) == 1 else 's'}</span>"
                for g in guides
            ],
        ),
        "## More help",
        _list(
            "lb-grid",
            [
                ":material-play-circle: [Videos](videos.md)",
                f":{DEFAULT_ICON}: [Full training guides](../../docs/training/README.md)",
                ":material-server: [Setup and administration](../../wiki/Home.md)",
                ":material-bookshelf: [Reference](../../docs/README.md)",
            ],
        ),
    ]
    return "\n\n".join(out) + "\n"


def search_entries(guides: list[Guide], pages: list[tuple[str, str, str, str]]) -> list[dict]:
    """What the home page's search looks in: t title, u address under /help/,
    a subject, s steps, v has a video, c is a common task, k other words that find it."""
    entries = []
    common = {key for _, key in COMMON}
    for guide in guides:
        for task in guide.tasks:
            section = task.section
            key = _key(guide, section)
            text = " ".join(
                [ALSO_FIND.get(key, "")]
                + [
                    plain(_DATE_RE.sub("", s.heading))
                    for s in [section, *_above(section), *task.sections[1:]]
                ]
                + re.findall(r"\*\*([^*\n]+)\*\*", section.body)
                + [plain(section.body)[:300]]
            ).lower()
            known = set(re.findall(r"[a-z0-9]+", f"{task.title} {guide.name}".lower()))
            words = [w for w in re.findall(r"[a-z0-9]{3,}", text) if w not in known]
            entry: dict[str, str | int] = {
                "t": task.title,
                "u": task.path.removesuffix(".md") + "/",
                "a": guide.name,
                "s": section.steps,
                "k": " ".join(list(dict.fromkeys(words))[:SEARCH_WORDS]),
            }
            if task.videos:
                entry["v"] = 1
            if key in common:
                entry["c"] = 1
            entries.append(entry)
    for _, page, title, words in pages:
        entries.append({"t": title, "u": page.removesuffix(".md") + "/", "a": "Guide", "k": words})
    return entries


def mark_guide(guide: Guide) -> str:
    """The guide with a way to its tasks, and with the sections that have a
    task page left out of the search index."""
    lines = list(guide.lines)
    shown = {s.start for task in guide.tasks for s in task.sections}
    for n in shown:
        # A heading that already has attributes is left as it is.
        if not lines[n].rstrip().endswith("}"):
            lines[n] = f"{lines[n].rstrip()} {{ data-search-exclude }}"
    top = next(n for n, line in enumerate(lines) if _HEADING_RE.match(line))
    note = (
        f"For one job at a time, see the [{_escape(guide.name)} tasks]"
        f"(../../docs-site/content/{TASKS_DIR}/{guide.slug}/index.md).\n{{ .lb-guide-note }}"
    )
    lines[top + 1 : top + 1] = ["", note]
    return "\n".join(lines) + "\n"


def split_tasks(docs_site: Path) -> bool:
    """Write the task pages into the clone. False if there were none."""
    repo = docs_site.parent
    content = docs_site / "content"
    home = content / "index.md"
    if not home.is_file() or (content / TASKS_DIR).exists():
        return False
    guides = []
    for path in sorted((repo / GUIDES_DIR).glob("[0-9]*.md")):
        if _RELEASE_NOTES_RE.search(path.stem):
            continue
        guide = parse_guide(path.stem, path.read_text("utf-8"))
        if guide is None:
            continue
        find_tasks(guide)
        if guide.tasks:
            guides.append(guide)
    if not guides:
        return False

    links = Links(guides)
    pages = [page for page in PAGES if (repo / page[1]).is_file()]
    for guide in guides:
        folder = content / TASKS_DIR / guide.slug
        folder.mkdir(parents=True)
        (folder / "index.md").write_text(guide_index(guide), "utf-8")
        for task in guide.tasks:
            (folder / f"{task.slug}.md").write_text(task_page(task, links), "utf-8")
        (repo / guide.source).write_text(mark_guide(guide), "utf-8")
    entries = search_entries(guides, pages)
    (content / TASKS_DIR / SEARCH_FILE).write_text(
        json.dumps(entries, ensure_ascii=False, separators=(",", ":")), "utf-8"
    )
    home.write_text(home_page(guides, pages), "utf-8")
    return True
