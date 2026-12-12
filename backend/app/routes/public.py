from __future__ import annotations

from html import escape
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from loguru import logger
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings, get_settings
from app.db import get_session
from app.forms import ContactForm, QuoteForm, errors_by_field
from app.help_site import current_release
from app.legal import PAGES, is_live, legal_html, live_pages
from app.models import ContactMessage, ContentItem, QuoteRequest, Release
from app.ratelimit import get_redis, hit
from app.security import check_form_token, client_ip, ip_hash, make_form_token
from app.turnstile import verify_turnstile
from app.web import local_markdown, render

router = APIRouter()

FORM_COOKIE = "lb_form"
HONEYPOT_FIELD = "website"


async def _content(session: AsyncSession, *keys: str) -> dict[str, ContentItem]:
    rows = await session.execute(select(ContentItem).where(ContentItem.key.in_(keys)))
    return {item.key: item for item in rows.scalars()}


async def _latest_release(session: AsyncSession) -> Release | None:
    rows = await session.execute(
        select(Release)
        .where(Release.published_at.is_not(None))
        .order_by(Release.published_at.desc())
        .limit(1)
    )
    return rows.scalar_one_or_none()


# Pages listed in /sitemap.xml: the public pages people should find from a
# search. Forms' thank-you page, admin, the portal and the API are left out.
# The Terms and Privacy pages are added while they are live.
SITEMAP_PATHS = (
    "/",
    "/features",
    "/one-place",
    "/our-story",
    "/pricing",
    "/install",
    "/faq",
    "/changelog",
    "/quote",
    "/contact",
    "/help/",
)


@router.get("/robots.txt", include_in_schema=False)
async def robots(settings: Settings = Depends(get_settings)) -> Response:
    body = (
        "User-agent: *\n"
        "Disallow: /admin\n"
        "Disallow: /portal\n"
        "Disallow: /api/\n"
        "Disallow: /thanks\n"
        f"Sitemap: {settings.public_base_url}/sitemap.xml\n"
    )
    return PlainTextResponse(body, headers={"Cache-Control": "public, max-age=3600"})


def _xml(body: str) -> Response:
    return Response(
        '<?xml version="1.0" encoding="UTF-8"?>\n' + body,
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/sitemap.xml", include_in_schema=False)
async def sitemap(settings: Settings = Depends(get_settings)) -> Response:
    """A sitemap index: this site's pages, and the Help guides' own sitemap
    (built with them under /help/) while a Help build is published."""
    sitemaps = [f"{settings.public_base_url}/sitemap-site.xml"]
    release = current_release(settings)
    if release is not None and (release.site / "sitemap.xml").is_file():
        sitemaps.append(f"{settings.public_base_url}/help/sitemap.xml")
    entries = "".join(f"  <sitemap><loc>{escape(url)}</loc></sitemap>\n" for url in sitemaps)
    return _xml(
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}</sitemapindex>\n"
    )


@router.get("/sitemap-site.xml", include_in_schema=False)
async def site_sitemap(settings: Settings = Depends(get_settings)) -> Response:
    urls = "".join(
        f"  <url><loc>{escape(settings.public_base_url + path)}</loc></url>\n"
        for path in (*SITEMAP_PATHS, *(path for path, _ in live_pages(settings)))
    )
    return _xml(
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' f"{urls}</urlset>\n"
    )


