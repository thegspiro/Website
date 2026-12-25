"""Customer portal sign-in: sessions, CSRF and request checks for the JSON API.

Accounts are created by an admin. The contact finishes theirs through a
one-time invite link, choosing a password and enrolling an authenticator, so
every portal sign-in needs both, or a passkey they added while signed in (see
app.passkeys). The flow mirrors the admin one: a short "password" stage
session, then a new "full" session after the TOTP code.

The portal is a same-origin single-page app. Every API call must carry
`X-Requested-With: logbook-portal`, a header a cross-site form cannot send
and a cross-site script cannot send without a CORS preflight this app never
approves. Calls that change anything once signed in must also echo the
session's CSRF token in `X-CSRF-Token`.
"""

from __future__ import annotations

import hmac
import re
from datetime import timedelta
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import utcnow
from app.config import Settings, get_settings
from app.db import get_session
from app.models import CustomerAuditLog, CustomerSession, CustomerUser, Department
from app.security import client_ip, ip_hash, new_token, token_hash

PORTAL_HEADER = "logbook-portal"
PASSWORD_STAGE_MINUTES = 10
# The one portal call that takes a file instead of JSON.
UPLOAD_PATH = re.compile(r"^/api/portal/tickets/\d+/messages/\d+/attachments$")


def cookie_name(settings: Settings) -> str:
    return "__Host-lb_portal" if settings.cookie_secure else "lb_portal"


def set_session_cookie(response: Response, settings: Settings, token: str, max_age: int) -> None:
    response.set_cookie(
        cookie_name(settings),
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        cookie_name(settings),
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


async def audit(
    session: AsyncSession,
    request: Request,
    settings: Settings,
    action: str,
    user_id: int | None,
    target: str = "",
) -> None:
    session.add(
        CustomerAuditLog(
            user_id=user_id,
            action=action,
            target=target[:128],
            ip_hash=ip_hash(client_ip(request, settings), settings),
        )
    )


DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(url: str) -> tuple[str, str, int] | None:
    """Scheme, host and effective port, the way browsers compare origins.

    Browsers leave a default port out of the Origin header, so
    https://example.org:443 and https://example.org are the same origin.
    """
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS or not parts.hostname:
        return None
    return scheme, parts.hostname.lower(), port or DEFAULT_PORTS[scheme]


async def portal_request(request: Request, settings: Settings = Depends(get_settings)) -> None:
    """Refuse API calls that did not come from the portal app on this site."""
    if request.headers.get("x-requested-with") != PORTAL_HEADER:
        raise HTTPException(status_code=403, detail="Request not allowed")
    origin = request.headers.get("origin")
    if origin is not None and (
        _origin(origin) is None or _origin(origin) != _origin(settings.public_base_url)
    ):
        raise HTTPException(status_code=403, detail="Request not allowed")
    if request.method not in ("GET", "HEAD"):
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type == "multipart/form-data" and UPLOAD_PATH.match(request.url.path):
            return
        if content_type != "application/json":
            raise HTTPException(status_code=415, detail="Send JSON")


async def start_session(
    session: AsyncSession, user: CustomerUser, stage: str, lifetime: timedelta
) -> tuple[str, CustomerSession]:
    token = new_token()
    record = CustomerSession(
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
) -> tuple[CustomerSession, CustomerUser] | None:
    token = request.cookies.get(cookie_name(settings))
    if not token or len(token) > 128:
        return None
    row = (
        await session.execute(
            select(CustomerSession, CustomerUser)
            .join(CustomerUser, CustomerUser.id == CustomerSession.user_id)
            .where(CustomerSession.token_hash == token_hash(token))
        )
    ).first()
    if row is None:
        return None
    customer_session, user = row
    if (
        customer_session.stage != stage
        or customer_session.expires_at <= utcnow()
        or not user.is_active
        or not user.totp_enabled
    ):
        return None
    return customer_session, user


async def end_current_session(session: AsyncSession, request: Request, settings: Settings) -> None:
    token = request.cookies.get(cookie_name(settings))
    if token:
        await session.execute(
            delete(CustomerSession).where(CustomerSession.token_hash == token_hash(token))
        )
    await session.execute(delete(CustomerSession).where(CustomerSession.expires_at <= utcnow()))


async def end_all_sessions(session: AsyncSession, user_id: int) -> None:
    await session.execute(delete(CustomerSession).where(CustomerSession.user_id == user_id))


class Customer:
    """The signed-in contact, their session and their department."""

    def __init__(
        self, customer_session: CustomerSession, user: CustomerUser, department: Department
    ) -> None:
        self.session = customer_session
        self.user = user
        self.department = department


async def still_signed_in(session: AsyncSession, customer: Customer) -> bool:
    """Re-reads the contact's sign-in with a shared lock, for a request that
    waited (a file upload) after require_customer checked it. Disabling the
    contact or ending their sign-ins then either happened first, and is seen
    here, or waits until this request's transaction ends."""
    # Contact first, then session: the same order as disabling a contact or
    # resetting their sign-in, so the two cannot deadlock.
    user = (
        await session.execute(
            select(CustomerUser)
            .where(CustomerUser.id == customer.user.id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if user is None:
        return False
    customer_session = (
        await session.execute(
            select(CustomerSession)
            .where(
                CustomerSession.id == customer.session.id,
                CustomerSession.user_id == user.id,
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if customer_session is None:
        return False
    return (
        customer_session.stage == "full"
        and customer_session.expires_at > utcnow()
        and user.is_active
        and user.totp_enabled
        and user.department_id == customer.department.id
    )


async def require_customer(
    request: Request,
    _: None = Depends(portal_request),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Customer:
    return await _signed_in_customer(request, session, settings)


async def require_customer_link(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Customer:
    """For plain links (file downloads): GET only, so no portal header. The
    session cookie is SameSite=Strict and the response is a download, so
    another site can neither send the cookie nor read the file."""
    if request.method not in ("GET", "HEAD"):
        raise HTTPException(status_code=405)
    return await _signed_in_customer(request, session, settings)


async def _signed_in_customer(
    request: Request, session: AsyncSession, settings: Settings
) -> Customer:
    loaded = await load_session(session, request, settings, "full")
    if loaded is None:
        raise HTTPException(status_code=401, detail="Sign in to continue")
    customer_session, user = loaded
    department = await session.get(Department, user.department_id)
    if department is None:
        raise HTTPException(status_code=401, detail="Sign in to continue")
    if request.method not in ("GET", "HEAD"):
        supplied = request.headers.get("x-csrf-token", "")
        if not supplied or not hmac.compare_digest(supplied, customer_session.csrf_token):
            raise HTTPException(status_code=403, detail="Reload the page and try again")
    return Customer(customer_session, user, department)
