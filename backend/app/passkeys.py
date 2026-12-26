"""Passkeys (WebAuthn), shared by the admin area and the customer portal.

A passkey signs someone in by itself: the device checks a fingerprint, face
or PIN before it answers, so one step proves both that they hold the device
and that it is them. Accounts keep their password and authenticator code, and
those stay the way back in when a passkey is lost.

Each question put to a browser carries a random challenge that is kept in
Redis for a few minutes and can be answered once:

- signing in: the challenge belongs to the browser, through a short-lived
  cookie, because nobody is known yet;
- adding a passkey: it belongs to the signed-in session.

Passkeys are tied to the host in PUBLIC_BASE_URL. If the site moves to
another domain, people sign in with their password and add new ones.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request, Response
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url, generate_challenge
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.admin_auth import utcnow
from app.config import Settings
from app.models import AdminPasskey, AdminUser, CustomerPasskey, CustomerUser
from app.ratelimit import get_redis
from app.security import new_token, token_hash

CHALLENGE_SECONDS = 300
MAX_PASSKEYS = 10
MAX_NAME_LENGTH = 80
MAX_CREDENTIAL_ID_BYTES = 1023
DEFAULT_NAME = "Passkey"

Passkey = AdminPasskey | CustomerPasskey
Account = AdminUser | CustomerUser


class PasskeyError(Exception):
    """The passkey was refused. The text is safe to show."""


class Area:
    """One of the two places people sign in. A passkey made for one is never
    looked up in the other."""

    def __init__(self, key: str, site_name: str, model: type[Passkey]) -> None:
        self.key = key
        self.site_name = site_name
        self.model = model

    def user_handle(self, user_id: int) -> bytes:
        """Names the account to the device, without saying whose it is. The
        two areas share a host, so the handle must differ between them: a
        device replaces a passkey that has the same host and handle."""
        return f"{self.key}:{user_id}".encode("ascii")

    def cookie_name(self, settings: Settings) -> str:
        name = f"lb_{self.key}_passkey"
        return f"__Host-{name}" if settings.cookie_secure else name


ADMIN = Area("admin", "The Logbook admin", AdminPasskey)
PORTAL = Area("portal", "The Logbook support", CustomerPasskey)


def rp_id(settings: Settings) -> str:
    return (urlsplit(settings.public_base_url).hostname or "").lower()


def site_origin(settings: Settings) -> str:
    """The site's origin as browsers write it: no path, no default port."""
    parts = urlsplit(settings.public_base_url)
    default = {"http": 80, "https": 443}.get(parts.scheme)
    port = f":{parts.port}" if parts.port and parts.port != default else ""
    return f"{parts.scheme}://{rp_id(settings)}{port}"


def clean_name(value: str) -> str:
    return " ".join(value.split())[:MAX_NAME_LENGTH] or DEFAULT_NAME


async def _remember(key: str, challenge: bytes) -> None:
    await get_redis().set(key, bytes_to_base64url(challenge), ex=CHALLENGE_SECONDS)


async def _take(key: str) -> bytes | None:
    """The challenge, once: reading it also removes it."""
    stored = await get_redis().getdel(key)
    return base64url_to_bytes(stored) if stored else None


# Adding a passkey ----------------------------------------------------------


def _adding_key(area: Area, session_token_hash: str) -> str:
    return f"passkey-add:{area.key}:{session_token_hash}"


async def list_passkeys(session: AsyncSession, area: Area, user_id: int) -> list[Passkey]:
    model = area.model
    rows = await session.execute(select(model).where(model.user_id == user_id).order_by(model.id))
    return list(rows.scalars())


async def start_adding(
    session: AsyncSession,
    settings: Settings,
    area: Area,
    user: Account,
    display_name: str,
    session_token_hash: str,
) -> dict[str, Any]:
    existing = await list_passkeys(session, area, user.id)
    if len(existing) >= MAX_PASSKEYS:
        raise PasskeyError(f"You can have up to {MAX_PASSKEYS} passkeys. Remove one first.")
    challenge = generate_challenge()
    options = generate_registration_options(
        rp_id=rp_id(settings),
        rp_name=area.site_name,
        user_id=area.user_handle(user.id),
        user_name=user.email,
        user_display_name=display_name,
        challenge=challenge,
        timeout=CHALLENGE_SECONDS * 1000,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=p.credential_id) for p in existing],
    )
    await _remember(_adding_key(area, session_token_hash), challenge)
    return json.loads(options_to_json(options))


