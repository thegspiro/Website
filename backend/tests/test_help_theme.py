"""The website's look laid over the /help build (app.help_theme)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from app.config import get_settings
from app.help_theme import (
    BASE_CONFIG,
    FIND_JS,
    HELP_CSS,
    HELP_JS,
    HIDDEN_PAGES,
    MENU_JS,
    SEARCH_JS,
    STATIC_DIR,
    OverlayError,
    apply_overlay,
    bundle_css,
    filter_nav,
    fingerprint,
    overlay_files,
    render_chrome,
)
from app.help_theme.videos import LINKS_FILE, PAGE_SIZE, chapters, parse, split_videos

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

VIDEOS = """# Videos

Video walkthroughs are on their way.

<!--
Adding a video:

    !youtube VIDEO_ID Title shown to screen readers
-->

<!-- videos:begin (generated) -->

## Elections Deep Dive

!youtube ggghOhk67AM Who Can Vote

!youtube _mSMqeXZKQU Closing, Results & [Quorum]


## Quick Tips

!youtube-short TQhQRMcWh4g RSVP in 30 Seconds
<!-- videos:end -->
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
    version = hashlib.sha256(files["content/lb/help.css"].encode()).hexdigest()[:12]
    link = f"{{{{ 'lb/help.css' | url }}}}?v={version}"
    assert f'href="{link}"' in files["overrides/main.html"]
    version = hashlib.sha256(HELP_JS.read_bytes()).hexdigest()[:12]
    link = f"{{{{ 'lb/help-tasks.js' | url }}}}?v={version}"
    assert f'src="{link}"' in files["overrides/partials/lb-find.html"]
    assert fingerprint(files) == fingerprint(dict(files))
    changed = {**files, "overrides/main.html": files["overrides/main.html"] + " "}
    assert fingerprint(changed) != fingerprint(files)


def test_a_build_keeps_the_stylesheet_and_scripts_it_was_made_with() -> None:
    """The last build is served until the next one is ready, so it must not
    depend on files a deploy replaces."""
    files = overlay_files(get_settings())
    pages = "".join(text for name, text in files.items() if name.endswith(".html"))
    assert not re.search(r"/static/(css|js)/[a-z-]+\.(css|js)\"", pages)
    for script in (FIND_JS, HELP_JS, MENU_JS, SEARCH_JS):
        assert files[f"content/lb/{script.name}"] == script.read_text("utf-8")
    css = files["content/lb/help.css"]
    # The site's colours, header and footer are in it, not fetched beside it.
    assert "@import" not in css
    for part in ("tokens.css", "chrome.css"):
        assert (HELP_CSS.parent / part).read_text("utf-8").splitlines()[-2] in css
    fonts = re.findall(r'url\("([^"]+)"\)', css)
    assert fonts
    for font in fonts:
        assert (STATIC_DIR / font.removeprefix("/static/")).is_file()


def test_a_stylesheet_it_cannot_carry_whole_is_refused(tmp_path: Path) -> None:
    (tmp_path / "a.css").write_text('@import url("b.css");\n')
    (tmp_path / "b.css").write_text('@import url("https://example.com/c.css");\n')
    with pytest.raises(OverlayError):
        bundle_css(tmp_path / "a.css")


def test_help_bar_carries_the_sections_and_search_on_one_line() -> None:
    files = overlay_files(get_settings())
    bar = files["overrides/partials/header.html"]
    sections = bar.index('class="md-tabs__list"')
    assert sections < bar.index('include "partials/search.html"')
    # The theme's script hides elements marked this way on scroll.
    assert '<div class="md-tabs">' in bar
    # The theme's own, second line of sections is left out; the help home
    # page's heading and large search box still go in its place.
    assert "{% block tabs %}{% endblock %}" in files["overrides/main.html"]
    assert "data-lb-find" in files["overrides/partials/lb-find.html"]
    for page in ("home.html", "find.html"):
        assert 'include "partials/lb-find.html"' in files[f"overrides/{page}"]


