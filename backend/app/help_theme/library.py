"""Present The Logbook's documents as one library in /help.

The guides, the wiki and the reference pages describe the same things in
different places. arrange() runs in the build's clone, before MkDocs, and
writes the pages that bring them together:

- a page for each subject (tasks/<subject>/, server/<subject>/): what to do,
  problems to fix, the guide's chapters, setup, developer pages and what
  changed lately. A long list of tasks continues on tasks/<subject>/all.
- a page for each menu: use/, server/, fix/ and developers/.
- a page for each problem and error code (see problems.py) and for each task
  (see tasks.py).
- index.md, the help home page, and tasks/search.json, which the search looks
  in first (static/js/help-find.js).

The documents themselves stay as they are at the same addresses. Three things
about them change: a date in a heading is left out (its anchor is kept, so
links to it still work), a section with a page of its own is left out of the
search, and so are the project's own records (subjects.RECORDS).

subjects.py says what goes where. A page it does not name is still listed, on
the Developers page, so a new document cannot be lost or break the build.
"""

from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from loguru import logger

from app.help_theme.problems import (
    CODES,
    FIX_DIR,
    OTHER,
    Problem,
    Prose,
    add_places,
    problem_page,
    read_problems,
    search_entry,
    title_of,
)
from app.help_theme.subjects import (
    DEVELOPERS,
    NEWS,
)
from app.help_theme.subjects import OTHER as OTHER_PAGES
from app.help_theme.subjects import (
    PAGE_NAMES,
    PROBLEM_PAGES,
    RECORDS,
    SERVER,
    SUBJECTS,
    USE,
    Subject,
)
from app.help_theme.task_titles import COMMON, COMMON_PAGES, PAGES
from app.help_theme.tasks import (
    TASKS_DIR,
    Guide,
    Links,
    Section,
    Task,
    _above,
    _escape,
    _key,
    _link,
    _list,
    headings,
    links_up,
    page_top,
    parse_guide,
    plain,
    read_guides,
    search_entries,
    slugify,
    task_list,
    undated_heading,
    write_tasks,
)

SEARCH_FILE = f"{TASKS_DIR}/search.json"
MENUS = {
    USE: ("Use the app", "What members and officers do in The Logbook, by subject."),
    SERVER: ("Run your server", "For whoever installs The Logbook and looks after it."),
    FIX_DIR: (
        "Fix a problem",
        "Describe it in your own words, paste the message from the screen, or type the code at "
        "the end of it.",
    ),
    "developers": ("Developers", "For anyone working on The Logbook's code or its data."),
}
# On a subject's page, before "All N ...".
TASKS_SHOWN = 10
PROBLEMS_SHOWN = 6
NEWS_SHOWN = 4
NEWS_FILES = 2
SEARCH_WORDS = 60
WORDS_A_MINUTE = 230
LONG_READ = 45  # minutes; past this a page is for looking things up

# Chapters of a guide that are not about its subject, or are shown elsewhere.
_NOT_CHAPTERS_RE = re.compile(
    r"^(table of contents|lesson at a glance|troubleshooting|check your understanding|edge cases"
    r"|if you learned an older version|realistic example|related |what'?s next|next steps)",
    re.IGNORECASE,
)
_NEWS_HEADING_RE = re.compile(r"^Recent changes: (.+)$")
_NEWS_DAY_RE = re.compile(r"^([A-Z][a-z]+) (\d+)(?:\s*[–-]\s*(?:([A-Z][a-z]+) )?(\d+))?, \d{4}$")
_NEWS_ITEM_RE = re.compile(r"(?ms)^- \*\*(.+?)\*\*(.*?)(?=^- |^\S|\Z)")
_LINK_TARGET_RE = re.compile(r"\]\(([^()\s#]+)")
_REPO_FILE_RE = re.compile(r"^https://github\.com/[^/]+/[^/]+/blob/[^/]+/")
_EXCLUDE_RE = re.compile(r"(?m)^exclude_docs:\s*\|\s*\n((?:[ \t]+\S.*\n|[ \t]*\n)+)")
_NAV_TAB_RE = re.compile(r"^(\s*)-\s*[^:\n]+:\s*(docs/training|docs|wiki)\s*$")
_ATTRIBUTES_RE = re.compile(r"\s*\{([^{}]*)\}\s*$")
_DATED_PAGES = (NEWS, "docs/CHANGE_AUDIT_*.md", "docs/changelog/*", "docs/release-notes/*")


