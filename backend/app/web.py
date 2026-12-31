"""Shared helpers for the server-rendered pages."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt
from markupsafe import Markup

from app.assets import asset
from app.config import get_settings
from app.markdown import sanitize_html

APP_DIR = Path(__file__).resolve().parent
CONTENT_DIR = APP_DIR.parent / "content"

templates = Jinja2Templates(directory=str(APP_DIR / "templates"))

# The main menu. Product pages sit under one "Product" menu so the header
# stays short; the rest are top-level links. NAV lists both, in menu order.
NAV_PRODUCT = (
    ("/features", "Features"),
    ("/one-place", "One place for your data"),
    ("/compare", "Compare"),
    ("/our-story", "Our story"),
)
NAV_MAIN = (
    ("/install", "Install"),
    ("/pricing", "Support & pricing"),
    ("/help/", "Help"),
    ("/contact", "Contact"),
)
NAV = NAV_PRODUCT + NAV_MAIN


def trusted_html(html: str) -> Markup:
    """Mark HTML that was sanitised before it was stored as safe to output."""
    return Markup(html)  # nosec B704 - callers pass sanitize_html() output only


templates.env.filters["trusted_html"] = trusted_html
# {{ asset("css/public.css") }}: an address that changes with the files.
templates.env.globals["asset"] = asset


def render(
    request: Request,
    template: str,
    context: dict[str, Any] | None = None,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> HTMLResponse:
    settings = get_settings()
    ctx: dict[str, Any] = {
        "nav": NAV,
        "nav_product": NAV_PRODUCT,
        "nav_main": NAV_MAIN,
        "path": request.url.path,
        "year": datetime.now(UTC).year,
        "public_base_url": settings.public_base_url,
        "turnstile_site_key": settings.turnstile_site_key,
        "source_repo": settings.source_repo,
        "legal_links": _legal_links(settings),
        # Sidebar counts for admin pages, set by app.admin_nav.admin_nav.
        "admin_nav": getattr(request.state, "admin_nav", None),
    }
    if context:
        ctx.update(context)
    return templates.TemplateResponse(
        request, template, ctx, status_code=status_code, headers=headers
    )


def _legal_links(settings: Any) -> list[tuple[str, str]]:
    from app.legal import live_pages  # app.legal imports this module

    return live_pages(settings)


def local_markdown(name: str) -> Markup:
    """Render one of the site's own Markdown pages from backend/content/.

    These are written for this site, so their links are used as written; the
    output is still sanitised like everything else.
    """
    path = CONTENT_DIR / f"{name}.md"
    text = path.read_text("utf-8")
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    return trusted_html(sanitize_html(md.render(text)))
