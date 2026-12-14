from __future__ import annotations

import hashlib
import hmac
import re
from datetime import timedelta
from functools import partial
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import (
    PASSWORD_STAGE_MINUTES,
    audit,
    check_csrf,
    cookie_name,
    end_sessions,
    is_locked,
    load_session,
    register_failure,
    require_admin,
    start_session,
    utcnow,
    verify_totp,
)
from app.admin_nav import admin_nav
from app.config import Settings, get_settings
from app.db import get_session
from app.mail import outbox_status
from app.models import (
    CONTACT_STATUSES,
    REQUEST_STATUSES,
    AdminSession,
    AdminUser,
    ContactMessage,
    QuoteRequest,
    SyncState,
)
from app.ratelimit import get_redis, hit
from app.routes.admin_customers import tickets_waiting
from app.security import (
    check_form_token,
    client_ip,
    ip_hash,
    make_form_token,
    verify_password,
)
from app.support import PRIORITY_LABELS, hours_text, support_overview
from app.web import render
from app.worker import celery_app

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])

LOGIN_COOKIE = "lb_admin_form"
NO_STORE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"}
PAGE_SIZE = 50


def _set_session_cookie(response: Response, settings: Settings, token: str, max_age: int) -> None:
    response.set_cookie(
        cookie_name(settings),
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


# Where to go after signing in, e.g. the ticket an email linked to. Only
# plain admin page paths are kept, so this can never send anyone off-site.
NEXT_RE = re.compile(r"^/admin(/[A-Za-z0-9_-]+)+$")
NOT_NEXT = {"/admin/login", "/admin/mfa", "/admin/logout"}


def safe_next(value: object) -> str:
    text = str(value or "")
    if len(text) > 200 or not NEXT_RE.match(text) or text in NOT_NEXT:
        return ""
    return text


def _with_next(path: str, next_path: str) -> str:
    return f"{path}?{urlencode({'next': next_path})}" if next_path else path


def _login_page(
    request: Request,
    settings: Settings,
    template: str,
    problem: str = "",
    status: int = 200,
    *,
    next_path: str = "",
) -> Response:
    token = make_form_token(settings)
    response = render(
        request,
        template,
        {"form_token": token, "problem": problem, "next_path": next_path},
        status_code=status,
        headers=NO_STORE,
    )
    response.set_cookie(
        LOGIN_COOKIE,
        token,
        max_age=2 * 60 * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/admin",
    )
    return response


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, settings: Settings = Depends(get_settings)) -> Response:
    next_path = safe_next(request.query_params.get("next"))
    return _login_page(request, settings, "admin/login.html", next_path=next_path)


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    form = await request.form()
    next_path = safe_next(form.get("next"))
    page = partial(_login_page, next_path=next_path)
    if not check_form_token(settings, request.cookies.get(LOGIN_COOKIE), form.get("form_token")):
        return page(request, settings, "admin/login.html", "Your form expired. Try again.", 400)
    hashed_ip = ip_hash(client_ip(request, settings), settings)
    if not await hit(get_redis(), f"login:{hashed_ip}", settings.login_rate_limit_per_15min, 900):
        return page(
            request, settings, "admin/login.html", "Too many attempts. Wait 15 minutes.", 429
        )

    email = str(form.get("email") or "").strip().lower()[:254]
    password = str(form.get("password") or "")[:1024]
    user = (
        await session.execute(select(AdminUser).where(AdminUser.email == email))
    ).scalar_one_or_none()
    generic = "Incorrect email or password."
    if user is None or not user.is_active:
        verify_password(None, password)
        await audit(session, request, settings, "login_failed", None, email)
        await session.commit()
        return page(request, settings, "admin/login.html", generic, 401)
    if is_locked(user):
        await audit(session, request, settings, "login_locked", user.id)
        await session.commit()
        return page(request, settings, "admin/login.html", generic, 401)
    if not verify_password(user.password_hash, password):
        register_failure(user)
        await audit(session, request, settings, "login_failed", user.id)
        await session.commit()
        return page(request, settings, "admin/login.html", generic, 401)
    if not user.totp_enabled:
        logger.warning("admin {} has no authenticator enrolled; sign-in refused", user.id)
        await audit(session, request, settings, "login_no_mfa", user.id)
        await session.commit()
        return page(
            request,
            settings,
            "admin/login.html",
            "This account has no authenticator set up. Run create-admin on the server.",
            403,
        )

    await end_sessions(session, request, settings)
    token, _ = await start_session(
        session, user, "password", timedelta(minutes=PASSWORD_STAGE_MINUTES)
    )
    await audit(session, request, settings, "login_password_ok", user.id)
    await session.commit()
    response = RedirectResponse(_with_next("/admin/mfa", next_path), status_code=303)
    _set_session_cookie(response, settings, token, PASSWORD_STAGE_MINUTES * 60)
    return response