@dataclass
class Page:
    """A document of the repository, as it is listed."""

    path: str
    name: str
    words: int
    headings: list[str]

    @property
    def minutes(self) -> str:
        return _minutes(self.words)


@dataclass
class Shelf:
    """What is listed on one subject's page."""

    subject: Subject
    guide: Guide | None = None
    tasks: list[Task] = field(default_factory=list)
    chapters: list[tuple[Guide, Section, str]] = field(default_factory=list)  # with its name
    learn: list[Page] = field(default_factory=list)
    setup: list[Page] = field(default_factory=list)
    developers: list[Page] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    news: list[tuple[str, str, str]] = field(default_factory=list)  # name, day, target


def _minutes(words: int) -> str:
    minutes = max(1, round(words / WORDS_A_MINUTE))
    return f"{minutes} min" if minutes <= LONG_READ else "Long page"


def _matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatchcase(path, pattern) for pattern in patterns)


def _excluded(docs_site: Path) -> tuple[str, ...]:
    """The documents the docs-site's own configuration does not publish."""
    for name in ("mkdocs.base.yml", "mkdocs.yml"):
        config = docs_site / name
        block = _EXCLUDE_RE.search(config.read_text("utf-8")) if config.is_file() else None
        if block:
            lines = [line.strip().lstrip("/") for line in block[1].splitlines() if line.strip()]
            return tuple(f"{line}*" if line.endswith("/") else line for line in lines)
    return ()


def _page_name(path: str, text: str) -> str:
    if path in PAGE_NAMES:
        return PAGE_NAMES[path]
    found = next(headings(text.splitlines()), None)
    name = plain(undated_heading(found[2])) if found else Path(path).stem.replace("-", " ")
    name = re.sub(r"\s+[—–]\s+(?:Skeleton|User Guide|How-To Guide)$", "", name)
    name = re.sub(r"^The Logbook\s*[-:—]\s*", "", name)
    if path.startswith("wiki/Integration-"):
        name = re.sub(r"(?: CRM)? Integration$", "", name)
    return re.sub(r"\s+[—–]\s+", ": ", name)


def read_pages(docs_site: Path) -> dict[str, Page]:
    """Every published document under docs/ and wiki/, by its path."""
    repo, excluded = docs_site.parent, _excluded(docs_site)
    pages = {}
    for file in sorted([*(repo / "docs").rglob("*.md"), *(repo / "wiki").rglob("*.md")]):
        path = file.relative_to(repo).as_posix()
        if _matches(path, excluded):
            continue
        text = file.read_text("utf-8")
        heads = [plain(undated_heading(h)) for _, level, h in headings(text.splitlines())][1:]
        pages[path] = Page(path, _page_name(path, text), len(text.split()), heads)
    return pages


def sort_pages(
    pages: dict[str, Page], guides: list[Guide]
) -> tuple[dict[str, Shelf], list[tuple[str, list[Page]]], list[Page]]:
    """The subjects' shelves, the Developers page's lists, and the records.
    Each page goes in one place: the first that names it, in full or by "*"."""
    shelves = {s.slug: Shelf(s) for s in SUBJECTS}
    for guide in guides:
        shelf = shelves.setdefault(
            guide.slug, Shelf(Subject(guide.slug, guide.name, guide.icon, USE, ""))
        )
        shelf.guide = guide

    left = dict(pages)
    left = {p: page for p, page in left.items() if p not in {g.source for g in guides}}
    records = [left.pop(p) for p in list(left) if _matches(p, RECORDS)]
    for path in list(left):
        if _matches(path, (NEWS, *PROBLEM_PAGES)):
            del left[path]

    developers: list[tuple[str, list[Page]]] = [(name, []) for name, _ in DEVELOPERS]
    wanted = [
        (pattern, place)
        for shelf in shelves.values()
        for patterns, place in (
            (shelf.subject.learn, shelf.learn),
            (shelf.subject.setup, shelf.setup),
            (shelf.subject.developers, shelf.developers),
        )
        for pattern in patterns
    ] + [
        (pattern, place)
        for (_, patterns), (_, place) in zip(DEVELOPERS, developers, strict=True)
        for pattern in patterns
    ]
    # A page named in full goes there even if an earlier "*" also matches it.
    named = {pattern for pattern, _ in wanted}
    for pattern, place in wanted:
        for path in list(left):
            if path == pattern or (path not in named and fnmatchcase(path, pattern)):
                place.append(left.pop(path))
    if left:
        logger.info("help build: not sorted into a subject: {}", ", ".join(sorted(left)))
        developers.append((OTHER_PAGES, list(left.values())))
    return shelves, [(name, found) for name, found in developers if found], records


