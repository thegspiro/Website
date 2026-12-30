"""Give each problem in The Logbook's troubleshooting pages a page of its own.

The answers are spread over docs/TROUBLESHOOTING.md (about 40,000 words on one
page), a table at the end of every training guide, docs/ERROR_CODES.md and
docs/ERROR_MESSAGES_COMPLETE.md. read_problems() takes each of them apart, and
library.py writes the result:

- fix/<subject>/<problem>.md: a problem or an error message, why it happens
  and how to fix it.
- fix/codes/<code>.md: what one error code means and what to do.

The text is the documents' own. They stay as they are at the same addresses,
and a section that has a page here is left out of the search on the long one.
subjects.py says which subject a section belongs to, and which sections are
not problems.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field

from app.help_theme.subjects import (
    ALSO_SAID,
    NOT_PROBLEMS,
    ONE_PROBLEM,
    PROBLEM_SECTIONS,
    PROBLEM_STARTS,
    PROBLEM_TITLES,
)
from app.help_theme.tasks import (
    Guide,
    Links,
    Section,
    _above,
    _escape,
    _tidy_slug,
    _undated,
    _with_steps,
    blocks,
    page_top,
    parse_guide,
    plain,
    undated_heading,
)

FIX_DIR = "fix"
CODES = "codes"
TROUBLESHOOTING = "docs/TROUBLESHOOTING.md"
ERROR_CODES = "docs/ERROR_CODES.md"
ERROR_MESSAGES = "docs/ERROR_MESSAGES_COMPLETE.md"
OTHER = "other"

MIN_WORDS = 8
TITLE_LENGTH = 110
SLUG_LENGTH = 70
SIMILAR = 5
SEARCH_WORDS = 60

_PREFIX_RE = re.compile(
    r"^(?:(?:Problem|Error|Symptom|Scheduling|Training|Voting|Meeting|Membership):\s*|\d+\.\s+)"
    r"(?=\S)"
)
# The messages the codes page quotes: "Internal server error (Error code: ...".
_SAID_WITH_RE = re.compile(r"\"([^\"*]+?)\s*\*\*\(Error\s+code:\s+(LB-[A-Z]+-\d{3})")
_CODE_RE = re.compile(r"^LB-[A-Z]+-\d{3}$")
# "**Causes**: ..." or "**Cause (Fixed 2026-09-30):** ..."
_LABEL_RE = re.compile(
    r"\A\*\*([^*\n:]{2,60}?)\s*(?:\(([^)\n]*)\))?(?::\*\*|\*\*:)[ \t]*(.*)\Z", re.S
)
_LABELS = {
    "symptom": "",
    "symptoms": "",
    "problem": "",
    "scenario": "",
    "message": "",
    "error": "",
    "description": "",
    "cause": "Why it happens",
    "causes": "Why it happens",
    "possible cause": "Why it happens",
    "possible causes": "Why it happens",
    "root cause": "Why it happens",
    "most common cause": "Why it happens",
    "explanation": "Why it happens",
    "status": "Why it happens",
    "fix": "How to fix it",
    "fixes": "How to fix it",
    "common fixes": "How to fix it",
    "solution": "How to fix it",
    "solutions": "How to fix it",
    "steps": "How to fix it",
    "administrator actions": "How to fix it",
    "possible causes & solutions": "Causes and fixes",
    "check": "What to check",
    "diagnostics": "What to check",
    "diagnostic steps": "What to check",
    "edge case": "Good to know",
    "note": "Good to know",
    "tip": "Good to know",
    "important": "Good to know",
}
_BOLD_LEAD_RE = re.compile(r"\A\*\*([^*]+?)\*\*[ \t]*\n(.+)\Z", re.S)
_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_QUOTED_RE = re.compile(r"[\"“]([^\"“”\n]{8,200})[\"”]|`([^`\n]{8,200})`")
_CELL_RE = re.compile(r"(?<!\\)\|")
_RULE_RE = re.compile(r"^:?-+:?$")


@dataclass
class Problem:
    area: str  # a subject's slug, "codes", "developers" or "other"
    title: str
    source: str  # the document it comes from, by its path in the repository
    link: str  # the end of a link to its section there
    anchor: str  # its section there
    body: list[str]  # Markdown blocks
    code: str = ""
    slug: str = ""
    # Said by a member or shown on a screen, rather than told to whoever looks
    # after the server: listed first.
    plain_words: bool = False
    near: list[str] = field(default_factory=list)  # headings around it
    said: list[str] = field(default_factory=list)  # messages it comes with

    @property
    def path(self) -> str:
        """Its page under docs-site/content/."""
        return f"{FIX_DIR}/{self.area}/{self.slug}.md"

    @property
    def text(self) -> str:
        return "\n\n".join(self.body)


@dataclass
class Found:
    problems: list[Problem]
    # Document -> lines of its headings that have a page of their own.
    shown: dict[str, set[int]]


def _key(section: Section) -> str:
    return _tidy_slug(undated_heading(section.heading))


class Prose:
    """Which words the document writes as names. "Salesforce" is one: it has
    its capital in the middle of a sentence and never goes without. The words
    of a heading such as "Shift Swap: Request Denied Unexpectedly" are not."""

    def __init__(self, text: str):
        text = re.sub(r"```.*?```|`[^`\n]*`|\*\*[^*\n]*\*\*|\]\([^)]*\)", " . ", text, flags=re.S)
        self.lower = set(re.findall(r"(?<![\w./_-])[a-z]+(?![\w/_]|\.\w)", text))
        self.names = {
            word.lower() for word in re.findall(r"(?<=[a-z,] )[A-Z][a-z]+", text)
        } - self.lower

    def lowered(self, text: str) -> str:
        """The text with every capital gone but those of names."""

        def word(match: re.Match[str]) -> str:
            low = match[0].lower()
            return match[0] if low in self.names or low == "i" else low

        return re.sub(r"(?<![A-Za-z])[A-Z][a-z]*(?![A-Za-z0-9])", word, text)


def title_of(heading: str, prose: Prose) -> str:
    """ "Problem: Shift Swap Denied _(2026-08-18)_" -> "Shift swap denied"."""
    text = _PREFIX_RE.sub("", plain(undated_heading(heading)))
    text = re.sub(r"\s+[—–]\s+", ": ", text)
    # What is in quotation marks is what the screen shows: left as it is.
    parts = re.split(r"(\"[^\"]*\")", text)
    title = "".join(p if p.startswith('"') else prose.lowered(p) for p in parts)
    return title[:1].upper() + title[1:]


def _area(section: Section) -> str:
    heading = undated_heading(section.heading).replace("*", "").lower()
    for start, area in PROBLEM_STARTS:
        if heading.startswith(start):
            return area
    top = ([*_above(section)] or [section])[-1]
    return PROBLEM_SECTIONS.get(_key(top), OTHER)


def _from_sections(source: str, guide: Guide, prose: Prose, shown: set[int]) -> list[Problem]:
    """A problem for every section at the end of a branch of headings."""
    found = []
    for section in guide.sections:
        around = _above(section)
        keys = [_key(s) for s in [section, *around]]
        if any(key in NOT_PROBLEMS for key in keys) or any(k in ONE_PROBLEM for k in keys[1:]):
            continue
        inside = [section]
        if keys[0] in ONE_PROBLEM:
            inside = [s for s in guide.sections if s is section or section in _above(s)]
        elif section.children:
            continue
        if sum(s.words for s in inside) < MIN_WORDS:
            continue
        body = blocks(section.body)
        for part in inside[1:]:
            name = plain(undated_heading(part.heading))
            label = _LABELS.get(name.lower())
            heading = label if label is not None else title_of(part.heading, prose)
            if part.words:
                body += ([f"## {_escape(heading)}"] if heading else []) + blocks(part.body)
        shown.update(s.start for s in inside)
        found.append(
            Problem(
                area=_area(section),
                title=PROBLEM_TITLES.get(keys[0]) or title_of(section.heading, prose),
                source=source,
                link=section.link,
                anchor=section.anchor,
                body=body,
                near=[plain(undated_heading(s.heading)) for s in around],
            )
        )
    return found


def table_rows(block: str) -> list[list[str]]:
    """The rows of a Markdown table under its header, or none."""
    lines = [line.strip() for line in block.splitlines()]
    if len(lines) < 3 or not all(line.startswith("|") for line in lines):
        return []

    def cells(line: str) -> list[str]:
        inner = line.removeprefix("|").removesuffix("|")
        return [cell.strip().replace("\\|", "|") for cell in _CELL_RE.split(inner)]

    if not all(_RULE_RE.match(cell) for cell in cells(lines[1])):
        return []
    return [cells(line) for line in [lines[0], *lines[2:]]]


def _short(title: str) -> str:
    """A title that fits on a line or two, cut where a part of it ends."""
    if len(title) <= TITLE_LENGTH:
        return title
    cut = title[:TITLE_LENGTH]
    ends = [m.start() for m in re.finditer(r"[,;:.](?=\s)| \(", cut) if m.start() > 30]
    return cut[: ends[-1]] if ends else cut.rsplit(" ", 1)[0] + " …"


def _row_problem(
    area: str, source: str, section: Section, row: list[str], near: list[str]
) -> Problem:
    """A row of "what happened", maybe "what it means", and "what to do"."""
    asked, *rest = row
    messages = _CODE_SPAN_RE.findall(asked) if asked.startswith("`") else []
    full = messages[0] if messages else plain(asked).rstrip(".")
    title = _short(full)
    body = []
    if len(messages) > 1:
        body.append("Also shown as: " + ", ".join(f"`{m}`" for m in messages[1:]) + ".")
    elif title != full:
        body.append(asked)
    if len(rest) > 1:
        body += ["## What it means", _sentence(rest[0])]
    if rest and rest[-1]:
        body += ["## What to do", _sentence(rest[-1])]
    return Problem(
        area, title, source, section.link, section.anchor, body, plain_words=True, near=near
    )


def _sentence(text: str) -> str:
    return text if not text or text[-1] in ".!?:…)" else f"{text}."


def _from_guides(guides: list[Guide], shown: dict[str, set[int]]) -> list[Problem]:
    """The table of questions at the end of each training guide."""
    found = []
    for guide in guides:
        for section in guide.sections:
            if _key(section) != "troubleshooting":
                continue
            rest, count = 0, len(found)
            question: Problem | None = None
            for block in blocks(section.body):
                rows = table_rows(block)
                lead = _BOLD_LEAD_RE.match(block)
                if rows:
                    found += [
                        _row_problem(guide.slug, guide.source, section, row, [])
                        for row in rows[1:]
                        if len(row) > 1 and plain(row[0]) and row[-1]
                    ]
                elif lead:
                    question = _row_problem(
                        guide.slug, guide.source, section, [lead[1], lead[2]], []
                    )
                    found.append(question)
                elif question:
                    question.body.append(block)
                else:
                    rest += len(block.split())
            # Text outside the questions would be lost to the search.
            if len(found) > count and rest <= 2 * MIN_WORDS:
                shown.setdefault(guide.source, set()).add(section.start)
    return found


def _from_messages(guide: Guide, shown: set[int]) -> list[Problem]:
    found = []
    for section in guide.sections:
        if any(_key(s) in NOT_PROBLEMS for s in [section, *_above(section)]):
            continue
        rows = [row for block in blocks(section.body) for row in table_rows(block)[1:]]
        near = [plain(undated_heading(s.heading)) for s in [section, *_above(section)]]
        found += [
            _row_problem(_area(section), ERROR_MESSAGES, section, row, near)
            for row in rows
            if len(row) > 1 and plain(row[0]) and row[-1]
        ]
        if rows:
            shown.add(section.start)
    return found


def _from_codes(guide: Guide, shown: set[int]) -> list[Problem]:
    found = []
    said: dict[str, list[str]] = {}
    for message, code in _SAID_WITH_RE.findall("\n".join(guide.lines)):
        said.setdefault(code, []).append(" ".join(message.split()))
    for section in guide.sections:
        parts = blocks(section.body)
        rows = [r for p in parts for r in table_rows(p)[1:] if _CODE_RE.match(plain(r[0]))]
        for row in rows:
            code, meaning = plain(row[0]), _sentence(row[1])
            name = re.split(r"\s+—\s+|[;.]\s|\s\(|: ", plain(row[1]).rstrip("."))[0]
            body = [meaning]
            if len(row) > 2 and row[2]:
                body += ["## What to do", _sentence(row[2])]
            else:
                body += [
                    "## What to do",
                    "Read the message shown with the code: it says what went wrong. The number is "
                    "the web status of the failure, so many different problems share it.",
                ]
            # A note under the table about one of its codes.
            body += [p for p in parts if p.startswith(f"`{code}`")]
            found.append(
                Problem(
                    area=CODES,
                    title=f"{code}: {_short(name)}",
                    source=ERROR_CODES,
                    link=section.link,
                    anchor=section.anchor,
                    body=body,
                    code=code,
                    near=[re.sub(r"\s*\(LB-[^)]*\)", "", plain(section.heading))],
                    said=said.get(code, []),
                )
            )
        if rows:
            shown.add(section.start)
    return found


def read_problems(documents: dict[str, str], guides: list[Guide], prose: Prose) -> Found:
    """Every problem in the documents (path -> text) and the guides."""
    shown: dict[str, set[int]] = {}
    found = _from_guides(guides, shown)
    for source, take in (
        (TROUBLESHOOTING, lambda doc, lines: _from_sections(TROUBLESHOOTING, doc, prose, lines)),
        (ERROR_MESSAGES, _from_messages),
        (ERROR_CODES, _from_codes),
    ):
        document = parse_guide(posixpath.basename(source), documents.get(source, ""))
        if document is not None:
            found += take(document, shown.setdefault(source, set()))

    taken: set[tuple[str, str]] = set()
    for problem in found:
        name = problem.code or problem.title
        base = _tidy_slug(name)[:SLUG_LENGTH].strip("-") or "problem"
        if len(_tidy_slug(name)) > SLUG_LENGTH and "-" in base:
            base = base.rsplit("-", 1)[0]
        slug, number = base, 1
        while slug == "index" or (problem.area, slug) in taken:
            number += 1
            slug = f"{base}-{number}"
        taken.add((problem.area, slug))
        problem.slug = slug
    return Found(found, shown)


def add_places(links: Links, problems: list[Problem]) -> None:
    """Send links to a section of the long troubleshooting page to its page."""
    for problem in problems:
        if problem.source == TROUBLESHOOTING:
            links.places[(problem.source, problem.anchor)] = (problem.path, "")


def _laid_out(parts: list[str]) -> list[str]:
    """The blocks with "**Cause**:" and the like as headings."""
    out: list[str] = []
    heading = ""
    for part in parts:
        label = _LABEL_RE.match(part)
        name = _LABELS.get(label[1].lower().strip()) if label else None
        if part.startswith("## "):
            heading = part.removeprefix("## ")
        elif label and name is not None:
            text = label[3].strip()
            if (label[2] or "").startswith("Fixed"):
                text = f"{label[2]}. {text}"
            if name and name != heading:
                out.append(f"## {name}")
                heading = name
            if not text:
                continue
            part = text
        out.append(part)
    return out


def _numbered(parts: list[str]) -> list[str]:
    """The blocks, with the steps to follow drawn as steps. A numbered list of
    causes is not one."""
    out: list[str] = []
    rest = list(parts)
    while rest:
        end = next((n for n, p in enumerate(rest[1:], start=1) if p.startswith("## ")), len(rest))
        part, rest = rest[:end], rest[end:]
        out += part if part[0] in ("## Why it happens", "## Good to know") else _with_steps(part)
    return out


def _tokens(problem: Problem) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", problem.title.lower())} - {
        "error", "after", "with", "from", "does", "cannot", "when", "your", "that", "this",
    }  # fmt: skip


def similar(problem: Problem, beside: list[Problem]) -> list[Problem]:
    """The problems in the same place most like this one, then its neighbours."""
    words, place = _tokens(problem), beside.index(problem)
    others = [p for p in beside if p is not problem]
    others.sort(
        key=lambda p: (
            -len(words & _tokens(p)),
            p.source != problem.source,
            abs(beside.index(p) - place),
        )
    )
    return others[:SIMILAR]


def problem_page(
    problem: Problem,
    beside: list[Problem],
    area: str,
    subject: tuple[str, str] | None,
    links: Links,
) -> str:
    """The page. ``area`` is the name of the list it is in, and ``subject``
    the name and path of the subject's own page, if it has one."""
    text = links.text(problem.source, problem.path, _undated("\n\n".join(problem.body)))
    parts = _numbered(_laid_out(blocks(text)))
    folder = posixpath.dirname(problem.path)
    more = []
    if subject:
        name, path = subject
        more.append(f"[More on {_escape(name.lower())}]({posixpath.relpath(path, folder)})")
    more.append(f"[Read this in the full document](../../../../{problem.source}{problem.link})")
    near = similar(problem, beside)
    out = [
        page_top(problem.title, "Fix a problem"),
        '<p class="lb-crumbs" markdown>[Help](../../index.md) / '
        f"[Fix a problem](../index.md) / [{_escape(area)}](index.md)</p>",
        f"# {_escape(problem.title)}",
        '<div class="lb-cols" markdown>',
        '<div class="lb-task lb-problem" markdown>',
        *parts,
        "</div>",
        '<aside class="lb-side" markdown>',
        *(
            [
                "## Similar problems" if not problem.code else "## Codes like it",
                _rows([f"[{_escape(p.title)}]({p.slug}.md)" for p in near]),
            ]
            if near
            else []
        ),
        "## More",
        _rows(more),
        "</aside>",
        "</div>",
    ]
    return "\n\n".join(out) + "\n"


