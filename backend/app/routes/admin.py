from __future__ import annotations

import re
from datetime import timedelta
from functools import partial
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from loguru import logger
from sqlalchemy import select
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
from app.help_site import video_report
from app.mail import outbox_status, reading_enabled
from app.mailbox import READ_JOB
from app.models import (
    AdminSession,
    AdminUser,
    SyncState,
)
from app.next_up import next_up
from app.ratelimit import get_redis, hit
from app.security import (
    check_form_token,
    client_ip,
    ip_hash,
    make_form_token,
    verify_password,
)
from app.support import PRIORITY_LABELS, hours_text, support_overview
from app.web import render
from app.worker import VIDEOS_JOB, celery_app
from app.youtube import enabled as youtube_enabled

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])

LOGIN_COOKIE = "lb_admin_form"
NO_STORE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"}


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
    # Browsers ignore a __Host- cookie sent without Secure, even to clear it.
    response.delete_cookie(
        cookie_name(settings),
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )
    return response


def _system_status(
    mail: dict[str, object], reading: SyncState | None, jobs: list[SyncState]
) -> tuple[bool, str]:
    """Whether email and the site's updates are fine, and one line saying so."""
    problems = []
    if not mail["enabled"]:
        problems.append("Email is off")
    if mail["gave_up_lately"]:
        problems.append("Some email could not be sent")
    if reading is not None and reading.last_error:
        problems.append("Mailbox not read")
    if any(job.last_error for job in jobs):
        problems.append("Site updates are failing")
    if problems:
        return False, ". ".join(problems)
    if not any(job.last_success_at for job in jobs):
        return True, "Email is on. Site updates have not run yet"
    return True, "Email and site updates are working"


@router.get("", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    auth: tuple[AdminSession, AdminUser] = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    # The request lists used to be on this page; saved links to a filtered
    # list or a later page of it still work.
    old = {k: v for k, v in request.query_params.items() if k in ("status", "qpage", "cpage")}
    if old:
        return RedirectResponse(f"/admin/inquiries?{urlencode(old)}", status_code=303)
    admin_session, user = auth
    now = utcnow()
    jobs = list((await session.execute(select(SyncState).order_by(SyncState.job))).scalars())
    reading_on = reading_enabled(settings)
    reading = next((j for j in jobs if j.job == READ_JOB), None)
    jobs = [j for j in jobs if j.job != READ_JOB]
    videos_on = youtube_enabled(settings)
    if not videos_on:
        jobs = [j for j in jobs if j.job != VIDEOS_JOB]
    mail = await outbox_status(session, settings)
    system_ok, system_text = _system_status(mail, reading if reading_on else None, jobs)
    return render(
        request,
        "admin/dashboard.html",
        {
            "user": user,
            "csrf_token": admin_session.csrf_token,
            "next_up": await next_up(session, now, user.id),
            "support": await support_overview(session, now),
            "jobs": jobs,
            "videos": video_report(settings) if videos_on else None,
            "reading_on": reading_on,
            "reading": reading,
            "mail": mail,
            "system_ok": system_ok,
            "system_text": system_text,
            "priority_labels": PRIORITY_LABELS,
            "hours_text": hours_text,
        },
        headers=NO_STORE,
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
    celery_app.send_task("app.worker.check_videos_task", kwargs={"force": True})
    celery_app.send_task("app.worker.build_help_task")
    await audit(session, request, settings, "sync_requested", user.id)
    await session.commit()
    return RedirectResponse("/admin", status_code=303)