def _fill_parts(shelves: dict[str, Shelf], guides: list[Guide], prose: Prose) -> None:
    """Each subject's tasks and chapters, from its own guide and from the
    parts of others that belong to it."""
    by_key = {_key(guide, s): (guide, s) for guide in guides for s in guide.sections}

    def chapter(guide: Guide, section: Section) -> tuple[Guide, Section, str]:
        return guide, section, title_of(section.heading, prose)

    taken = {part for shelf in shelves.values() for part in shelf.subject.parts}
    for shelf in shelves.values():
        if shelf.guide:
            shelf.tasks += shelf.guide.tasks
            shelf.chapters += [
                chapter(shelf.guide, s)
                for s in shelf.guide.sections
                if s.level == 2
                and not _NOT_CHAPTERS_RE.match(plain(s.heading))
                and _key(shelf.guide, s) not in taken
            ]
        for part in shelf.subject.parts:
            if part not in by_key:
                continue
            guide, section = by_key[part]
            shelf.chapters.append(chapter(guide, section))
            shelf.tasks += [t for t in guide.tasks if section in [t.section, *_above(t.section)]]


def _section_words(guide: Guide, section: Section) -> int:
    return sum(s.words for s in guide.sections if s is section or section in _above(s))


def _day(days: str) -> str:
    """ "December 29 – 30, 2026" -> "Dec 30"."""
    match = _NEWS_DAY_RE.match(days)
    if not match:
        return ""
    return f"{(match[3] or match[1])[:3]} {match[4] or match[2]}"


def _read_news(repo: Path, pages: dict[str, Page], shelves: dict[str, Shelf]) -> list[Page]:
    """The latest changes that link to a page, on that page's subject."""
    files = sorted((p for p in pages if fnmatchcase(p, NEWS)), reverse=True)
    home = {
        page.path: shelf
        for shelf in shelves.values()
        for page in [*shelf.learn, *shelf.setup, *shelf.developers]
    }
    home |= {shelf.guide.source: shelf for shelf in shelves.values() if shelf.guide}
    for file in files[:NEWS_FILES]:
        text = (repo / file).read_text("utf-8")
        parts = re.split(r"(?m)^## ", text)
        for part in parts[1:]:
            title, _, body = part.partition("\n")
            heading = _NEWS_HEADING_RE.match(title.strip())
            day = _day(heading[1]) if heading else ""
            if not day:
                continue
            for item in _NEWS_ITEM_RE.finditer(body):
                for target in _LINK_TARGET_RE.findall(item[2]):
                    path = _REPO_FILE_RE.sub("", target)
                    if path == target:
                        path = posixpath.normpath(f"wiki/{target}")
                        path = path if path.endswith(".md") else f"{path}.md"
                    shelf = home.get(path)
                    if shelf is None:
                        continue
                    name = " ".join(plain(item[1]).rstrip(".").split())
                    if " " not in name:
                        break  # "Scheduling" says nothing of what changed
                    if len(shelf.news) < NEWS_SHOWN and name not in [n for n, _, _ in shelf.news]:
                        shelf.news.append((name, day, f"{file}#{slugify(title)}"))
                    break
    return [pages[file] for file in files]


# The pages.


def _href(page: str, target: str) -> str:
    """From a page under docs-site/content/ to another there."""
    return posixpath.relpath(target, posixpath.dirname(page))


def _doc(page: str, item: Page, note: bool = True) -> str:
    end = f" <small>{item.minutes}</small>" if note else ""
    return f"[{_escape(item.name)}]({links_up(page)}{item.path}){end}"


def _count(number: int, name: str) -> str:
    return f"{number} {name}{'' if number == 1 else 's'}"