async def finish_adding(
    session: AsyncSession,
    settings: Settings,
    area: Area,
    user: Account,
    session_token_hash: str,
    credential: dict[str, Any],
    name: str,
) -> Passkey:
    """Check the new passkey and add it to the database session.

    The caller holds a lock on the account's row, so two requests cannot both
    pass the limit.
    """
    challenge = await _take(_adding_key(area, session_token_hash))
    if challenge is None:
        raise PasskeyError("That took too long. Try again.")
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id(settings),
            expected_origin=site_origin(settings),
            require_user_verification=True,
        )
    except Exception as exc:  # noqa: BLE001 - whatever can't be read or checked is refused
        logger.warning("{} passkey refused while adding: {}", area.key, type(exc).__name__)
        raise PasskeyError("That passkey could not be added. Try again.") from exc
    if len(verified.credential_id) > MAX_CREDENTIAL_ID_BYTES:
        raise PasskeyError("That passkey could not be added. Try another device.")
    model = area.model
    count = (
        await session.execute(
            select(func.count()).select_from(model).where(model.user_id == user.id)
        )
    ).scalar_one()
    if count >= MAX_PASSKEYS:
        raise PasskeyError(f"You can have up to {MAX_PASSKEYS} passkeys. Remove one first.")
    taken = await session.execute(
        select(model.id).where(model.credential_id == verified.credential_id)
    )
    if taken.scalar_one_or_none() is not None:
        raise PasskeyError("That passkey is already set up.")
    passkey = model(
        user_id=user.id,
        credential_id=verified.credential_id,
        public_key=verified.credential_public_key,
        sign_count=verified.sign_count,
        name=clean_name(name),
        created_at=utcnow(),
    )
    session.add(passkey)
    return passkey


# Signing in ----------------------------------------------------------------


def _signing_in_key(area: Area, cookie: str) -> str:
    return f"passkey-login:{area.key}:{token_hash(cookie)}"


async def start_signing_in(settings: Settings, area: Area) -> tuple[dict[str, Any], str]:
    """Options that name no account, so the browser offers the passkeys it
    has, and the value for remember_browser."""
    challenge = generate_challenge()
    options = generate_authentication_options(
        rp_id=rp_id(settings),
        challenge=challenge,
        timeout=CHALLENGE_SECONDS * 1000,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    cookie = new_token()
    await _remember(_signing_in_key(area, cookie), challenge)
    return json.loads(options_to_json(options)), cookie


def remember_browser(response: Response, settings: Settings, area: Area, cookie: str) -> None:
    response.set_cookie(
        area.cookie_name(settings),
        cookie,
        max_age=CHALLENGE_SECONDS,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


def forget_browser(response: Response, settings: Settings, area: Area) -> None:
    response.delete_cookie(
        area.cookie_name(settings),
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


async def finish_signing_in(
    session: AsyncSession,
    request: Request,
    settings: Settings,
    area: Area,
    credential: dict[str, Any],
) -> Account:
    """The account whose passkey answered, with its row locked.

    Whether that account may sign in at all is for the caller to check.
    """
    refused = PasskeyError("That passkey did not work. Use your password instead.")
    cookie = request.cookies.get(area.cookie_name(settings))
    if not cookie or len(cookie) > 128:
        raise PasskeyError("That took too long. Try again.")
    challenge = await _take(_signing_in_key(area, cookie))
    if challenge is None:
        raise PasskeyError("That took too long. Try again.")
    try:
        credential_id = base64url_to_bytes(str(credential.get("id") or ""))
    except ValueError as exc:
        raise refused from exc
    if not credential_id or len(credential_id) > MAX_CREDENTIAL_ID_BYTES:
        raise refused

    model = area.model
    accounts = CustomerUser if model is CustomerPasskey else AdminUser
    user_id = (
        await session.execute(select(model.user_id).where(model.credential_id == credential_id))
    ).scalar_one_or_none()
    if user_id is None:
        raise PasskeyError("That passkey is not set up here. Use your password instead.")
    # The account first, then the passkey: the same order as resetting a
    # sign-in, so the two cannot deadlock, and a passkey removed by a reset
    # that ran first is seen as gone here.
    user = (
        await session.execute(
            select(accounts)
            .where(accounts.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    passkey = (
        await session.execute(
            select(model)
            .where(model.credential_id == credential_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if user is None or passkey is None or passkey.user_id != user.id:
        raise refused
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id(settings),
            expected_origin=site_origin(settings),
            credential_public_key=passkey.public_key,
            credential_current_sign_count=passkey.sign_count,
            require_user_verification=True,
        )
        handle = credential["response"].get("userHandle")
        if handle is None or base64url_to_bytes(handle) != area.user_handle(user.id):
            raise ValueError("the passkey names another account")
    except Exception as exc:  # noqa: BLE001 - whatever can't be read or checked is refused
        logger.warning(
            "{} passkey {} refused at sign-in: {}", area.key, passkey.id, type(exc).__name__
        )
        raise refused from exc
    passkey.sign_count = verified.new_sign_count
    passkey.last_used_at = utcnow()
    return user