@router.get("/", response_class=HTMLResponse)
async def home(request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    content = await _content(session, "features_summary", "modules", "repo_stats")
    modules = content.get("modules")
    module_titles = [m["title"] for m in (modules.data or {}).get("modules", [])] if modules else []
    return render(
        request,
        "home.html",
        {
            "features": content.get("features_summary"),
            "module_titles": module_titles,
            "stats": (content["repo_stats"].data if "repo_stats" in content else None),
            "latest": await _latest_release(session),
        },
    )


@router.get("/features", response_class=HTMLResponse)
async def features(request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    content = await _content(session, "features_summary", "modules")
    modules = content.get("modules")
    return render(
        request,
        "features.html",
        {
            "features": content.get("features_summary"),
            "core": modules,
            "modules": (modules.data or {}).get("modules", []) if modules else [],
        },
    )


@router.get("/our-story", response_class=HTMLResponse)
async def our_story(request: Request) -> Response:
    return render(request, "story.html", {"body": local_markdown("our-story")})


@router.get("/one-place", response_class=HTMLResponse)
async def one_place(request: Request) -> Response:
    return render(request, "one_place.html", {"body": local_markdown("one-place")})


@router.get("/install", response_class=HTMLResponse)
async def install(request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    content = await _content(session, "install")
    return render(request, "synced_page.html", {"item": content.get("install"), "kind": "install"})


@router.get("/faq", response_class=HTMLResponse)
async def faq(request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    content = await _content(session, "faq")
    return render(request, "synced_page.html", {"item": content.get("faq"), "kind": "faq"})


@router.get("/changelog", response_class=HTMLResponse)
async def changelog(request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    rows = await session.execute(select(Release).order_by(Release.published_at.desc()).limit(20))
    content = await _content(session, "repo_stats")
    return render(
        request,
        "changelog.html",
        {
            "releases": list(rows.scalars()),
            "stats": (content["repo_stats"].data if "repo_stats" in content else None),
        },
    )


@router.get("/pricing", response_class=HTMLResponse)
async def pricing(request: Request) -> Response:
    return render(request, "pricing.html")


@router.get("/support", response_class=HTMLResponse)
async def support() -> Response:
    return RedirectResponse("/pricing", status_code=301)


# --- forms ------------------------------------------------------------------


def _form_response(
    request: Request,
    settings: Settings,
    template: str,
    context: dict[str, Any],
    status_code: int = 200,
) -> Response:
    token = make_form_token(settings)
    response = render(
        request,
        template,
        {**context, "form_token": token},
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )
    response.set_cookie(
        FORM_COOKIE,
        token,
        max_age=2 * 60 * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return response


async def _guard(request: Request, settings: Settings, form: Any) -> tuple[str | None, str]:
    """Shared checks for both forms. Returns (problem, ip_hash)."""
    ip = client_ip(request, settings)
    hashed = ip_hash(ip, settings)
    if not check_form_token(settings, request.cookies.get(FORM_COOKIE), form.get("form_token")):
        return "Your form expired. Please send it again.", hashed
    if not await hit(get_redis(), f"form:{hashed}", settings.form_rate_limit_per_hour, 3600):
        return (
            "Too many messages from your network in the last hour. Please try again later.",
            hashed,
        )
    if not await verify_turnstile(settings, form.get("cf-turnstile-response"), ip):
        return "We could not confirm you are not a bot. Please try again.", hashed
    return None, hashed


@router.get("/quote", response_class=HTMLResponse)
async def quote_form(request: Request, settings: Settings = Depends(get_settings)) -> Response:
    return _form_response(request, settings, "quote.html", {"values": {}, "errors": {}})


@router.post("/quote", response_class=HTMLResponse)
async def quote_submit(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    form = await request.form()
    values: dict[str, Any] = {
        k: str(form.get(k) or "") for k in QuoteForm.model_fields if k != "services"
    }
    values["services"] = [str(v) for v in form.getlist("services")]
    if form.get(HONEYPOT_FIELD):
        logger.info("quote form: honeypot filled, dropped")
        return RedirectResponse("/thanks", status_code=303)
    problem, hashed = await _guard(request, settings, form)
    if problem:
        return _form_response(
            request,
            settings,
            "quote.html",
            {"values": values, "errors": {}, "problem": problem},
            400,
        )
    try:
        data = QuoteForm.model_validate(values)
    except ValidationError as exc:
        return _form_response(
            request,
            settings,
            "quote.html",
            {"values": values, "errors": errors_by_field(exc)},
            422,
        )
    record = QuoteRequest(**data.model_dump(), ip_hash=hashed, status="new")
    session.add(record)
    await session.commit()
    logger.info("quote request {} stored", record.id)
    return RedirectResponse("/thanks", status_code=303)


@router.get("/contact", response_class=HTMLResponse)
async def contact_form(request: Request, settings: Settings = Depends(get_settings)) -> Response:
    return _form_response(request, settings, "contact.html", {"values": {}, "errors": {}})


@router.post("/contact", response_class=HTMLResponse)
async def contact_submit(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    form = await request.form()
    values = {k: str(form.get(k) or "") for k in ContactForm.model_fields}
    if form.get(HONEYPOT_FIELD):
        logger.info("contact form: honeypot filled, dropped")
        return RedirectResponse("/thanks", status_code=303)
    problem, hashed = await _guard(request, settings, form)
    if problem:
        return _form_response(
            request,
            settings,
            "contact.html",
            {"values": values, "errors": {}, "problem": problem},
            400,
        )
    try:
        data = ContactForm.model_validate(values)
    except ValidationError as exc:
        return _form_response(
            request,
            settings,
            "contact.html",
            {"values": values, "errors": errors_by_field(exc)},
            422,
        )
    record = ContactMessage(**data.model_dump(), ip_hash=hashed, status="new")
    session.add(record)
    await session.commit()
    logger.info("contact message {} stored", record.id)
    return RedirectResponse("/thanks", status_code=303)


@router.get("/thanks", response_class=HTMLResponse)
async def thanks(request: Request) -> Response:
    return render(request, "thanks.html")


async def _legal_page(request: Request, settings: Settings, name: str) -> Response:
    if not is_live(settings, name):
        # Same answer as any unknown address until the page is approved.
        raise StarletteHTTPException(status_code=404)
    return render(request, "legal.html", {"title": PAGES[name], "body": legal_html(name)})


@router.api_route("/terms", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def terms(request: Request, settings: Settings = Depends(get_settings)) -> Response:
    return await _legal_page(request, settings, "terms")


@router.api_route("/privacy", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def privacy(request: Request, settings: Settings = Depends(get_settings)) -> Response:
    return await _legal_page(request, settings, "privacy")
