"""Portal API: signing in with a passkey, and a contact's own passkeys."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import utcnow
from app.config import Settings, get_settings
from app.db import get_session
from app.models import CustomerPasskey, CustomerUser, Department
from app.passkeys import (
    MAX_NAME_LENGTH,
    PORTAL,
    PasskeyError,
    finish_adding,
    finish_signing_in,
    forget_browser,
    list_passkeys,
    remember_browser,
    start_adding,
    start_signing_in,
)
from app.portal_auth import (
    Customer,
    audit,
    end_current_session,
    portal_request,
    require_customer,
    set_session_cookie,
    start_session,
    still_signed_in,
)
from app.routes.portal_api import (
    _is_locked,
    _limit,
    _me,
    _no_store,
    _register_failure,
)
from app.security import verify_password

router = APIRouter(prefix="/api/portal", dependencies=[Depends(portal_request)])


class PasskeyAnswer(BaseModel):
    credential: dict[str, Any]


class PasskeyStart(BaseModel):
    password: str = Field(max_length=1024)


class NewPasskey(BaseModel):
    name: str = Field(default="", max_length=MAX_NAME_LENGTH)
    credential: dict[str, Any]


def _passkey(passkey: CustomerPasskey) -> dict[str, Any]:
    used = passkey.last_used_at
    return {
        "id": passkey.id,
        "name": passkey.name,
        "created_at": passkey.created_at.isoformat() + "Z",
        "last_used_at": used.isoformat() + "Z" if used else None,
    }


@router.post("/passkey/options")
async def sign_in_options(
    request: Request, response: Response, settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    _no_store(response)
    await _limit(request, settings, "portal-passkey-start")
    options, cookie = await start_signing_in(settings, PORTAL)
    remember_browser(response, settings, PORTAL, cookie)
    return options


@router.post("/passkey/sign-in")
async def sign_in(
    payload: PasskeyAnswer,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Sign in with a passkey alone. A pause caused by wrong passwords does
    not apply: a passkey cannot be guessed, and the pause may be someone
    else's doing."""
    _no_store(response)
    await _limit(request, settings, "portal-passkey")
    try:
        user = await finish_signing_in(session, request, settings, PORTAL, payload.credential)
    except PasskeyError as exc:
        await session.rollback()
        await audit(session, request, settings, "login_passkey_failed", None)
        await session.commit()
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    user_id = user.id
    department = await session.get(Department, user.department_id)
    if department is None or not (user.is_active and user.password_hash and user.totp_enabled):
        await session.rollback()
        await audit(session, request, settings, "login_passkey_refused", user_id)
        await session.commit()
        raise HTTPException(
            status_code=401, detail="That passkey did not work. Use your password instead."
        )
    await end_current_session(session, request, settings)
    user.last_login_at = utcnow()
    token, customer_session = await start_session(
        session, user, "full", timedelta(hours=settings.portal_session_hours)
    )
    await audit(session, request, settings, "login_passkey_ok", user.id)
    await session.commit()
    set_session_cookie(response, settings, token, settings.portal_session_hours * 3600)
    forget_browser(response, settings, PORTAL)
    return _me(Customer(customer_session, user, department))


@router.get("/passkeys")
async def passkeys(
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _no_store(response)
    rows = await list_passkeys(session, PORTAL, customer.user.id)
    return {"passkeys": [_passkey(p) for p in rows]}


@router.post("/passkeys/options")
async def add_options(
    payload: PasskeyStart,
    request: Request,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Asks for the password again, so a signed-in browser left open cannot
    be used to add a way in that lasts. Wrong ones count like at sign-in."""
    _no_store(response)
    await _limit(request, settings, "portal-passkey-add")
    user = customer.user
    if await _is_locked(request, settings, user):
        raise HTTPException(status_code=429, detail="Too many attempts. Wait 15 minutes.")
    if not verify_password(user.password_hash, payload.password):
        await _register_failure(request, settings, user)
        await audit(session, request, settings, "passkey_password_failed", user.id)
        await session.commit()
        raise HTTPException(status_code=400, detail="That password is not right.")
    try:
        return await start_adding(
            session, settings, PORTAL, user, user.name, customer.session.token_hash
        )
    except PasskeyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/passkeys", status_code=201)
async def add(
    payload: NewPasskey,
    request: Request,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _no_store(response)
    # Lock the account, then look at the sign-in again: if an admin reset or
    # disabled it meanwhile, nothing may be added.
    await session.execute(
        select(CustomerUser.id).where(CustomerUser.id == customer.user.id).with_for_update()
    )
    if not await still_signed_in(session, customer):
        await session.rollback()
        raise HTTPException(status_code=401, detail="Sign in to continue")
    try:
        passkey = await finish_adding(
            session,
            settings,
            PORTAL,
            customer.user,
            customer.session.token_hash,
            payload.credential,
            payload.name,
        )
    except PasskeyError as exc:
        await session.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await session.flush()
    await audit(
        session, request, settings, "passkey_added", customer.user.id, f"passkey:{passkey.id}"
    )
    await session.commit()
    return _passkey(passkey)


@router.delete("/passkeys/{passkey_id}")
async def remove(
    passkey_id: int,
    request: Request,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, bool]:
    _no_store(response)
    passkey = (
        await session.execute(
            select(CustomerPasskey).where(
                CustomerPasskey.id == passkey_id, CustomerPasskey.user_id == customer.user.id
            )
        )
    ).scalar_one_or_none()
    if passkey is None:
        raise HTTPException(status_code=404, detail="That passkey was already removed.")
    await session.delete(passkey)
    await audit(
        session, request, settings, "passkey_removed", customer.user.id, f"passkey:{passkey_id}"
    )
    await session.commit()
    return {"ok": True}