def _crumbs(page: str, *items: tuple[str, str]) -> str:
    links = [("Help", "index.md"), *items]
    text = " / ".join(f"[{_escape(name)}]({_href(page, to)})" for name, to in links)
    return f'<p class="lb-crumbs" markdown>{text}</p>'


def _sub(text: str) -> str:
    return f"{text}\n{{ .lb-sub }}"


def _columns(items: list[str]) -> str:
    return _list("lb-links lb-two", items)


def _tasks_first(shelf: Shelf) -> list[Task]:
    """The common tasks, then those with a video, in the guide's order."""
    common = {key for _, key in COMMON}
    order = sorted(
        shelf.tasks, key=lambda t: (_key(t.guide, t.section) not in common, not t.videos)
    )
    return order[:TASKS_SHOWN] if len(shelf.tasks) > TASKS_SHOWN + 2 else list(shelf.tasks)


def subject_page(shelf: Shelf) -> str:
    subject, page = shelf.subject, shelf.subject.path
    menu = MENUS[subject.menu][0]
    main: list[str] = []
    if shelf.tasks:
        tasks = _tasks_first(shelf)
        main += ["## Do something", _columns([_link(t, page) for t in tasks])]
        if len(tasks) < len(shelf.tasks):
            main.append(f"[All {len(shelf.tasks)} tasks](all.md){{ .lb-all }}")
    learn = [
        f"[{_escape(name)}]({links_up(page)}{g.source}{s.link})"
        f" <small>{_minutes(_section_words(g, s))}</small>"
        for g, s, name in shelf.chapters
    ] + [_doc(page, item) for item in shelf.learn]
    fixes = []
    if shelf.problems:
        shown = sorted(shelf.problems, key=lambda p: not p.plain_words)
        if len(shown) > PROBLEMS_SHOWN + 2:
            shown = shown[:PROBLEMS_SHOWN]
        fixes = [
            "## Fix a problem",
            _columns([f"[{_escape(p.title)}]({_href(page, p.path)})" for p in shown]),
        ]
        if len(shown) < len(shelf.problems):
            to = _href(page, f"{FIX_DIR}/{subject.slug}/index.md")
            fixes.append(f"[All {len(shelf.problems)} problems]({to}){{ .lb-all }}")
    explain = [
        "## Read about it" if subject.menu == SERVER else "## Learn how it works",
        _columns(learn),
    ]
    # The person who runs the server comes to read a page; a member, to do a job.
    main += (
        [*(explain if learn else []), *fixes]
        if subject.menu == SERVER
        else [
            *fixes,
            *(explain if learn else []),
        ]
    )

    side: list[str] = []
    for name, items in (("Setting it up", shelf.setup), ("For developers", shelf.developers)):
        if items:
            side += [f"## {name}", _list("lb-links", [_doc(page, i, note=False) for i in items])]
    if shelf.news:
        news = [
            f"[{_escape(name)}]({links_up(page)}{target}) <small>{day}</small>"
            for name, day, target in shelf.news
        ]
        side += ["## What changed lately", _list("lb-links", news)]

    out = [
        page_top(subject.name),
        _crumbs(page, (menu, f"{subject.menu}/index.md")),
        f"# {_escape(subject.name)}",
        *([_sub(subject.about)] if subject.about else []),
    ]
    if side:
        out += [
            '<div class="lb-cols" markdown>',
            '<div class="lb-main" markdown>',
            *main,
            "</div>",
            '<aside class="lb-side" markdown>',
            *side,
            "</aside>",
            "</div>",
        ]
    else:
        out += ['<div class="lb-main" markdown>', *main, "</div>"]
    return "\n\n".join(out) + "\n"


def all_tasks_page(shelf: Shelf) -> str:
    subject = shelf.subject
    page = f"{posixpath.dirname(subject.path)}/all.md"
    out = [
        page_top(f"{subject.name}: every task", MENUS[subject.menu][0]),
        _crumbs(page, (MENUS[subject.menu][0], f"{subject.menu}/index.md"), _named(subject)),
        f"# {_escape(subject.name)}: every task",
    ]
    if shelf.guide and len(shelf.tasks) == len(shelf.guide.tasks):
        out += task_list(shelf.guide, page)
        out.append(
            f"[Read the full {_escape(shelf.guide.name)} guide]"
            f"({links_up(page)}{shelf.guide.source})"
        )
    else:
        out.append(_list("lb-links", [_link(t, page) for t in shelf.tasks]))
    return "\n\n".join(out) + "\n"


