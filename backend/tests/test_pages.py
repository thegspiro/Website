from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app.assets import STATIC_URL, asset
from app.config import get_settings
from app.db import get_sessionmaker
from app.models import ContentItem, Release, ResponseTarget
from app.routes.public import SITEMAP_PATHS
from tests.helpers import HELP_CSP, SHA_A, clear_help, make_release

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _help(help_dir: Path):  # noqa: ANN202
    clear_help(help_dir)
    yield
    clear_help(help_dir)


PAGES = [
    "/",
    "/features",
    "/our-story",
    "/one-place",
    "/compare",
    "/install",
    "/faq",
    "/changelog",
    "/pricing",
    "/support-policy",
    "/accessibility",
]


@pytest.mark.parametrize("path", PAGES)
async def test_pages_render_before_any_sync(client, path: str) -> None:  # noqa: ANN001
    response = await client.get(path)
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "The Logbook" in response.text
    csp = response.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_home_shows_synced_content(client) -> None:  # noqa: ANN001
    async with get_sessionmaker()() as session:
        session.add(
            ContentItem(
                key="features_summary",
                source_path="README.md",
                title="Features",
                body_html="<ul><li>Modular Architecture</li></ul>",
            )
        )
        session.add(
            ContentItem(
                key="modules",
                source_path="README.md",
                title="Modules",
                body_html="",
                data={"modules": [{"title": "Event Management", "html": "<p>Events</p>"}]},
            )
        )
        session.add(
            Release(
                tag_name="v1",
                name="Release One",
                prerelease=False,
                html_url="",
                body_html="",
            )
        )
        await session.commit()
    home = await client.get("/")
    assert "Event Management" in home.text
    features = await client.get("/features")
    assert "Modular Architecture" in features.text
    assert "<p>Events</p>" in features.text


STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


@pytest.mark.parametrize("path", ["/", "/features", "/one-place", "/compare"])
async def test_page_pictures_exist_and_are_described(client, path: str) -> None:  # noqa: ANN001
    """Every screenshot and icon a page names is in the image folder.

    Guards against a renamed file in scripts/refresh_screenshots.py leaving a
    broken picture, and against a screenshot shipped without alt text.
    """
    html = (await client.get(path)).text
    images = re.findall(r"<img\b[^>]*>", html)
    assert images
    for tag in images:
        alt = re.search(r'\balt="([^"]*)"', tag)
        assert alt is not None, tag
        for url in re.findall(r"(/static/[^\s\"]+)", tag):
            assert (STATIC / url.removeprefix("/static/")).is_file(), url
        if "/img/screens/" in tag:
            assert len(alt.group(1)) > 20, tag
    icons = (STATIC / "img" / "icons.svg").read_text("utf-8")
    for name in set(re.findall(r"icons\.svg#([a-z0-9-]+)", html)):
        assert f'<symbol id="{name}"' in icons, name


async def test_compare_names_no_other_product(client) -> None:  # noqa: ANN001
    """The comparison is with "other applications" in general: no product or
    company is named, and the page says that products differ."""
    html = (await client.get("/compare")).text
    assert "Other applications" in html
    assert "Products differ" in html
    assert html.count("<tr>") == 1 + 7
    nav = html.split("</nav>", 1)[0]
    assert 'href="/compare"' in nav
    # The table can scroll sideways, so keyboard users can reach it.
    assert 'class="compare-scroll" tabindex="0" role="region"' in html


async def test_our_story_renders_local_markdown(client) -> None:  # noqa: ANN001
    response = await client.get("/our-story")
    assert "It miscounted" in response.text


async def test_accessibility_statement(client) -> None:  # noqa: ANN001
    response = await client.get("/accessibility")
    assert "<h1>Accessibility</h1>" in response.text
    assert "WCAG" in response.text and "Known limitations" in response.text
    assert 'href="/contact"' in response.text
    # Linked from every page's footer and listed in the sitemap.
    home = await client.get("/")
    assert '<a href="/accessibility">Accessibility</a>' in home.text
    sitemap = await client.get("/sitemap-site.xml")
    assert "/accessibility</loc>" in sitemap.text