@router.get("/mfa", response_class=HTMLResponse)
async def mfa_page(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    next_path = safe_next(request.query_params.get("next"))
    if await load_session(session, request, settings, "password") is None:
        return RedirectResponse(_with_next("/admin/login", next_path), status_code=303)
    return _login_page(request, settings, "admin/mfa.html", next_path=next_path)


@router.post("/mfa", response_class=HTMLResponse)
async def mfa_submit(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    form = await request.form()
    next_path = safe_next(form.get("next"))
    page = partial(_login_page, next_path=next_path)
    if not check_form_token(settings, request.cookies.get(LOGIN_COOKIE), form.get("form_token")):
        return page(request, settings, "admin/mfa.html", "Your form expired. Try again.", 400)
    loaded = await load_session(session, request, settings, "password")
    if loaded is None:
        return RedirectResponse(_with_next("/admin/login", next_path), status_code=303)
    _, user = loaded
    hashed_ip = ip_hash(client_ip(request, settings), settings)
    if not await hit(get_redis(), f"mfa:{hashed_ip}", settings.login_rate_limit_per_15min, 900):
        return page(request, settings, "admin/mfa.html", "Too many attempts. Wait 15 minutes.", 429)
    # Lock the admin row so two requests racing with the same code are
    # serialised: the second sees the first's totp_last_step and is refused
    # as a replay. Re-check the password-stage session under the lock, since
    # the first request deletes it on success.
    user = (
        await session.execute(
            select(AdminUser)
            .where(AdminUser.id == user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if await load_session(session, request, settings, "password") is None:
        await session.rollback()
        return RedirectResponse(_with_next("/admin/login", next_path), status_code=303)
    if is_locked(user) or not verify_totp(settings, user, str(form.get("code") or "")[:16]):
        register_failure(user)
        await audit(session, request, settings, "mfa_failed", user.id)
        await session.commit()
        return page(request, settings, "admin/mfa.html", "That code did not work.", 401)

    # A new session token after the second factor, so the password-stage
    # cookie can never be promoted in place.
    await end_sessions(session, request, settings)
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = utcnow()
    token, _ = await start_session(
        session, user, "full", timedelta(hours=settings.admin_session_hours)
    )
    await audit(session, request, settings, "login_ok", user.id)
    await session.commit()
    response = RedirectResponse(next_path or "/admin", status_code=303)
    _set_session_cookie(response, settings, token, settings.admin_session_hours * 3600)
    response.delete_cookie(LOGIN_COOKIE, path="/admin")
    return response


@router.post("/logout")
async def logout(
    request: Request,
    auth: tuple[AdminSession, AdminUser] = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    admin_session, user = auth
    await check_csrf(request, admin_session)
    await end_sessions(session, request, settings)
    await audit(session, request, settings, "logout", user.id)
    await session.commit()
    response = RedirectResponse("/admin/login", status_code=303)
    response.delete_cookie(cookie_name(settings), path="/")
    return response


def _status_filter(value: str | None, allowed: tuple[str, ...]) -> str | None:
    return value if value in allowed else None


@router.get("", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    status: str | None = None,
    qpage: int = Query(default=1, ge=1, le=100000),
    cpage: int = Query(default=1, ge=1, le=100000),
    auth: tuple[AdminSession, AdminUser] = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    admin_session, user = auth
    quote_status = _status_filter(status, REQUEST_STATUSES)
    contact_status = _status_filter(status, CONTACT_STATUSES)

    # One extra row tells whether a next page exists. id breaks ties between
    # submissions in the same second so rows never shift between pages.
    quotes_q = (
        select(QuoteRequest)
        .order_by(QuoteRequest.created_at.desc(), QuoteRequest.id.desc())
        .offset((qpage - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE + 1)
    )
    contacts_q = (
        select(ContactMessage)
        .order_by(ContactMessage.created_at.desc(), ContactMessage.id.desc())
        .offset((cpage - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE + 1)
    )
    if status:
        quotes_q = quotes_q.where(QuoteRequest.status == (quote_status or "__none__"))
        contacts_q = contacts_q.where(ContactMessage.status == (contact_status or "__none__"))

    new_counts = {
        "quotes": (
            await session.execute(
                select(func.count()).select_from(QuoteRequest).where(QuoteRequest.status == "new")
            )
        ).scalar_one(),
        "contacts": (
            await session.execute(
                select(func.count())
                .select_from(ContactMessage)
                .where(ContactMessage.status == "new")
            )
        ).scalar_one(),
    }
    new_counts["tickets"] = await tickets_waiting(session)
    jobs = list((await session.execute(select(SyncState).order_by(SyncState.job))).scalars())
    quotes = list((await session.execute(quotes_q)).scalars())
    contacts = list((await session.execute(contacts_q)).scalars())
    return render(
        request,
        "admin/dashboard.html",
        {
            "user": user,
            "csrf_token": admin_session.csrf_token,
            "quotes": quotes[:PAGE_SIZE],
            "contacts": contacts[:PAGE_SIZE],
            "quote_pages": _pager(status, "qpage", qpage, len(quotes) > PAGE_SIZE, cpage=cpage),
            "contact_pages": _pager(status, "cpage", cpage, len(contacts) > PAGE_SIZE, qpage=qpage),
            "new_counts": new_counts,
            "jobs": jobs,
            "mail": await outbox_status(session, settings),
            "support": await support_overview(session, utcnow()),
            "priority_labels": PRIORITY_LABELS,
            "hours_text": hours_text,
            "status": status or "",
            "statuses": sorted(set(REQUEST_STATUSES) | set(CONTACT_STATUSES)),
        },
        headers=NO_STORE,
    )


def _pager(
    status: str | None, key: str, page: int, has_next: bool, **other: int
) -> dict[str, str | None]:
    """Previous/next links for one list, keeping the filter and the other list's page."""

    def link(target: int) -> str:
        params: dict[str, str | int] = {k: v for k, v in other.items() if v > 1}
        if status:
            params["status"] = status
        if target > 1:
            params[key] = target
        query = urlencode(sorted(params.items()))
        return f"/admin?{query}" if query else "/admin"

    return {
        "prev": link(page - 1) if page > 1 else None,
        "next": link(page + 1) if has_next else None,
    }


def record_version(item: Any) -> str:
    """A fingerprint of the editable fields, sent with the edit form.

    Saving compares it with the row as it is now, so a save from a tab opened
    before someone else's edit is refused instead of overwriting their notes.
    """
    raw = f"{item.status}\0{item.admin_notes}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


async def _get_or_404(session: AsyncSession, model: Any, item_id: int) -> Any:
    item = await session.get(model, item_id)
    if item is None:
        raise HTTPException(status_code=404)
    return item


@router.get("/quotes/{item_id}", response_class=HTMLResponse)
async def quote_detail(
    item_id: int,
    request: Request,
    auth: tuple[AdminSession, AdminUser] = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    admin_session, user = auth
    item = await _get_or_404(session, QuoteRequest, item_id)
    return render(
        request,
        "admin/quote.html",
        {
            "user": user,
            "item": item,
            "csrf_token": admin_session.csrf_token,
            "statuses": REQUEST_STATUSES,
            "version": record_version(item),
        },
        headers=NO_STORE,
    )


@router.get("/contacts/{item_id}", response_class=HTMLResponse)
async def contact_detail(
    item_id: int,
    request: Request,
    auth: tuple[AdminSession, AdminUser] = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    admin_session, user = auth
    item = await _get_or_404(session, ContactMessage, item_id)
    return render(
        request,
        "admin/contact.html",
        {
            "user": user,
            "item": item,
            "csrf_token": admin_session.csrf_token,
            "statuses": CONTACT_STATUSES,
            "version": record_version(item),
        },
        headers=NO_STORE,
    )


async def _update(
    request: Request,
    session: AsyncSession,
    settings: Settings,
    auth: tuple[AdminSession, AdminUser],
    model: Any,
    item_id: int,
    allowed: tuple[str, ...],
    kind: str,
) -> Response:
    admin_session, user = auth
    await check_csrf(request, admin_session)
    form = await request.form()
    new_status = str(form.get("status") or "")
    if new_status not in allowed:
        raise HTTPException(status_code=422, detail="Unknown status")
    item = (
        await session.execute(
            select(model)
            .where(model.id == item_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404)
    if not hmac.compare_digest(str(form.get("version") or ""), record_version(item)):
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "This request changed after you opened it. " "Reload it and make your change again."
            ),
        )
    item.status = new_status
    item.admin_notes = str(form.get("admin_notes") or "")[:10000]
    await audit(
        session, request, settings, f"{kind}_updated", user.id, f"{kind}:{item_id}:{new_status}"
    )
    await session.commit()
    return RedirectResponse(f"/admin/{kind}s/{item_id}", status_code=303)


@router.post("/quotes/{item_id}")
async def quote_update(
    item_id: int,
    request: Request,
    auth: tuple[AdminSession, AdminUser] = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _update(
        request, session, settings, auth, QuoteRequest, item_id, REQUEST_STATUSES, "quote"
    )


@router.post("/contacts/{item_id}")
async def contact_update(
    item_id: int,
    request: Request,
    auth: tuple[AdminSession, AdminUser] = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _update(
        request, session, settings, auth, ContactMessage, item_id, CONTACT_STATUSES, "contact"
    )


@router.post("/sync")
async def trigger_sync(
    request: Request,
    auth: tuple[AdminSession, AdminUser] = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    admin_session, user = auth
    await check_csrf(request, admin_session)
    celery_app.send_task("app.worker.sync_content_task")
    celery_app.send_task("app.worker.build_help_task")
    await audit(session, request, settings, "sync_requested", user.id)
    await session.commit()
    return RedirectResponse("/admin", status_code=303)