def _named(subject: Subject) -> tuple[str, str]:
    return subject.name, subject.path


def _subject_card(page: str, shelf: Shelf) -> str:
    subject = shelf.subject
    about = f"<small>{_escape(subject.about)}</small>" if subject.about else ""
    return f":{subject.icon}: [{_escape(subject.name)}]({_href(page, subject.path)}){about}"


def menu_page(menu: str, shelves: list[Shelf]) -> str:
    page = f"{menu}/index.md"
    title, about = MENUS[menu]
    out = [page_top(title), _crumbs(page), f"# {title}", _sub(about)]
    everyone = [s for s in shelves if not s.subject.officers]
    officers = [s for s in shelves if s.subject.officers]
    groups = [("For every member", everyone), ("For officers and administrators", officers)]
    for name, found in groups if officers else [("", everyone)]:
        if name:
            out.append(f"## {name}")
        out.append(_list("lb-cards", [_subject_card(page, s) for s in found]))
    return "\n\n".join(out) + "\n"


def _areas(shelves: dict[str, Shelf], problems: list[Problem]) -> list[tuple[str, str, list]]:
    """The lists under "Fix a problem": (folder, name, problems)."""
    names = {slug: s.subject.fix_name or s.subject.name for slug, s in shelves.items()}
    names |= {"developers": "Working on the code", OTHER: "Everything else"}
    out = []
    for slug, name in names.items():
        found = [p for p in problems if p.area == slug]
        if found:
            out.append((slug, name, sorted(found, key=lambda p: not p.plain_words)))
    return out


def fix_page(shelves: dict[str, Shelf], areas: list, codes: list[Problem], more: list[Page]) -> str:
    page = f"{FIX_DIR}/index.md"
    icons = {slug: s.subject.icon for slug, s in shelves.items()}
    server = {slug for slug, s in shelves.items() if s.subject.menu == SERVER} | {"developers"}

    def rows(found: list) -> str:
        return _list(
            "lb-grid",
            [
                f":{icons.get(slug, 'material-lifebuoy')}: [{_escape(name)}]({slug}/index.md)"
                f" <span>{len(problems)}</span>"
                for slug, name, problems in found
            ],
        )

    out = [
        page_top(
            MENUS[FIX_DIR][0], more=f"template: find.html\ndescription: {MENUS[FIX_DIR][1]}\n"
        ),
    ]
    if codes:
        out.append(
            _list(
                "lb-grid",
                [
                    f":material-pound: [Look up an error code](codes/index.md)"
                    f" <span>{len(codes)}</span>"
                ],
            )
        )
    app = [area for area in areas if area[0] not in server]
    if app:
        out += ["## In the app", rows(app)]
    if len(app) < len(areas):
        out += ["## On the server", rows([area for area in areas if area[0] in server])]
    if more:
        out += ["## The full documents", _list("lb-links", [_doc(page, p) for p in more])]
    return "\n\n".join(out) + "\n"


def area_page(slug: str, name: str, problems: list[Problem], subject: Subject | None) -> str:
    page = f"{FIX_DIR}/{slug}/index.md"
    out = [
        page_top(name, MENUS[FIX_DIR][0]),
        _crumbs(page, (MENUS[FIX_DIR][0], f"{FIX_DIR}/index.md")),
        f"# {_escape(name)}",
        _list("lb-links", [f"[{_escape(p.title)}]({p.slug}.md)" for p in problems]),
    ]
    if subject:
        out.append(f"[More on {_escape(subject.name.lower())}]({_href(page, subject.path)})")
    return "\n\n".join(out) + "\n"


def codes_page(codes: list[Problem]) -> str:
    page = f"{FIX_DIR}/{CODES}/index.md"
    out = [
        page_top("Error codes"),
        _crumbs(page, (MENUS[FIX_DIR][0], f"{FIX_DIR}/index.md")),
        "# Error codes",
        _sub("The code is in brackets at the end of a message, such as (Error code: LB-AUTH-002)."),
    ]
    groups: dict[str, list[Problem]] = {}
    for code in codes:
        groups.setdefault(code.near[0], []).append(code)
    for name, found in groups.items():
        out += [
            f"## {_escape(name)}",
            _list("lb-links", [f"[{_escape(c.title)}]({c.slug}.md)" for c in found]),
        ]
    return "\n\n".join(out) + "\n"


