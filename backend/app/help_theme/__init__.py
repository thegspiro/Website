"""The website's look for /help, laid over The Logbook's docs-site build.

/help is built by The Logbook's own docs-site/build.sh from a fresh clone (see
app.help_site). Before that script runs, apply_overlay() changes the clone's
docs-site, never the source repository, so that the help pages carry the
website's header and footer and read as part of the site:

- overrides/ (Material templates) is copied over docs-site/overrides/: the
  website's header and footer around every page, a help bar with search in
  place of Material's header, and a plain help home page.
- The website's own _site_header.html and _site_footer.html are rendered here
  and written beside them, so the menus always match the rest of the site.
- The stylesheet and scripts those pages use are published with them, in
  /help/lb/, so a build keeps working after a deploy changes the website's.
- docs-site/mkdocs.yml becomes mkdocs.base.yml, and a small mkdocs.yml that
  inherits it renames the site and turns off the light/dark switch.
- The tabs for pages the website has its own copy of (Features, Why The
  Logbook, FAQ) are dropped; their /help addresses redirect to the website's
  pages (HIDDEN_PAGES, used by app.routes.help).
- The one long Videos page becomes a page of playlists and a page for each
  (see videos.py).
- The logo the reference index shows is published with the pages.
- The guides, the wiki and the reference pages are brought together under a page
  for each subject, with new menus. Each task in the training guides and each
  problem in the troubleshooting pages gets a short page of its own (see
  library.py, tasks.py and problems.py).

fingerprint() names this overlay, this code included, so a change to it
rebuilds /help even when the source repository has not changed.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from loguru import logger

from app.config import Settings
from app.help_theme.library import arrange
from app.help_theme.videos import split_videos

OVERRIDES_DIR = Path(__file__).resolve().parent / "overrides"
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
# The look of the pages, linked by overrides/main.html.
HELP_CSS = STATIC_DIR / "css" / "help.css"
# The large search box, linked by overrides/partials/lb-find.html.
HELP_JS = STATIC_DIR / "js" / "help-tasks.js"
# Finds the page that answers what was typed, for that box and the help bar's.
FIND_JS = STATIC_DIR / "js" / "help-find.js"
# Loads the guides' search index only once search opens, and closes the site
# header's menus. Both are linked by overrides/main.html.
SEARCH_JS = STATIC_DIR / "js" / "help-search.js"
MENU_JS = STATIC_DIR / "js" / "site-menu.js"
# Where a build keeps its own copies of the files above, under /help/. After a
# deploy the last build is served until the next one is ready; with its own
# copies it keeps the look its pages were written for in the meantime.
ASSETS = "lb"
SITE_NAME = "The Logbook Help"
BASE_CONFIG = "mkdocs.base.yml"
LOGO = Path("static/logo.png")

# /help pages the website has its own copy of: help address -> website page.
# Their tabs are removed; the pages are still built, because other guides
# link to them, and app.routes.help redirects their addresses here.
HIDDEN_PAGES = {
    "features": "/features",
    "why": "/",
    "faq": "/faq",
}
# The first tab, renamed so it is not confused with the website's home page.
HOME_TAB = "Help home"

CONFIG = f"""# Written by the website's /help build (thegspiro/Website,
# backend/app/help_theme). The Logbook's own configuration is {BASE_CONFIG};
# this changes only what the website needs.
INHERIT: {BASE_CONFIG}
site_name: {SITE_NAME}
theme:
  # One scheme and no switch: the help pages follow the device's setting,
  # like the rest of the site (see overrides/main.html).
  palette:
    scheme: default
    primary: custom
    accent: custom
  # The docs' own list, but for navigation.sections: with a subject's pages in
  # the side menu, only the open subject shows its own. navigation.prune
  # leaves the closed ones out of each page, which keeps the pages small.
  features:
    - navigation.tabs
    - navigation.indexes
    - navigation.prune
    - navigation.top
    - navigation.footer
    - search.suggest
    - search.highlight
    - content.code.copy
    - toc.follow