def _docs_site(tmp_path: Path) -> Path:
    docs_site = tmp_path / "docs-site"
    (docs_site / "nav").mkdir(parents=True)
    (docs_site / "overrides").mkdir()
    (docs_site / "mkdocs.yml").write_text("site_name: The Logbook Docs\n")
    (docs_site / "nav" / "root.nav.yml").write_text(ROOT_NAV)
    (docs_site / "content").mkdir()
    (docs_site / "content" / "videos.md").write_text(VIDEOS)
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
    assert (docs_site / "content" / "lb" / "help.css").is_file()
    nav = (docs_site / "nav" / "root.nav.yml").read_text()
    assert "faq.md" not in nav and "Help home: index.md" in nav
    assert "      - videos/quick-tips.md\n" in nav
    assert (docs_site / "content" / "videos" / "quick-tips.md").is_file()


def test_the_logo_the_reference_index_shows_is_published(tmp_path: Path) -> None:
    docs_site = _docs_site(tmp_path)
    (tmp_path / "static").mkdir()
    (tmp_path / "static" / "logo.png").write_bytes(b"logo")
    apply_overlay(docs_site, overlay_files(get_settings()))
    assert (docs_site / "content" / "static" / "logo.png").read_bytes() == b"logo"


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


def test_videos_become_an_overview_and_a_page_per_playlist(tmp_path: Path) -> None:
    docs_site = _docs_site(tmp_path)
    assert split_videos(docs_site)
    content = docs_site / "content"

    cards = (content / "videos.md").read_text()
    assert "on their way" not in cards and "!youtube" not in cards
    assert "## [Elections Deep Dive](videos/elections-deep-dive.md)" in cards
    assert "[training guides](../../docs/training/README.md)" in cards
    assert "2 videos\n" in cards and "1 video\n" in cards
    assert "[Who Can Vote](videos/elections-deep-dive.md#v-ggghOhk67AM)" in cards

    page = (content / "videos" / "elections-deep-dive.md").read_text()
    assert "\n# Elections Deep Dive\n" in page
    assert "## Who Can Vote { #v-ggghOhk67AM }\n\n!youtube ggghOhk67AM Who Can Vote\n" in page
    # Shown as typed, not read as Markdown; the player line is untouched.
    assert "## Closing, Results &#38; &#91;Quorum&#93; {" in page
    assert "\n!youtube _mSMqeXZKQU Closing, Results & [Quorum]\n" in page
    assert "RSVP" not in page
    assert "lb-video--short" in (content / "videos" / "quick-tips.md").read_text()

    assert (docs_site / "nav" / "root.nav.yml").read_text() == ROOT_NAV.replace(
        "  - Videos: videos.md\n",
        "  - Videos:\n"
        "      - All playlists: videos.md\n"
        "      - videos/elections-deep-dive.md\n"
        "      - videos/quick-tips.md\n",
    )


def test_playlists_are_in_chapter_order(tmp_path: Path) -> None:
    docs_site = _docs_site(tmp_path)
    (docs_site / "content" / "videos.md").write_text(
        "# Videos\n"
        "## Elections\n!youtube ggghOhk67AM Voting\n!youtube _mSMqeXZKQU Results\n"
        "## Extras\n!youtube AAAAAAAAAAA Not in the list\n"
        "## Member Guide\n!youtube TQhQRMcWh4g Profile\n"
        "## Officer\n!youtube PAQM-Ibk_Gk Programs\n"
    )
    links = tmp_path / LINKS_FILE
    links.parent.mkdir()
    links.write_text(
        "file,youtube\n"
        "12-elections-06-results.mp4,_mSMqeXZKQU\n"
        "12-elections-03-voters.mp4,https://youtu.be/ggghOhk67AM?si=x\n"
        "6-member-07-profile.mp4,https://www.youtube.com/watch?feature=emb_rel_end&v=TQhQRMcWh4g\n"
        "05-officer-04-programs.mp4,PAQM-Ibk_Gk\n"
        "05-officer-05-next.mp4,\n"
    )
    assert chapters(tmp_path) == {
        "_mSMqeXZKQU": 12,
        "ggghOhk67AM": 12,
        "TQhQRMcWh4g": 6,
        "PAQM-Ibk_Gk": 5,
    }
    assert split_videos(docs_site)
    order = ["officer", "member-guide", "elections", "extras"]
    nav = (docs_site / "nav" / "root.nav.yml").read_text()
    cards = (docs_site / "content" / "videos.md").read_text()
    for text, form in ((nav, "- videos/{}.md"), (cards, "](videos/{}.md)\n")):
        places = [text.index(form.format(name)) for name in order]
        assert places == sorted(places)
    # Videos of one chapter keep the page's own order.
    page = (docs_site / "content" / "videos" / "elections.md").read_text()
    assert page.index("Voting") < page.index("Results")