async def test_unknown_page_is_404(client) -> None:  # noqa: ANN001
    response = await client.get("/no-such-page")
    assert response.status_code == 404
    assert "Page not found" in response.text


async def test_trailing_slash_of_own_page_redirects(client) -> None:  # noqa: ANN001
    response = await client.get("/faq/")
    assert response.status_code == 301
    assert response.headers["location"] == "/faq"


async def test_help_unavailable_before_first_build(client) -> None:  # noqa: ANN001
    response = await client.get("/help/")
    assert response.status_code == 503
    assert response.headers["retry-after"] == "300"


async def test_help_served_with_its_own_csp(client, help_dir: Path) -> None:  # noqa: ANN001
    make_release(
        help_dir,
        SHA_A,
        {
            "index.html": "<html>help home</html>",
            "docs/training/index.html": "training",
            "404.html": "help 404",
            "assets/javascripts/bundle.1a2b3c4d.min.js": "js",
        },
    )
    response = await client.get("/help/")
    assert response.status_code == 200
    assert "help home" in response.text
    assert response.headers["content-security-policy"] == HELP_CSP
    assert response.headers["cache-control"] == "no-cache"

    asset = await client.get("/help/assets/javascripts/bundle.1a2b3c4d.min.js")
    assert "immutable" in asset.headers["cache-control"]

    assert (await client.get("/help")).headers["location"] == "/help/"
    slash = await client.get("/help/docs/training")
    assert slash.status_code == 301 and slash.headers["location"] == "/help/docs/training/"

    missing = await client.get("/help/nope/")
    assert missing.status_code == 404 and "help 404" in missing.text

    traversal = await client.get("/help/..%2F..%2Fcsp")
    assert traversal.status_code == 404


async def test_old_docs_addresses_redirect_to_help(client, help_dir: Path) -> None:  # noqa: ANN001
    make_release(
        help_dir,
        SHA_A,
        {"index.html": "x", "docs/training/02-training/index.html": "t"},
    )
    response = await client.get("/docs/training/02-training/")
    assert response.status_code == 301
    assert response.headers["location"] == "/help/docs/training/02-training/"
    no_slash = await client.get("/docs/training/02-training")
    assert no_slash.headers["location"] == "/help/docs/training/02-training/"
    assert (await client.get("/docs/nothing/")).status_code == 404


async def test_help_pages_the_site_has_its_own_copy_of_redirect(  # noqa: ANN001
    client, help_dir: Path
) -> None:
    make_release(
        help_dir,
        SHA_A,
        {
            "index.html": "x",
            "faq/index.html": "f",
            "features/index.html": "f",
            "why/index.html": "w",
        },
    )
    for path, target in (
        ("/help/faq/", "/faq"),
        ("/help/faq", "/faq"),
        ("/help/features/index.html", "/features"),
        ("/help/why/", "/"),
    ):
        response = await client.get(path)
        assert response.status_code == 301, path
        assert response.headers["location"] == target, path
    # Other pages are served as before.
    assert (await client.get("/help/")).status_code == 200


async def test_static_assets(client) -> None:  # noqa: ANN001
    response = await client.get("/static/css/site.css")
    assert response.status_code == 200
    assert '@import url("tokens.css");' in response.text
    tokens = await client.get("/static/css/tokens.css")
    assert tokens.status_code == 200
    assert "--brand: #991b1b" in tokens.text


async def test_health(client) -> None:  # noqa: ANN001
    assert (await client.get("/healthz")).text == "ok"
    assert (await client.get("/readyz")).status_code == 200


