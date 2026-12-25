"""Admin sign-in: password, then a TOTP code, then a session cookie.

There is no web page to create an admin or enrol an authenticator: both are
done with `python -m app.cli create-admin` on the server. So every web
sign-in needs a password and a current TOTP code, or a passkey the admin
added while signed in (see app.passkeys), which is two factors in one step.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pyotp
from fastapi import Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import get_session
from app.models import AdminAuditLog, AdminSession, AdminUser, CustomerUser
from app.security import client_ip, decrypt_secret, ip_hash, new_token, token_hash

MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15
PASSWORD_STAGE_MINUTES = 10


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def cookie_name(settings: Settings) -> str:
    # The __Host- prefix makes browsers refuse the cookie unless it is Secure,
    # host-only and path=/, so a subdomain cannot plant or overwrite it.
    return "__Host-lb_admin" if settings.cookie_secure else "lb_admin"


class NotSignedIn(Exception):
    """Raised by the auth dependency; the app turns it into a redirect."""


async def audit(
    session: AsyncSession,
    request: Request,
    settings: Settings,
    action: str,
    user_id: int | None,
    target: str = "",
) -> None:
    session.add(
        AdminAuditLog(
            user_id=user_id,
            action=action,
            target=target[:128],
            ip_hash=ip_hash(client_ip(request, settings), settings),
        )
    )


async def start_session(
    session: AsyncSession, user: AdminUser, stage: str, lifetime: timedelta
) -> tuple[str, AdminSession]:
    token = new_token()
    record = AdminSession(
        token_hash=token_hash(token),
        user_id=user.id,
        stage=stage,
        csrf_token=new_token(),
        expires_at=utcnow() + lifetime,
    )
    session.add(record)
    return token, record


async def load_session(
    session: AsyncSession, request: Request, settings: Settings, stage: str
) -> tuple[AdminSession, AdminUser] | None:
    token = request.cookies.get(cookie_name(settings))
    if not token or len(token) > 128:
        return None
    row = (
        await session.execute(
            select(AdminSession, AdminUser)
            .join(AdminUser, AdminUser.id == AdminSession.user_id)
            .where(AdminSession.token_hash == token_hash(token))
        )
    ).first()
    if row is None:
        return None
    admin_session, user = row
    if admin_session.stage != stage or admin_session.expires_at <= utcnow() or not user.is_active:
        return None
    return admin_session, user


async def end_sessions(session: AsyncSession, request: Request, settings: Settings) -> None:
    token = request.cookies.get(cookie_name(settings))
    if token:
        await session.execute(
            delete(AdminSession).where(AdminSession.token_hash == token_hash(token))
        )
    await session.execute(delete(AdminSession).where(AdminSession.expires_at <= utcnow()))


# Shared by admin and customer accounts, which carry the same lockout and
# TOTP columns.
Account = AdminUser | CustomerUser


def is_locked(user: Account) -> bool:
    return bool(user.locked_until and user.locked_until > utcnow())


def register_failure(user: Account) -> None:
    user.failed_logins = (user.failed_logins or 0) + 1
    if user.failed_logins >= MAX_FAILED_LOGINS:
        user.locked_until = utcnow() + timedelta(minutes=LOCKOUT_MINUTES)
        user.failed_logins = 0


def verify_totp(settings: Settings, user: Account, code: str, now: datetime | None = None) -> bool:
    """Accept the current code or one step either side, never the same step twice."""
    if not user.totp_enabled or not user.totp_secret_enc:
        return False
    code = code.strip().replace(" ", "")
    if not code.isdigit() or len(code) != 6:
        return False
    totp = pyotp.TOTP(decrypt_secret(settings, user.totp_secret_enc))
    moment = now or datetime.now(UTC)
    current_step = int(moment.timestamp()) // totp.interval
    for offset in (-1, 0, 1):
        step = current_step + offset
        if user.totp_last_step is not None and step <= user.totp_last_step:
            continue
        if pyotp.utils.strings_equal(totp.at(step * totp.interval), code):
            user.totp_last_step = step
            return True
    return False


async def require_admin(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> tuple[AdminSession, AdminUser]:
    loaded = await load_session(session, request, settings, "full")
    if loaded is None:
        raise NotSignedIn()
    return loaded


async def check_csrf(request: Request, admin_session: AdminSession) -> None:
    form = await request.form()
    supplied = str(form.get("csrf_token") or "")
    if not supplied or not pyotp.utils.strings_equal(supplied, admin_session.csrf_token):
        raise HTTPException(status_code=403, detail="Form expired; reload the page and try again")