def developers_page(
    lists: list[tuple[str, list[Page]]], shelves: list[Shelf], news: list[Page]
) -> str:
    page = "developers/index.md"
    title, about = MENUS["developers"]
    out = [page_top(title), _crumbs(page), f"# {title}", _sub(about)]
    for name, found in lists:
        out += [f"## {name}", _columns([_doc(page, item) for item in found])]
    inside = [_doc(page, item) for shelf in shelves for item in shelf.developers]
    if inside:
        out += ["## How each part is built", _columns(inside)]
    if news:
        out += ["## What changed, month by month", _columns([_doc(page, i, False) for i in news])]
    out.append("[The project's own records](records.md)")
    return "\n\n".join(out) + "\n"


def records_page(records: list[Page]) -> str:
    page = "developers/records.md"
    return (
        "\n\n".join(
            [
                page_top("Project records", MENUS["developers"][0], "search:\n  exclude: true\n"),
                _crumbs(page, (MENUS["developers"][0], "developers/index.md")),
                "# The project's own records",
                _sub("Audits, plans and open decisions kept by the people who write The Logbook."),
                _columns([_doc(page, item, note=False) for item in records]),
            ]
        )
        + "\n"
    )


def home_page(shelves: list[Shelf], guides: list[Guide], pages: dict[str, Page]) -> str:
    by_key = {_key(guide, task.section): task for guide in guides for task in guide.tasks}
    common = [
        f":{icon}: [{_escape(by_key[key].title)}]({by_key[key].path})"
        for icon, key in COMMON
        if key in by_key
    ]
    common += [
        f":{icon}: [{_escape(title)}](../../{path})"
        for icon, path, title, _ in PAGES[:COMMON_PAGES]
        if path in pages
    ]
    subjects = [
        f":{s.subject.icon}: [{_escape(s.subject.name)}]({s.subject.path})"
        f" <span>{_count(len(s.tasks), 'task')}</span>"
        for s in shelves
    ]
    more = [
        ":material-lifebuoy: [Fix a problem](fix/index.md)",
        ":material-server: [Run your server](server/index.md)",
        ":material-code-braces: [Developers](developers/index.md)",
        ":material-play-circle: [Videos](videos.md)",
    ]
    out = ["---\ntemplate: home.html\nhide:\n  - navigation\n  - toc\n  - footer\n---"]
    if common:
        out += ["## Common tasks", _list("lb-grid", common)]
    out += [
        "## Browse by subject",
        _list("lb-grid", subjects),
        "## More help",
        _list("lb-grid", more),
    ]
    return "\n\n".join(out) + "\n"


# The menus.


def _nav_section(name: str, entries: list, indent: str) -> list[str]:
    lines = [f"{indent}- {json.dumps(name, ensure_ascii=False)}:"]
    for entry in entries:
        if isinstance(entry, str):
            lines.append(f"{indent}    - {entry}")
        elif isinstance(entry[1], str):
            lines.append(f"{indent}    - {json.dumps(entry[0], ensure_ascii=False)}: {entry[1]}")
        else:
            lines += _nav_section(entry[0], entry[1], f"{indent}    ")
    return lines


def write_nav(
    text: str,
    shelves: list[Shelf],
    areas: list,
    codes: list[Problem],
    developers: list[tuple[str, list[Page]]],
    news: list[Page],
) -> str:
    """The root menu with a tab for each of MENUS in place of the ones for
    docs/training, wiki and docs. One without those tabs is left as it is."""
    lines = text.splitlines()
    tabs = [n for n, line in enumerate(lines) if _NAV_TAB_RE.match(line)]
    if not tabs:
        return text

    def subject(shelf: Shelf) -> tuple:
        inside = [(p.name, p.path) for p in [*shelf.learn, *shelf.setup, *shelf.developers]]
        if shelf.guide:
            inside.insert(0, ("The full guide", shelf.guide.source))
        return shelf.subject.name, [shelf.subject.path, *inside]

    entries: dict[str, list] = {
        menu: [f"{menu}/index.md", *(subject(s) for s in shelves if s.subject.menu == menu)]
        for menu in (USE, SERVER)
    }
    entries[FIX_DIR] = [
        f"{FIX_DIR}/index.md",
        *([("Error codes", f"{FIX_DIR}/{CODES}/index.md")] if codes else []),
        *((name, f"{FIX_DIR}/{slug}/index.md") for slug, name, _ in areas),
    ]
    entries["developers"] = [
        "developers/index.md",
        *((name, [(p.name, p.path) for p in found]) for name, found in developers),
        *([("What changed", [(p.name, p.path) for p in news])] if news else []),
    ]
    indent = _NAV_TAB_RE.match(lines[tabs[0]])[1]
    menus = [
        line
        for menu, (name, _) in MENUS.items()
        for line in _nav_section(name, entries[menu], indent)
    ]
    kept = [line for n, line in enumerate(lines) if n not in tabs]
    return "\n".join([*kept[: tabs[0]], *menus, *kept[tabs[0] :]]) + "\n"


