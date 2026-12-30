from __future__ import annotations

from datetime import datetime, timedelta, timezone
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
from app.forms import CONTACT_EMPTY, QUOTE_EMPTY, ContactForm, QuoteForm, errors_by_field
from app.help_site import current_release
from app.install_guide import split_guide
from app.legal import PAGES, is_live, legal_html, live_pages
from app.mail import notify_new_request
from app.models import SERVICE_CHOICES, ContactMessage, ContentItem, QuoteRequest, Release
from app.ratelimit import get_redis, hit
from app.security import check_form_token, client_ip, ip_hash, make_form_token
from app.support import PRIORITY_LABELS, response_targets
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
    "/compare",
    "/pricing",
    "/support-policy",
    "/install",
    "/faq",
    "/changelog",
    "/quote",
    "/contact",
    "/accessibility",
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


SECURITY_TXT_DAYS = 180


@router.get("/.well-known/security.txt", include_in_schema=False)
async def security_txt(settings: Settings = Depends(get_settings)) -> Response:
    """RFC 9116. Served only once SECURITY_CONTACT is set. Expires is always
    six months ahead, so the file never goes stale while the site runs."""
    contact = settings.security_contact
    if not contact:
        raise StarletteHTTPException(status_code=404)
    if not contact.startswith("https://"):
        contact = f"mailto:{contact}"
    expires = (datetime.now(timezone.utc) + timedelta(days=SECURITY_TXT_DAYS)).replace(
        microsecond=0
    )
    body = (
        f"Contact: {contact}\n"
        f"Expires: {expires.isoformat().replace('+00:00', 'Z')}\n"
        "Preferred-Languages: en\n"
        f"Canonical: {settings.public_base_url}/.well-known/security.txt\n"
    )
    return PlainTextResponse(body, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/security.txt", include_in_schema=False)
async def security_txt_legacy(settings: Settings = Depends(get_settings)) -> Response:
    if not settings.security_contact:
        raise StarletteHTTPException(status_code=404)
    return RedirectResponse("/.well-known/security.txt", status_code=301)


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


@router.get("/accessibility", response_class=HTMLResponse)
async def accessibility(request: Request) -> Response:
    return render(request, "accessibility.html", {"body": local_markdown("accessibility")})


@router.get("/one-place", response_class=HTMLResponse)
async def one_place(request: Request) -> Response:
    return render(request, "one_place.html", {"body": local_markdown("one-place")})


# The comparison never names another product. Each answer about The Logbook
# follows from its MIT License, public code and self-hosted design; each
# answer about other applications describes the hosted subscription model in
# general, and the page says that products differ.
COMPARE_ROWS = (
    (
        "hard-drive",
        "Where do your records live?",
        "In your own database, on your own server or cloud account.",
        "On the vendor's servers.",
    ),
    (
        "receipt",
        "What does the software cost?",
        "Nothing. There is no fee per member, station or module. You pay only for "
        "hosting and any support you choose.",
        "A recurring subscription. How it is priced varies by vendor.",
    ),
    (
        "code",
        "Can you see how it works?",
        "Yes. All of the source code is public, and anyone can review or audit it.",
        "Usually not. The code is private to the vendor.",
    ),
    (
        "puzzle",
        "Which features do you get?",
        "Every module. Switch each one on or off to fit your department.",
        "Depends on the plan you buy.",
    ),
    (
        "door-open",
        "What if you want to leave?",
        "Nothing to cancel. You already have the database and the software.",
        "Depends on the vendor's export tools and contract.",
    ),
    (
        "git-pull-request",
        "Who decides what changes?",
        "Anyone can suggest a change on GitHub and see what is being worked on.",
        "The vendor, on its own roadmap.",
    ),
    (
        "lock",
        "What if the company behind it closes?",
        "The software keeps running on your server, and the code stays public.",
        "Depends on the vendor's plans for that case.",
    ),
)

COMPARE_TRADEOFFS = (
    (
        "server",
        "Someone runs the server",
        "With a hosted service, the vendor does this. The Logbook runs on a computer "
        "you already have, such as an Unraid server, or on a cloud server. We can "
        "set it up for you.",
    ),
    (
        "refresh-cw",
        "Updates are your call",
        "Nothing changes until you say so, but someone has to apply updates. A "
        "support plan includes upgrade help as new versions ship.",
    ),
    (
        "database",
        "Backups are your job",
        "Hosted services back up for you. The Logbook's guides cover backups, and "
        "we can set them up and check that they restore.",
    ),
    (
        "headset",
        "Support is separate",
        "Community help on GitHub is free. If you want a person who answers within "
        "a set time, choose a support plan.",
    ),
)

COMPARE_QUESTIONS = (
    "Can we get a full copy of all our records, in a standard format, at any time?",
    "What happens to our records if we cancel, or if you close?",
    "Does the price go up as we add members or stations?",
    "Which features cost extra?",
    "Where are our records stored, and who can see them?",
    "Can someone outside your company review how the software protects our data?",
)


@router.get("/compare", response_class=HTMLResponse)
async def compare(request: Request) -> Response:
    return render(
        request,
        "compare.html",
        {
            "rows": COMPARE_ROWS,
            "tradeoffs": COMPARE_TRADEOFFS,
            "questions": COMPARE_QUESTIONS,
        },
    )


@router.get("/install", response_class=HTMLResponse)
async def install(request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    content = await _content(session, "install")
    item = content.get("install")
    intro, sections = split_guide(item.body_html) if item else ("", [])
    return render(
        request,
        "synced_page.html",
        {"item": item, "kind": "install", "intro": intro, "sections": sections},
    )


@router.get("/faq", response_class=HTMLResponse)
async def faq(request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    content = await _content(session, "faq")
    return render(
        request,
        "synced_page.html",
        {"item": content.get("faq"), "kind": "faq", "buyer_faq": local_markdown("buyer-faq")},
    )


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


# How a request moves, for the support policy page.
SUPPORT_STEPS = (
    (
        "message-square",
        "Open a ticket",
        "Sign in to the support portal and describe the problem. Attach screenshots or "
        "files if they help.",
    ),
    (
        "shield-check",
        "We set a priority",
        "We read it and set its priority. If we need to know more, we ask in the ticket.",
    ),
    (
        "wrench",
        "We work on it",
        "Replies and files stay together on the ticket, so nothing gets lost in email.",
    ),
    (
        "check",
        "Resolved",
        "We mark it resolved. Reply to reopen it if the problem comes back.",
    ),
)

# What each priority means. Departments don't choose it; support sets it.
SUPPORT_PRIORITIES = (
    ("P1", "The Logbook is down, or nobody can sign in."),
    ("P2", "Part of The Logbook is not working and there is no way around it."),
    ("P3", "A question, or a problem that has a way around it."),
    ("P4", "A suggestion or a small change that can wait."),
)


@router.get("/support-policy", response_class=HTMLResponse)
async def support_policy(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Response:
    targets = await response_targets(session)
    return render(
        request,
        "support_policy.html",
        {
            "steps": SUPPORT_STEPS,
            "priorities": [(p, PRIORITY_LABELS[p], text) for p, text in SUPPORT_PRIORITIES],
            "targets": targets,
        },
    )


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
        return "We couldn't confirm that you're not a bot. Please try again.", hashed
    return None, hashed


@router.get("/quote", response_class=HTMLResponse)
async def quote_form(
    request: Request, service: str = "", settings: Settings = Depends(get_settings)
) -> Response:
    # The pricing cards link here with the kind of help already chosen. An
    # unknown value is ignored.
    values = {"services": [service]} if service in SERVICE_CHOICES else {}
    return _form_response(request, settings, "quote.html", {"values": values, "errors": {}})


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
            {"values": values, "errors": errors_by_field(exc, QUOTE_EMPTY)},
            422,
        )
    record = QuoteRequest(**data.model_dump(), ip_hash=hashed, status="new")
    session.add(record)
    await session.flush()
    await notify_new_request(session, settings, "quote", record.id, data.department_name)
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
            {"values": values, "errors": errors_by_field(exc, CONTACT_EMPTY)},
            422,
        )
    record = ContactMessage(**data.model_dump(), ip_hash=hashed, status="new")
    session.add(record)
    await session.flush()
    await notify_new_request(
        session, settings, "contact", record.id, data.organization or data.name
    )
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