async def test_robots_and_sitemap(client) -> None:  # noqa: ANN001
    base = get_settings().public_base_url
    robots = await client.get("/robots.txt")
    assert robots.status_code == 200
    assert robots.headers["content-type"].startswith("text/plain")
    for line in ("Disallow: /admin", "Disallow: /portal", "Disallow: /api/"):
        assert line in robots.text
    assert f"Sitemap: {base}/sitemap.xml" in robots.text

    index = await client.get("/sitemap.xml")
    assert index.status_code == 200
    assert index.headers["content-type"].startswith("application/xml")
    assert "<sitemapindex" in index.text
    assert re.findall(r"<loc>([^<]+)</loc>", index.text) == [f"{base}/sitemap-site.xml"]

    sitemap = await client.get("/sitemap-site.xml")
    assert sitemap.status_code == 200
    assert sitemap.headers["content-type"].startswith("application/xml")
    locs = re.findall(r"<loc>([^<]+)</loc>", sitemap.text)
    assert f"{base}/" in locs and f"{base}/pricing" in locs
    assert not any("/admin" in loc or "/portal" in loc for loc in locs)
    # Every listed page answers.
    for loc in locs:
        path = loc.removeprefix(base)
        if path != "/help/":
            assert (await client.get(path)).status_code == 200, path


async def test_sitemap_index_includes_the_help_sitemap(  # noqa: ANN001
    client, help_dir: Path
) -> None:
    base = get_settings().public_base_url
    make_release(help_dir, SHA_A, {"index.html": "x"})
    index = await client.get("/sitemap.xml")
    assert re.findall(r"<loc>([^<]+)</loc>", index.text) == [f"{base}/sitemap-site.xml"]
    make_release(help_dir, SHA_A, {"index.html": "x", "sitemap.xml": "<urlset/>"}, build=1)
    index = await client.get("/sitemap.xml")
    assert re.findall(r"<loc>([^<]+)</loc>", index.text) == [
        f"{base}/sitemap-site.xml",
        f"{base}/help/sitemap.xml",
    ]
    assert (await client.get("/help/sitemap.xml")).text == "<urlset/>"


async def test_pages_have_link_preview_tags(client) -> None:  # noqa: ANN001
    html = (await client.get("/pricing")).text
    title = "Fire department software support and pricing · The Logbook"
    assert f'<meta property="og:title" content="{title}">' in html
    description = re.search(r'<meta name="description" content="([^"]+)"', html)
    assert description and "quoted" in description.group(1)
    assert f'<meta property="og:description" content="{description.group(1)}">' in html
    assert 'property="og:image" content="' in html


async def test_support_policy_shows_the_response_targets(client) -> None:  # noqa: ANN001
    before = (await client.get("/support-policy")).text
    assert "set out in your support plan" in before
    assert "We aim to reply within" not in before
    async with get_sessionmaker()() as session:
        session.add_all(
            [ResponseTarget(priority="P1", hours=4), ResponseTarget(priority="P2", hours=1)]
        )
        await session.commit()
    after = (await client.get("/support-policy")).text
    assert "We aim to reply within" in after
    assert "4 hours" in after and "1 hour<" in after
    # P3 and P4 have no target set.
    assert after.count("As time allows") == 2
    assert 'href="/support-policy"' in (await client.get("/pricing")).text


async def test_menus_reach_every_page_without_script(client) -> None:  # noqa: ANN001
    """The wide menu and the phone menu both list every page, open with
    <details> (no script), and mark the current page, also on the Product
    menu when one of its pages is open. The one script on the page only
    closes an open menu on Escape or a click elsewhere."""
    from app.web import NAV

    html = (await client.get("/features")).text
    assert re.findall(r"<script\b[^>]*>", html) == [
        f'<script src="{asset("js/site-menu.js")}" defer>'
    ]
    assert (await client.get("/static/js/site-menu.js")).status_code == 200
    header = html.split("</header>", 1)[0]
    wide = header.split('class="site-nav nav-wide"', 1)[1].split("</nav>", 1)[0]
    phone = header.split('class="nav-phone-panel"', 1)[1].split("</nav>", 1)[0]
    for href, _label in NAV:
        assert f'href="{href}"' in wide, href
        assert f'href="{href}"' in phone, href
    assert '<details class="nav-group">' in wide
    assert '<summary class="is-current">Product' in wide
    assert wide.count('aria-current="page"') == 1
    assert 'href="/quote"' in wide and 'href="/quote"' in phone
    assert 'href="/portal/"' in phone

    pricing = (await client.get("/pricing")).text.split("</header>", 1)[0]
    assert '<summary class="is-current">' not in pricing
    assert '<a href="/pricing" aria-current="page">' in pricing