"""

_CSS_IMPORT_RE = re.compile(r'@import url\("([a-z-]+\.css)"\);')
_NAV_ENTRY_RE = re.compile(r"^(\s*-\s*)([^:\n]+?)(\s*:\s*)([A-Za-z0-9_./-]+\.md)\s*$")


class OverlayError(RuntimeError):
    pass


def render_chrome(settings: Settings) -> dict[str, str]:
    """The website's header and footer, as the /help build will carry them.

    Rendered with the same templates and menus as every other page, with
    "Help" as the current section. Wrapped in {% raw %} because MkDocs reads
    them as templates too.
    """
    from app.web import NAV_MAIN, NAV_PRODUCT, _legal_links, templates

    context = {
        "nav_product": NAV_PRODUCT,
        "nav_main": NAV_MAIN,
        "path": "/help/",
        "source_repo": settings.source_repo,
        "legal_links": _legal_links(settings),
    }
    out = {}
    for name, template in (
        ("lb-site-header.html", "_site_header.html"),
        ("lb-site-footer.html", "_site_footer.html"),
    ):
        html = templates.env.get_template(template).render(context).strip()
        if "{% endraw %}" in html:
            raise OverlayError(f"{template} cannot be carried into /help")
        out[f"overrides/partials/{name}"] = "{% raw %}\n" + html + "\n{% endraw %}\n"
    return out


def bundle_css(path: Path) -> str:
    """A stylesheet with the ones it imports written in, for a /help build to
    keep. Its pictures and fonts are still the website's, under /static/."""
    css = _CSS_IMPORT_RE.sub(
        lambda match: (path.parent / match.group(1)).read_text("utf-8"), path.read_text("utf-8")
    )
    if "@import" in css:
        raise OverlayError(f"{path.name} imports a stylesheet that cannot be carried into /help")
    return css.replace('url("../', 'url("/static/')


def overlay_files(settings: Settings) -> dict[str, str]:
    """Every file the overlay writes, by its path under docs-site/."""
    files = {
        f"overrides/{path.relative_to(OVERRIDES_DIR).as_posix()}": path.read_text("utf-8")
        for path in sorted(OVERRIDES_DIR.rglob("*.html"))
    }
    # Browsers and Cloudflare may keep these. Their addresses change with their
    # content, so new pages are never drawn with an old copy.
    for page, path in (
        ("overrides/main.html", HELP_CSS),
        ("overrides/main.html", FIND_JS),
        ("overrides/main.html", SEARCH_JS),
        ("overrides/main.html", MENU_JS),
        ("overrides/partials/lb-find.html", HELP_JS),
    ):
        text = bundle_css(path) if path.suffix == ".css" else path.read_text("utf-8")
        name = f"{ASSETS}/{path.name}"
        link = f"{{{{ '{name}' | url }}}}"
        if link not in files[page]:
            raise OverlayError(f"{page} does not link {name}")
        version = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
        files[page] = files[page].replace(link, f"{link}?v={version}")
        files[f"content/{name}"] = text
    files.update(render_chrome(settings))
    files["mkdocs.yml"] = CONFIG
    return files


def fingerprint(files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    # What the code does to the clone (the tabs, the Videos pages) is part of
    # the overlay as much as the files are.
    for path in sorted(Path(__file__).resolve().parent.glob("*.py")):
        digest.update(path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    for name in sorted(files):
        digest.update(name.encode("utf-8") + b"\0" + files[name].encode("utf-8") + b"\0")
    return digest.hexdigest()[:16]


def filter_nav(text: str) -> str:
    """Drop the tabs of HIDDEN_PAGES and rename the home tab.

    Works line by line on the top-level nav file, so a layout it does not
    recognise is left as it is rather than broken.
    """
    hidden = {f"{name}.md" for name in HIDDEN_PAGES}
    lines = []
    for line in text.splitlines(keepends=True):
        match = _NAV_ENTRY_RE.match(line.rstrip("\n"))
        if match and match.group(4) in hidden:
            continue
        if match and match.group(4) == "index.md":
            line = f"{match.group(1)}{HOME_TAB}{match.group(3)}{match.group(4)}\n"
        lines.append(line)
    return "".join(lines)


def apply_overlay(docs_site: Path, files: dict[str, str]) -> None:
    """Lay the overlay over a fresh clone's docs-site directory."""
    config = docs_site / "mkdocs.yml"
    base = docs_site / BASE_CONFIG
    if not config.is_file():
        raise OverlayError("docs-site has no mkdocs.yml")
    if base.exists():
        raise OverlayError(f"docs-site already has a {BASE_CONFIG}")
    shutil.move(config, base)
    for rel, text in files.items():
        target = (docs_site / rel).resolve()
        if not target.is_relative_to(docs_site.resolve()):
            raise OverlayError(f"overlay path outside docs-site: {rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, "utf-8")
    # docs/README.md shows the logo from the repository's static/, which the
    # docs' own build does not publish. content/ is served from /help/.
    logo = docs_site.parent / LOGO
    if logo.is_file():
        published = docs_site / "content" / LOGO
        published.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(logo, published)
    nav = docs_site / "nav" / "root.nav.yml"
    if nav.is_file():
        nav.write_text(filter_nav(nav.read_text("utf-8")), "utf-8")
    if not split_videos(docs_site):
        logger.warning("help build: videos.md is not a list of playlists; published as one page")
    if not arrange(docs_site):
        logger.warning("help build: no tasks found in the training guides; published as they are")