def test_a_playlist_across_chapters_is_in_chapter_order() -> None:
    # Shorts are listed by file name, where "12a" comes before "8a".
    text = "## Quick Tips\n!youtube-short AAAAAAAAAAA Twelve\n!youtube-short BBBBBBBBBBB Eight\n"
    playlists = parse(text, {"AAAAAAAAAAA": 12, "BBBBBBBBBBB": 8})
    assert playlists is not None
    assert [video.title for video in playlists[0].videos] == ["Eight", "Twelve"]


def test_a_long_playlist_continues_on_further_pages() -> None:
    lines = [f"!youtube-short {n:011d} Tip {n}" for n in range(PAGE_SIZE * 2 + 1)]
    playlists = parse("# Videos\n\n## Quick Tips\n\n" + "\n\n".join(lines) + "\n")
    assert playlists is not None and len(playlists) == 1
    pages = playlists[0].pages
    assert [page.path for page in pages] == [
        "videos/quick-tips.md",
        "videos/quick-tips-page-2.md",
        "videos/quick-tips-page-3.md",
    ]
    assert [len(page.videos) for page in pages] == [PAGE_SIZE, PAGE_SIZE, 1]
    assert [video.line for video in playlists[0].videos] == lines


def test_playlists_with_the_same_address_get_their_own() -> None:
    playlists = parse("## A & B\n!youtube ggghOhk67AM One\n## A, B\n!youtube _mSMqeXZKQU Two\n")
    assert playlists is not None
    assert [p.pages[0].path for p in playlists] == ["videos/a-b.md", "videos/a-b-2.md"]


@pytest.mark.parametrize(
    "text",
    [
        "# Videos\n\nOn their way.\n",
        "# Videos\n\n!youtube ggghOhk67AM Before any heading\n",
        "# Videos\n\n## Elections\n\nSome [words](../../docs/README.md).\n",
        "# Videos\n\n## Elections\n\n!youtube tooshort Title\n",
        "# Videos\n\n## Nothing yet\n",
    ],
)
def test_a_videos_page_it_does_not_know_is_left_alone(tmp_path: Path, text: str) -> None:
    docs_site = _docs_site(tmp_path)
    (docs_site / "content" / "videos.md").write_text(text)
    assert not split_videos(docs_site)
    assert (docs_site / "content" / "videos.md").read_text() == text
    assert not (docs_site / "content" / "videos").exists()
    assert (docs_site / "nav" / "root.nav.yml").read_text() == ROOT_NAV


def test_help_has_the_public_pages_look() -> None:
    static = HELP_CSS.parent.parent
    # The theme's body carries the scheme attribute and takes no class.
    tokens = (static / "css" / "tokens.css").read_text("utf-8")
    assert tokens.count(".site-look,\n") == 2
    assert tokens.count("body[data-md-color-scheme],\n") == 2
    home = overlay_files(get_settings())["overrides/home.html"]
    picture = re.search(r'class="lb-help-hero__station" src="/static/([^"]+)"', home)
    assert picture and (static / picture.group(1)).is_file()


def test_search_index_waits_until_search_opens() -> None:
    """The guides' index is many megabytes. The script that holds the theme's
    request for it has to come before the theme's own script."""
    files = overlay_files(get_settings())
    main = files["overrides/main.html"]
    version = hashlib.sha256(SEARCH_JS.read_bytes()).hexdigest()[:12]
    held = main.index(f"<script src=\"{{{{ 'lb/help-search.js' | url }}}}?v={version}\"></script>")
    assert main.index("{% block scripts %}") < held < main.index("{{ super() }}", held)
    assert "search_index" in SEARCH_JS.read_text("utf-8")
    # The best matches it lists come from the script before it.
    assert main.index("'lb/help-find.js'") < held


def test_help_pages_close_the_site_menus_too() -> None:
    main = overlay_files(get_settings())["overrides/main.html"]
    version = hashlib.sha256(MENU_JS.read_bytes()).hexdigest()[:12]
    assert f"<script src=\"{{{{ 'lb/site-menu.js' | url }}}}?v={version}\" defer></script>" in main


def test_help_search_window_has_a_name() -> None:
    bar = overlay_files(get_settings())["overrides/partials/header.html"]
    assert 'aria-label="Search the guides"' in bar
    assert not re.search(r"<label[^>]*aria-label", bar)  # not allowed on a label