async def test_footer_groups_links(client) -> None:  # noqa: ANN001
    footer = (await client.get("/")).text.split('<footer class="site-footer">', 1)[1]
    for label in ("Product", "Get started", "More"):
        assert f'<nav aria-label="{label}">' in footer
    for href in ("/install", "/faq", "/changelog", "/support-policy", "/contact", "/portal/"):
        assert f'href="{href}"' in footer, href


async def test_home_and_pricing_are_visual(client) -> None:  # noqa: ANN001
    home = (await client.get("/")).text
    # The fire station, with a tappable room and a panel for each module.
    assert home.count('<svg class="station"') == 1
    assert home.count('class="room room-') == 6
    # "One entry, three places": three examples, each landing in three places.
    assert home.count('<div class="entry">') == 3
    assert home.count("/static/img/screens/clip-") == 9
    # The module picker's titles lead to sections that Features really has.
    features = (await client.get("/features")).text
    targets = re.findall(r'href="/features#(tour-[a-z]+)"', home)
    assert len(targets) == 6
    for target in targets:
        assert f'id="{target}"' in features
    assert '<section class="cta-band">' in home
    pricing = (await client.get("/pricing")).text
    assert pricing.count('<li class="tier') == 6
    assert pricing.count('<section class="rates">') == 3
    # Each tier says how it is priced and leads somewhere.
    prices = re.findall(r'<p class="tier-price">(.*?)</p>', pricing)
    assert [re.sub(r"</?b>", "", price) for price in prices] == [
        "Free",
        "From $380 one time",
        "From $1,000 one time",
        "$95 an hour",
        "$800 for 10 hours",
        "From $95 a month",
    ]


async def test_home_shows_the_overview_video(client) -> None:  # noqa: ANN001
    """The page asks YouTube for nothing until play is pressed: the overview is
    a named cover that links to it, and static/js/videos.js plays it in place
    from an address the page's own CSP lets it frame."""
    response = await client.get("/")
    html = response.text
    assert "<iframe" not in html
    assert not re.search(r'\bsrc(?:set)?="[^"]*(?:youtu|ytimg)', html)
    assert f'<script src="{asset("js/videos.js")}" defer></script>' in html
    # "Watch the video" jumps to the video itself, not to text above it.
    assert 'href="#overview"' in html
    cover = re.search(
        r'<div id="overview">\s*<div class="video">\s*'
        r'<a class="video-play" href="https://www\.youtube\.com/watch\?v=([A-Za-z0-9_-]{11})"',
        html,
    )
    assert cover is not None
    assert f'data-video="{cover.group(1)}"' in html
    assert "Play video: The Logbook overview" in html
    script = (STATIC / "js" / "videos.js").read_text("utf-8")
    assert "https://www.youtube-nocookie.com/embed/" in script
    # YouTube refuses to play for a page that sends no referrer.
    assert 'referrerPolicy = "strict-origin-when-cross-origin"' in script
    policy = dict(
        part.strip().split(" ", 1)
        for part in response.headers["content-security-policy"].split(";")
    )
    assert policy["frame-src"].split() == [
        "https://challenges.cloudflare.com",
        "https://www.youtube-nocookie.com",
    ]
    assert policy["script-src"] == "'self' https://challenges.cloudflare.com"


async def test_public_pages_have_their_own_title_and_description(client) -> None:  # noqa: ANN001
    """Search results show these, so no two pages share one."""
    titles, descriptions = [], []
    for path in SITEMAP_PATHS:
        if path == "/help/":
            continue
        html = (await client.get(path)).text
        titles.append(re.search(r"<title>([^<]+)</title>", html).group(1))
        descriptions.append(re.search(r'name="description" content="([^"]+)"', html).group(1))
    assert len(set(titles)) == len(titles)
    assert len(set(descriptions)) == len(descriptions)