# Small changes to the documents.


def undate(text: str) -> str:
    """Take the dates out of the headings and keep every heading's anchor."""
    lines = text.splitlines()
    guide = parse_guide("", text)
    if guide is None:
        return text
    changed = False
    for section in guide.sections:
        line = lines[section.start]
        attributes = _ATTRIBUTES_RE.search(line)
        bare = line[: attributes.start()] if attributes else line
        short = undated_heading(bare)
        if short == bare or not short.strip("# ") or (attributes and "#" in attributes[1]):
            continue
        rest = f" {attributes[1].strip()}" if attributes else ""
        lines[section.start] = f"{short.rstrip()} {{ #{section.anchor}{rest} }}"
        changed = True
    return "\n".join(lines) + "\n" if changed else text


def leave_out(text: str, starts: set[int]) -> str:
    """The document with the headings on these lines out of the search."""
    lines = text.splitlines()
    for n in starts:
        if not lines[n].rstrip().endswith("}"):
            lines[n] = f"{lines[n].rstrip()} {{ data-search-exclude }}"
    return "\n".join(lines) + "\n"


def leave_page_out(text: str) -> str:
    """The document, out of the search as a whole."""
    if text.startswith("---\n"):
        return text  # it has settings of its own
    return f"---\nsearch:\n  exclude: true\n---\n\n{text}"


# The search.


def search_file(
    shelves: dict[str, Shelf],
    guides: list[Guide],
    areas: list,
    codes: list[Problem],
    developers: list[tuple[str, list[Page]]],
    records: list[Page],
) -> list[dict]:
    """What the search looks in first: t title, u address under /help/, a
    subject, k other words that find it. y is what it is ("problem", "code",
    "subject" or "guide"; a task has none), q messages it quotes, s a task's
    steps, v 1 if it has a video, c 1 if it is a common task."""

    def words(text: str, known: str) -> str:
        seen = set(re.findall(r"[a-z0-9]+", known.lower()))
        found = [w for w in re.findall(r"[a-z0-9_]{3,}", text.lower()) if w not in seen]
        return " ".join(list(dict.fromkeys(found))[:SEARCH_WORDS])

    entries = search_entries(guides)
    entries += [search_entry(p, name) for _, name, found in areas for p in found]
    entries += [search_entry(p, "Error codes") for p in codes]
    extra = {path: (title, more) for _, path, title, more in PAGES}
    for shelf in shelves.values():
        subject = shelf.subject
        entries.append(
            {
                "t": subject.name,
                "u": posixpath.dirname(subject.path) + "/",
                "a": MENUS[subject.menu][0],
                "y": "subject",
                "k": words(subject.about, subject.name),
            }
        )
        for guide, chapter, name in shelf.chapters:
            inside = [plain(undated_heading(s.heading)) for s in chapter.children]
            entries.append(
                {
                    "t": name,
                    "u": f"{guide.source.removesuffix('.md')}/{chapter.link}",
                    "a": subject.name,
                    "y": "guide",
                    "k": words(" ".join([*inside, chapter.body[:300]]), name),
                }
            )
    listed = [
        (shelf.subject.name, page)
        for shelf in shelves.values()
        for page in [*shelf.learn, *shelf.setup, *shelf.developers]
    ] + [(MENUS["developers"][0], page) for _, found in developers for page in found]
    for area, page in listed:
        title, more = extra.get(page.path, (page.name, ""))
        address = re.sub(r"(?:^|(?<=/))README/$", "", page.path.removesuffix(".md") + "/")
        entries.append(
            {
                "t": title,
                "u": address,
                "a": area,
                "y": "guide",
                "k": words(" ".join([more, *page.headings]), title),
            }
        )
    return entries


