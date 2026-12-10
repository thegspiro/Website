from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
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
from app.config import Settings, get_settings
from app.db import get_session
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
from app.security import (
    check_form_token,
    client_ip,
    ip_hash,
    make_form_token,
    verify_password,
)
from app.web import render
from app.worker import celery_app

router = APIRouter(prefix="/admin")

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


def _login_page(
    request: Request, settings: Settings, template: str, problem: str = "", status: int = 200
) -> Response:
    token = make_form_token(settings)
    response = render(
        request,
        template,
        {"form_token": token, "problem": problem},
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
    return _login_page(request, settings, "admin/login.html")


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    form = await request.form()
    if not check_form_token(settings, request.cookies.get(LOGIN_COOKIE), form.get("form_token")):
        return _login_page(
            request, settings, "admin/login.html", "Your form expired. Try again.", 400
        )
    hashed_ip = ip_hash(client_ip(request, settings), settings)
    if not await hit(get_redis(), f"login:{hashed_ip}", settings.login_rate_limit_per_15min, 900):
        return _login_page(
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
        return _login_page(request, settings, "admin/login.html", generic, 401)
    if is_locked(user):
        await audit(session, request, settings, "login_locked", user.id)
        await session.commit()
        return _login_page(request, settings, "admin/login.html", generic, 401)
    if not verify_password(user.password_hash, password):
        register_failure(user)
        await audit(session, request, settings, "login_failed", user.id)
        await session.commit()
        return _login_page(request, settings, "admin/login.html", generic, 401)
    if not user.totp_enabled:
        logger.warning("admin {} has no authenticator enrolled; sign-in refused", user.id)
        await audit(session, request, settings, "login_no_mfa", user.id)
        await session.commit()
        return _login_page(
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
    response = RedirectResponse("/admin/mfa", status_code=303)
    _set_session_cookie(response, settings, token, PASSWORD_STAGE_MINUTES * 60)
    return response


@router.get("/mfa", response_class=HTMLResponse)
async def mfa_page(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    if await load_session(session, request, settings, "password") is None:
        return RedirectResponse("/admin/login", status_code=303)
    return _login_page(request, settings, "admin/mfa.html")


@router.post("/mfa", response_class=HTMLResponse)
async def mfa_submit(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    form = await request.form()
    if not check_form_token(settings, request.cookies.get(LOGIN_COOKIE), form.get("form_token")):
        return _login_page(
            request, settings, "admin/mfa.html", "Your form expired. Try again.", 400
        )
    loaded = await load_session(session, request, settings, "password")
    if loaded is None:
        return RedirectResponse("/admin/login", status_code=303)
    _, user = loaded
    hashed_ip = ip_hash(client_ip(request, settings), settings)
    if not await hit(get_redis(), f"mfa:{hashed_ip}", settings.login_rate_limit_per_15min, 900):
        return _login_page(
            request, settings, "admin/mfa.html", "Too many attempts. Wait 15 minutes.", 429
        )
    if is_locked(user) or not verify_totp(settings, user, str(form.get("code") or "")[:16]):
        register_failure(user)
        await audit(session, request, settings, "mfa_failed", user.id)
        await session.commit()
        return _login_page(request, settings, "admin/mfa.html", "That code did not work.", 401)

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
    response = RedirectResponse("/admin", status_code=303)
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
    auth: tuple[AdminSession, AdminUser] = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    admin_session, user = auth
    quote_status = _status_filter(status, REQUEST_STATUSES)
    contact_status = _status_filter(status, CONTACT_STATUSES)

    quotes_q = select(QuoteRequest).order_by(QuoteRequest.created_at.desc()).limit(PAGE_SIZE)
    contacts_q = select(ContactMessage).order_by(ContactMessage.created_at.desc()).limit(PAGE_SIZE)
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
    jobs = list((await session.execute(select(SyncState).order_by(SyncState.job))).scalars())
    return render(
        request,
        "admin/dashboard.html",
        {
            "user": user,
            "csrf_token": admin_session.csrf_token,
            "quotes": list((await session.execute(quotes_q)).scalars()),
            "contacts": list((await session.execute(contacts_q)).scalars()),
            "new_counts": new_counts,
            "jobs": jobs,
            "status": status or "",
            "statuses": sorted(set(REQUEST_STATUSES) | set(CONTACT_STATUSES)),
        },
        headers=NO_STORE,
    )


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
    item = await _get_or_404(session, model, item_id)
    new_status = str(form.get("status") or "")
    if new_status not in allowed:
        raise HTTPException(status_code=422, detail="Unknown status")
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