async def test_faq_answers_buyers_before_the_synced_questions(client) -> None:  # noqa: ANN001
    async with get_sessionmaker()() as session:
        session.add(
            ContentItem(
                key="faq",
                source_path="docs-site/content/faq.md",
                title="FAQ",
                body_html="<h2>Signing in</h2>",
            )
        )
        await session.commit()
    html = (await client.get("/faq")).text
    assert html.index("What does it cost?") < html.index("Signing in")
    assert "Incident reporting is planned" in html
    assert 'href="/pricing"' in html


async def test_pricing_shows_starting_prices_and_their_limits(client) -> None:  # noqa: ANN001
    html = re.sub(r"</?b>", "", (await client.get("/pricing")).text)
    for price in (
        "From $380",
        "From $1,000",
        "$95 an hour",
        "$800 for 10 hours",
        "From $95 a month",
    ):
        assert price in html, price
    assert "your actual price may differ" in html
    assert "Waiting on your department, a vendor or anyone else" in html
    assert "not unlimited help" in html


async def test_reply_time_is_the_same_wherever_it_is_given(client) -> None:  # noqa: ANN001
    for path in ("/pricing", "/quote", "/thanks"):
        assert "within two business days" in (await client.get(path)).text, path


async def test_install_and_faq_say_it_is_a_release_candidate(client) -> None:  # noqa: ANN001
    """Remove with the wording once The Logbook has a final release."""
    for path in ("/install", "/faq"):
        assert "is a release candidate" in (await client.get(path)).text, path


async def test_home_pickers_match_the_stylesheet(client) -> None:  # noqa: ANN001
    """The module picker on Home works without a script: the stylesheets name
    each radio button, so a new one without its rules would never light its
    room or show its panel. Exactly one starts chosen."""
    html = (await client.get("/")).text
    css = (STATIC / "css" / "public.css").read_text("utf-8")
    station = (STATIC / "css" / "station.css").read_text("utf-8")
    radios = re.findall(r'<input[^>]*name="module"[^>]*>', html)
    assert len(radios) == 6
    assert sum(" checked" in tag for tag in radios) == 1
    for tag in radios:
        name = re.search(r'id="module-([a-z]+)"', tag).group(1)
        assert f'<label for="module-{name}">' in html
        assert f'class="station-room station-room-{name}" for="module-{name}"' in html
        assert f'class="room room-{name}"' in html
        assert f"module-panel-{name}" in html
        assert f'#module-{name}:checked ~ .module-tabs [for="module-{name}"]' in css
        assert re.search(rf"#module-{name}:checked ~ [^,{{]*\.module-panel-{name}\b", css)
        assert f"#module-{name}:focus-visible ~" in css
        assert f"#module-{name}:checked ~ .stage .room-{name} " in station
        assert f".station-room-{name} {{ clip-path: polygon(" in station
    # Keyboard focus has to scroll to the tabs, where the outline is. Without
    # the end line, the buttons would sit halfway down the whole section.
    assert ".modules > input { grid-row: 2 / 3; top: 50%;" in css


@pytest.mark.parametrize(
    ("x", "y", "expected"),
    [
        (19.0, 46.0, "members"),  # the desk
        (48.0, 11.0, "apparatus"),  # the painted name
        (67.0, 34.0, "apparatus"),  # the right-hand garage door
        (60.0, 43.0, "apparatus"),  # the engine's windshield
        (35.5, 36.0, "apparatus"),  # the engine's rear wheel
        (80.0, 37.0, "inventory"),  # the painted name
        (30.0, 48.0, "training"),  # the classroom screen
    ],
)
def test_a_tap_on_the_station_picks_the_room_drawn_there(x: float, y: float, expected: str) -> None:
    """Tap areas that reach into the room behind would open the wrong module.
    Points are percentages of the drawing; the last area that holds one wins."""
    css = (STATIC / "css" / "station.css").read_text("utf-8")
    picked = None
    for name, shape in re.findall(r"\.station-room-([a-z]+) \{ clip-path: polygon\(([^)]*)\)", css):
        points = [tuple(float(n) for n in re.findall(r"[\d.]+", pair)) for pair in shape.split(",")]
        inside = False
        for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1], strict=True):
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                inside = not inside
        if inside:
            picked = name
    assert picked == expected