def arrange(docs_site: Path) -> bool:
    """Write the library into the clone. False, with nothing changed, if there
    is no help home page or there are no training guides to build it from."""
    repo, content = docs_site.parent, docs_site / "content"
    home = content / "index.md"
    if not home.is_file() or (content / TASKS_DIR).exists():
        return False
    guides = read_guides(repo)
    if not guides:
        return False
    pages = read_pages(docs_site)
    documents = {p: (repo / p).read_text("utf-8") for p in PROBLEM_PAGES if p in pages}
    texts = [*documents.values(), *("\n".join(guide.lines) for guide in guides)]
    prose = Prose("\n".join(line for t in texts for line in t.splitlines() if line[:1] != "#"))
    found = read_problems(documents, guides, prose)
    shelves, developers, records = sort_pages(pages, guides)
    _fill_parts(shelves, guides, prose)
    news = _read_news(repo, pages, shelves)
    for shelf in shelves.values():
        shelf.problems = [p for p in found.problems if p.area == shelf.subject.slug]
    # A subject the repository has nothing on is not listed.
    shelves = {
        slug: s for slug, s in shelves.items() if s.tasks or s.learn or s.setup or s.problems
    }
    codes = [p for p in found.problems if p.area == CODES]
    areas = _areas(shelves, found.problems)
    full = [pages[p] for p in PROBLEM_PAGES if p in pages]

    links = Links(guides)
    add_places(links, found.problems)
    files: dict[str, str] = {
        "index.md": home_page(
            [s for s in shelves.values() if s.subject.menu == USE], guides, pages
        ),
        f"{FIX_DIR}/index.md": fix_page(shelves, areas, codes, full),
        "developers/index.md": developers_page(developers, list(shelves.values()), news),
        "developers/records.md": records_page(records),
        SEARCH_FILE: json.dumps(
            search_file(shelves, guides, areas, codes, developers, records),
            ensure_ascii=False,
            separators=(",", ":"),
        ),
    }
    for menu in (USE, SERVER):
        files[f"{menu}/index.md"] = menu_page(
            menu, [s for s in shelves.values() if s.subject.menu == menu]
        )
    for shelf in shelves.values():
        files[shelf.subject.path] = subject_page(shelf)
        if len(_tasks_first(shelf)) < len(shelf.tasks):
            files[f"{posixpath.dirname(shelf.subject.path)}/all.md"] = all_tasks_page(shelf)
    if codes:
        files[f"{FIX_DIR}/{CODES}/index.md"] = codes_page(codes)
    for slug, name, listed in [*areas, *([(CODES, "Error codes", codes)] if codes else [])]:
        shelf = shelves.get(slug)
        subject = shelf.subject if shelf else None
        if slug != CODES:
            files[f"{FIX_DIR}/{slug}/index.md"] = area_page(slug, name, listed, subject)
        for problem in listed:
            files[problem.path] = problem_page(
                problem, listed, name, _named(subject) if subject else None, links
            )

    write_tasks(docs_site, guides, links)
    for path, text in files.items():
        file = content / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, "utf-8")

    # The guides now have a note at the top, so their sections have moved.
    sources = {guide.source: guide for guide in guides}
    hidden = {page.path for page in records}
    for path in pages:
        file = repo / path
        before = text = file.read_text("utf-8")
        starts = found.shown.get(path)
        if starts and path in sources:
            anchors = {s.anchor for s in sources[path].sections if s.start in starts}
            again = parse_guide("", text)
            starts = {s.start for s in again.sections if s.anchor in anchors} if again else set()
        if starts:
            text = leave_out(text, starts)
        if not _matches(path, _DATED_PAGES):
            text = undate(text)
        if path in hidden:
            text = leave_page_out(text)
        if text != before:
            file.write_text(text, "utf-8")

    nav = docs_site / "nav" / "root.nav.yml"
    if nav.is_file():
        before = nav.read_text("utf-8")
        after = write_nav(before, list(shelves.values()), areas, codes, developers, news)
        if after == before:
            logger.warning("help build: the menus are in a layout it does not know; left alone")
        nav.write_text(after, "utf-8")
    return True
