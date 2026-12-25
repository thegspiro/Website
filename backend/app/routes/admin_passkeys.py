"""Admin: signing in with a passkey, and the admin's own passkeys.

The pages work with static/js/admin-passkeys.js, because only a script can ask
the browser for a passkey. The script's calls send and get JSON; they carry
the same form and CSRF tokens as the admin forms.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pyotp
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import (
    audit,
    check_csrf,
    end_sessions,
    is_locked,
    load_session,
    register_failure,
    require_admin,
    start_session,
    utcnow,
)
from app.admin_nav import admin_nav
from app.config import Settings, get_settings
from app.db import get_session
from app.models import AdminPasskey, AdminSession, AdminUser
from app.passkeys import (
    ADMIN,
    MAX_NAME_LENGTH,
    MAX_PASSKEYS,
    PasskeyError,
    finish_adding,
    finish_signing_in,
    forget_browser,
    list_passkeys,
    remember_browser,
    start_adding,
    start_signing_in,
)
from app.ratelimit import get_redis, hit
from app.routes.admin import LOGIN_COOKIE, NO_STORE, _set_session_cookie, safe_next
from app.security import check_form_token, client_ip, ip_hash, verify_password
from app.web import render

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])

Auth = tuple[AdminSession, AdminUser]


class SignInStart(BaseModel):
    form_token: str = Field(max_length=256)


class SignInAnswer(BaseModel):
    form_token: str = Field(max_length=256)
    next: str = Field(default="", max_length=200)
    credential: dict[str, Any]


class AddStart(BaseModel):
    csrf_token: str = Field(max_length=128)
    password: str = Field(max_length=1024)


class NewPasskey(BaseModel):
    csrf_token: str = Field(max_length=128)
    name: str = Field(default="", max_length=MAX_NAME_LENGTH)
    credential: dict[str, Any]


def _json(body: dict[str, Any], status: int = 200) -> JSONResponse:
    return JSONResponse(body, status, headers=NO_STORE)


def _problem(message: str, status: int) -> JSONResponse:
    return _json({"detail": message}, status)


async def _within_limit(request: Request, settings: Settings, bucket: str) -> bool:
    hashed_ip = ip_hash(client_ip(request, settings), settings)
    return await hit(get_redis(), f"{bucket}:{hashed_ip}", settings.login_rate_limit_per_15min, 900)


def _csrf_ok(supplied: str, admin_session: AdminSession) -> bool:
    return pyotp.utils.strings_equal(supplied, admin_session.csrf_token)


@router.post("/passkey/options")
async def sign_in_options(
    payload: SignInStart, request: Request, settings: Settings = Depends(get_settings)
) -> Response:
    if not check_form_token(settings, request.cookies.get(LOGIN_COOKIE), payload.form_token):
        return _problem("This page expired. Reload it and try again.", 400)
    if not await _within_limit(request, settings, "passkey-start"):
        return _problem("Too many attempts. Wait 15 minutes.", 429)
    options, cookie = await start_signing_in(settings, ADMIN)
    response = _json(options)
    remember_browser(response, settings, ADMIN, cookie)
    return response


@router.post("/passkey/sign-in")
async def sign_in(
    payload: SignInAnswer,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Sign in with a passkey alone. The account's password lockout does not
    apply: a passkey cannot be guessed, and anyone who knows the admin's email
    can cause that lockout."""
    if not check_form_token(settings, request.cookies.get(LOGIN_COOKIE), payload.form_token):
        return _problem("This page expired. Reload it and try again.", 400)
    if not await _within_limit(request, settings, "passkey"):
        return _problem("Too many attempts. Wait 15 minutes.", 429)
    try:
        user = await finish_signing_in(session, request, settings, ADMIN, payload.credential)
    except PasskeyError as exc:
        await session.rollback()
        await audit(session, request, settings, "login_passkey_failed", None)
        await session.commit()
        return _problem(str(exc), 401)
    user_id = user.id
    if not (user.is_active and user.totp_enabled):
        await session.rollback()
        await audit(session, request, settings, "login_passkey_refused", user_id)
        await session.commit()
        return _problem("That passkey did not work. Use your password instead.", 401)
    await end_sessions(session, request, settings)
    user.last_login_at = utcnow()
    token, _ = await start_session(
        session, user, "full", timedelta(hours=settings.admin_session_hours)
    )
    await audit(session, request, settings, "login_passkey_ok", user.id)
    await session.commit()
    response = _json({"next": safe_next(payload.next) or "/admin"})
    _set_session_cookie(response, settings, token, settings.admin_session_hours * 3600)
    response.delete_cookie(LOGIN_COOKIE, path="/admin")
    forget_browser(response, settings, ADMIN)
    return response


@router.get("/passkeys", response_class=HTMLResponse)
async def passkeys_page(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    admin_session, user = auth
    return render(
        request,
        "admin/passkeys.html",
        {
            "user": user,
            "csrf_token": admin_session.csrf_token,
            "passkeys": await list_passkeys(session, ADMIN, user.id),
            "max_passkeys": MAX_PASSKEYS,
            "max_name_length": MAX_NAME_LENGTH,
        },
        headers=NO_STORE,
    )


@router.post("/passkeys/options")
async def add_options(
    payload: AddStart,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Asks for the password again, so a signed-in browser left open cannot
    be used to add a way in that lasts. Wrong ones count like at sign-in."""
    admin_session, user = auth
    if not _csrf_ok(payload.csrf_token, admin_session):
        return _problem("This page expired. Reload it and try again.", 403)
    if not await _within_limit(request, settings, "passkey-add") or is_locked(user):
        return _problem("Too many attempts. Wait 15 minutes.", 429)
    if not verify_password(user.password_hash, payload.password):
        register_failure(user)
        await audit(session, request, settings, "passkey_password_failed", user.id)
        await session.commit()
        return _problem("That password is not right.", 400)
    try:
        options = await start_adding(
            session, settings, ADMIN, user, f"{user.email} (admin)", admin_session.token_hash
        )
    except PasskeyError as exc:
        return _problem(str(exc), 409)
    return _json(options)


@router.post("/passkeys")
async def add(
    payload: NewPasskey,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    admin_session, user = auth
    if not _csrf_ok(payload.csrf_token, admin_session):
        return _problem("This page expired. Reload it and try again.", 403)
    # Lock the account, then look at the sign-in again: if it was reset or
    # disabled on the server meanwhile, nothing may be added.
    token_hash = admin_session.token_hash
    await session.commit()
    user = (
        await session.execute(
            select(AdminUser)
            .where(AdminUser.id == user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if await load_session(session, request, settings, "full") is None:
        await session.rollback()
        return _problem("Sign in again to continue.", 401)
    try:
        passkey = await finish_adding(
            session, settings, ADMIN, user, token_hash, payload.credential, payload.name
        )
    except PasskeyError as exc:
        await session.rollback()
        return _problem(str(exc), 400)
    await session.flush()
    await audit(session, request, settings, "passkey_added", user.id, f"passkey:{passkey.id}")
    await session.commit()
    return _json({"ok": True}, 201)


@router.post("/passkeys/{passkey_id}/delete")
async def remove(
    passkey_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    admin_session, user = auth
    await check_csrf(request, admin_session)
    passkey = (
        await session.execute(
            select(AdminPasskey).where(
                AdminPasskey.id == passkey_id, AdminPasskey.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    if passkey is None:
        raise HTTPException(status_code=404)
    await session.delete(passkey)
    await audit(session, request, settings, "passkey_removed", user.id, f"passkey:{passkey_id}")
    await session.commit()
    return RedirectResponse("/admin/passkeys", status_code=303)