def _rows(items: list[str]) -> str:
    listed = "\n".join(f"- {item}" for item in items)
    return f'<div class="lb-links" markdown>\n\n{listed}\n\n</div>'


def search_entry(problem: Problem, area: str) -> dict:
    """For the search (see library.search_file)."""
    text = re.sub(r"\]\([^)]*\)", "]", problem.text)
    quoted = [a or b for a, b in _QUOTED_RE.findall(text)]
    messages = list(
        dict.fromkeys(
            [
                *problem.said,
                *(q for q in quoted if len(q.split()) >= 3 and q[:1].isalpha()),
                *ALSO_SAID.get(problem.path.removesuffix(".md"), ()),
            ]
        )
    )
    known = set(re.findall(r"[a-z0-9]+", f"{problem.title} {area}".lower()))
    source = " ".join([*problem.near, plain(text)]).lower()
    words = [w for w in re.findall(r"[a-z0-9_]{3,}", source) if w not in known]
    entry: dict[str, str | int] = {
        "t": problem.title,
        "u": problem.path.removesuffix(".md") + "/",
        "a": area,
        "y": "code" if problem.code else "problem",
        "k": " ".join(list(dict.fromkeys(words))[:SEARCH_WORDS]),
    }
    if messages:
        entry["q"] = " | ".join(m[:160] for m in messages[:6])
    return entry