def test_station_drawing_is_up_to_date() -> None:
    """The drawing, its pictures and station.css all come from the script."""
    script = Path(__file__).resolve().parents[2] / "scripts" / "draw_station.py"
    done = subprocess.run(
        [sys.executable, str(script), "--check"], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


async def test_public_pages_use_their_own_look_and_font(client) -> None:  # noqa: ANN001
    html = (await client.get("/")).text
    assert f'<link rel="stylesheet" href="{asset("css/public.css")}">' in html
    assert '<body class="site-look">' in html
    font = re.search(
        r'<link rel="preload" href="(/static/v-[0-9a-f]{12}/fonts/[^"]+)" as="font"', html
    )
    assert font is not None
    response = await client.get(font.group(1))
    assert response.status_code == 200
    assert response.headers["content-type"] == "font/woff2"
    chrome = (STATIC / "css" / "chrome.css").read_text("utf-8")
    assert f'url("..{font.group(1).removeprefix(STATIC_URL)}")' in chrome


def _cuts(name: str) -> dict:
    """A table of picture cuts in scripts/refresh_screenshots.py, read without
    running it (it needs Pillow, which the site doesn't)."""
    script = Path(__file__).resolve().parents[2] / "scripts" / "refresh_screenshots.py"
    for node in ast.parse(script.read_text("utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name:
            return ast.literal_eval(node.value)
    raise AssertionError(name)


async def test_app_pictures_have_a_phone_cut_and_true_sizes(
    client,
) -> None:  # noqa: ANN001
    """The sizes written in the page keep it from jumping as pictures load, so
    they have to be the ones the pictures were cut to."""
    html = (await client.get("/")).text
    for table, suffix in (("CROPS", ""), ("PHONE_CROPS", "-phone")):
        for name, (left, top, right, bottom) in _cuts(table).items():
            picture = f"/static/img/screens/crop-{name}{suffix}.webp"
            size = f'"{picture}" width="{right - left}" height="{bottom - top}"'
            assert size in html, picture
            assert (await client.get(picture)).status_code == 200


async def test_shared_links_show_the_station_picture(client) -> None:  # noqa: ANN001
    html = (await client.get("/")).text
    address = re.search(r'property="og:image" content="([^"]+)"', html).group(1)
    assert address.startswith(get_settings().public_base_url)
    picture = await client.get(address.removeprefix(get_settings().public_base_url))
    assert picture.status_code == 200
    # Its real size, from the PNG header, is the one the page gives.
    width, height = (int.from_bytes(picture.content[n : n + 4], "big") for n in (16, 20))
    assert f'og:image:width" content="{width}"' in html
    assert f'og:image:height" content="{height}"' in html


ADMIN_ADDRESSES = [
    "/admin",
    "/admin/sales",
    "/admin/quotations",
    "/admin/quotations/1",
    "/admin/follow-ups",
    "/admin/prices",
    "/admin/leads/new",
    "/admin/departments/1/history",
    "/admin/tickets/1",
]


@pytest.mark.parametrize("path", ADMIN_ADDRESSES)
async def test_trailing_slash_of_an_admin_page_redirects(client, path: str) -> None:  # noqa: ANN001
    response = await client.get(f"{path}/")
    assert response.status_code == 301
    assert response.headers["location"] == path


async def test_trailing_slash_of_a_form_address_is_not_a_page(client) -> None:  # noqa: ANN001
    assert (await client.get("/admin/sync/")).status_code == 404


@pytest.mark.parametrize("path", [*PAGES, "/quote", "/contact", "/robots.txt", "/sitemap.xml"])
async def test_pages_answer_head_like_get(client, path: str) -> None:  # noqa: ANN001
    response = await client.head(path)
    assert response.status_code == 200
    assert response.headers["content-type"] == (await client.get(path)).headers["content-type"]


async def test_health_checks_answer_head(client) -> None:  # noqa: ANN001
    assert (await client.head("/healthz")).status_code == 200
    assert (await client.head("/readyz")).status_code == 200
    assert (await client.head("/no-such-page")).status_code == 404
