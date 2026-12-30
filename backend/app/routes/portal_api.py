"""JSON API for the customer portal (the React app at /portal)."""

from __future__ import annotations

import hashlib
import hmac
import io
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import pyotp
import qrcode
import qrcode.image.svg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, BeforeValidator, Field
from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import LOCKOUT_MINUTES, MAX_FAILED_LOGINS, utcnow, verify_totp
from app.attachments import attachments_by_message
from app.config import Settings, get_settings
from app.db import get_session
from app.forms import fits_text
from app.help_search import help_pages, suggest
from app.mail import notify_customer_replied, notify_ticket_opened
from app.models import (
    DEFAULT_PRIORITY,
    TICKET_REOPENABLE,
    CustomerInvite,
    CustomerUser,
    Department,
    Ticket,
    TicketMessage,
    TicketRating,
)
from app.portal_auth import (
    PASSWORD_STAGE_MINUTES,
    Customer,
    audit,
    clear_session_cookie,
    end_all_sessions,
    end_current_session,
    load_session,
    portal_request,
    require_customer,
    set_session_cookie,
    start_session,
)
from app.ratelimit import get_redis, hit
from app.security import (
    MIN_PASSWORD_LENGTH,
    client_ip,
    decrypt_secret,
    encrypt_secret,
    hash_password,
    ip_hash,
    token_hash,
    verify_password,
)
from app.support import TICKET_CLOSED, hours_by_department, mark_waiting

router = APIRouter(prefix="/api/portal", dependencies=[Depends(portal_request)])

PAGE_SIZE = 25
TICKETS_PER_HOUR = 20
MESSAGES_PER_HOUR = 60
# Suggestions are asked for as a contact types, a pause at a time.
SUGGESTIONS_PER_HOUR = 600
SUPPORT_NAME = "The Logbook support"


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _refuse_if_too_long(body: str) -> None:
    if not fits_text(body):
        raise HTTPException(
            status_code=422,
            detail="This message is too long. Shorten it, or attach part of it as a file.",
        )


Stripped = Annotated[str, BeforeValidator(_strip)]


class InviteStart(BaseModel):
    token: str = Field(min_length=20, max_length=128)


class InviteComplete(BaseModel):
    token: str = Field(min_length=20, max_length=128)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)
    code: str = Field(min_length=6, max_length=16)


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=1024)


class MfaCode(BaseModel):
    code: str = Field(max_length=16)


class NewTicket(BaseModel):
    subject: Stripped = Field(min_length=3, max_length=200)
    body: Stripped = Field(min_length=1, max_length=20000)


class NewMessage(BaseModel):
    body: Stripped = Field(min_length=1, max_length=20000)


class NewRating(BaseModel):
    score: int = Field(ge=1, le=5)
    comment: Stripped = Field(default="", max_length=1000)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


async def _limit(request: Request, settings: Settings, bucket: str) -> None:
    hashed = ip_hash(client_ip(request, settings), settings)
    if not await hit(get_redis(), f"{bucket}:{hashed}", settings.login_rate_limit_per_15min, 900):
        raise HTTPException(status_code=429, detail="Too many attempts. Wait 15 minutes.")


# Failed sign-ins are counted per account *and* address, so repeated wrong
# passwords lock that account only from the address sending them. A stranger
# who knows a contact's email cannot lock the contact out from elsewhere; the
# per-address limits above and the authenticator code cover slow guessing
# spread across many addresses. The key also carries a fingerprint of the
# stored password hash, so a reset that sets new credentials starts a fresh
# count instead of inheriting a lock earned against the old password.
def _generation(settings: Settings, user: CustomerUser) -> str:
    return hmac.new(
        settings.secret_key_bytes, (user.password_hash or "").encode("utf-8"), hashlib.sha256
    ).hexdigest()[:16]


def _failure_key(request: Request, settings: Settings, user: CustomerUser) -> str:
    address = ip_hash(client_ip(request, settings), settings)
    return f"portal-fail:{user.id}:{_generation(settings, user)}:{address}"


# Wrong authenticator codes are also counted per account across every address,
# so someone holding a stolen password cannot spread code guesses over many
# addresses. Only a caller past the password step can add to this count, so a
# stranger who knows a contact's email still cannot pause their sign-in.
ACCOUNT_CODE_FAILURES = 20
ACCOUNT_CODE_WINDOW_SECONDS = 3600


def _code_keys(settings: Settings, user: CustomerUser) -> tuple[str, str]:
    base = f"{user.id}:{_generation(settings, user)}"
    return f"portal-code-fail:{base}", f"portal-code-pause:{base}"


async def _codes_paused(settings: Settings, user: CustomerUser) -> bool:
    return bool(await get_redis().exists(_code_keys(settings, user)[1]))


async def _register_code_failure(settings: Settings, user: CustomerUser) -> None:
    count_key, pause_key = _code_keys(settings, user)
    redis = get_redis()
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(count_key)
        pipe.expire(count_key, ACCOUNT_CODE_WINDOW_SECONDS, nx=True)
        count, _ = await pipe.execute()
    if int(count) >= ACCOUNT_CODE_FAILURES:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.set(pause_key, "1", ex=LOCKOUT_MINUTES * 60)
            pipe.delete(count_key)
            await pipe.execute()


async def _is_locked(request: Request, settings: Settings, user: CustomerUser) -> bool:
    count = await get_redis().get(_failure_key(request, settings, user))
    return int(count or 0) >= MAX_FAILED_LOGINS


async def _register_failure(request: Request, settings: Settings, user: CustomerUser) -> None:
    # Each failure restarts the window, so a lock lasts LOCKOUT_MINUTES from
    # the last failed attempt. INCR and EXPIRE run in one transaction.
    key = _failure_key(request, settings, user)
    async with get_redis().pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, LOCKOUT_MINUTES * 60)
        await pipe.execute()


async def _clear_failures(request: Request, settings: Settings, user: CustomerUser) -> None:
    await get_redis().delete(_failure_key(request, settings, user))


def _me(customer: Customer) -> dict[str, Any]:
    user = customer.user
    return {
        "user": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "role": user.role,
            "is_primary": user.is_primary,
        },
        "department": {"id": customer.department.id, "name": customer.department.name},
        "csrf_token": customer.session.csrf_token,
    }


def _qr_svg(uri: str) -> str:
    image = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathFillImage, box_size=10)
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue().decode("utf-8")


async def _open_invite(
    session: AsyncSession, token: str, lock: bool
) -> tuple[CustomerInvite, CustomerUser, Department]:
    query = select(CustomerInvite).where(CustomerInvite.token_hash == token_hash(token))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    invite = (await session.execute(query)).scalar_one_or_none()
    gone = HTTPException(
        status_code=404,
        detail="This invite link has expired or was already used. Ask for a new one.",
    )
    if invite is None or invite.used_at is not None or invite.expires_at <= utcnow():
        raise gone
    user = await session.get(CustomerUser, invite.user_id)
    if user is None or not user.is_active:
        raise gone
    department = await session.get(Department, user.department_id)
    if department is None:
        raise gone
    return invite, user, department


@router.post("/invite/start")
async def invite_start(
    payload: InviteStart,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Check an invite link and offer a fresh authenticator secret for it."""
    _no_store(response)
    await _limit(request, settings, "invite")
    invite, user, department = await _open_invite(session, payload.token, lock=True)
    secret = pyotp.random_base32()
    invite.totp_secret_enc = encrypt_secret(settings, secret)
    await session.commit()
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="The Logbook support")
    return {
        "name": user.name,
        "email": user.email,
        "department": department.name,
        "secret": secret,
        "otpauth_uri": uri,
        "qr_svg": _qr_svg(uri),
        "min_password_length": MIN_PASSWORD_LENGTH,
    }


@router.post("/invite/complete")
async def invite_complete(
    payload: InviteComplete,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Set the password and authenticator from an invite, then sign in."""
    _no_store(response)
    await _limit(request, settings, "invite")
    # The invite row is locked so two submissions of one link cannot both
    # succeed; the second sees used_at set.
    invite, user, department = await _open_invite(session, payload.token, lock=True)
    if not invite.totp_secret_enc:
        raise HTTPException(status_code=409, detail="Reload the invite page and try again.")
    totp = pyotp.TOTP(decrypt_secret(settings, invite.totp_secret_enc))
    code = payload.code.strip().replace(" ", "")
    step = int(datetime.now(UTC).timestamp()) // totp.interval
    matched = None
    for offset in (-1, 0, 1):
        if code.isdigit() and pyotp.utils.strings_equal(
            totp.at((step + offset) * totp.interval), code
        ):
            matched = step + offset
            break
    if matched is None:
        await audit(session, request, settings, "invite_code_failed", user.id)
        await session.commit()
        raise HTTPException(
            status_code=400,
            detail="That code did not match. Check the time on your phone and try the next code.",
        )

    user.password_hash = hash_password(payload.password)
    user.totp_secret_enc = invite.totp_secret_enc
    user.totp_enabled = True
    user.totp_last_step = matched
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = utcnow()
    invite.used_at = utcnow()
    invite.totp_secret_enc = None
    await end_all_sessions(session, user.id)
    token, customer_session = await start_session(
        session, user, "full", timedelta(hours=settings.portal_session_hours)
    )
    await audit(session, request, settings, "invite_completed", user.id)
    await session.commit()
    set_session_cookie(response, settings, token, settings.portal_session_hours * 3600)
    return _me(Customer(customer_session, user, department))


@router.post("/login")
async def login(
    payload: Login,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    _no_store(response)
    await _limit(request, settings, "portal-login")
    email = payload.email.strip().lower()
    user = (
        await session.execute(select(CustomerUser).where(CustomerUser.email == email))
    ).scalar_one_or_none()
    generic = HTTPException(status_code=401, detail="Incorrect email or password.")
    if user is None or not user.is_active or not user.password_hash or not user.totp_enabled:
        verify_password(None, payload.password)
        await audit(session, request, settings, "login_failed", user.id if user else None)
        await session.commit()
        raise generic
    if await _is_locked(request, settings, user):
        await audit(session, request, settings, "login_locked", user.id)
        await session.commit()
        raise generic
    if not verify_password(user.password_hash, payload.password):
        await _register_failure(request, settings, user)
        await audit(session, request, settings, "login_failed", user.id)
        await session.commit()
        raise generic

    await end_current_session(session, request, settings)
    token, _ = await start_session(
        session, user, "password", timedelta(minutes=PASSWORD_STAGE_MINUTES)
    )
    await audit(session, request, settings, "login_password_ok", user.id)
    await session.commit()
    set_session_cookie(response, settings, token, PASSWORD_STAGE_MINUTES * 60)
    return {"next": "code"}


@router.post("/mfa")
async def mfa(
    payload: MfaCode,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _no_store(response)
    loaded = await load_session(session, request, settings, "password")
    if loaded is None:
        raise HTTPException(status_code=401, detail="Your sign-in timed out. Start again.")
    await _limit(request, settings, "portal-mfa")
    _, user = loaded
    # Lock the row so two requests with the same code are serialised and the
    # second is refused as a replay; re-check the session under the lock.
    user = (
        await session.execute(
            select(CustomerUser)
            .where(CustomerUser.id == user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if await load_session(session, request, settings, "password") is None:
        await session.rollback()
        raise HTTPException(status_code=401, detail="Your sign-in timed out. Start again.")
    # While locked or paused, refuse without checking the code, and do not
    # count the attempt: counting it would push the unlock time back.
    blocked = await _is_locked(request, settings, user) or await _codes_paused(settings, user)
    if blocked or not verify_totp(settings, user, payload.code):
        if not blocked:
            await _register_failure(request, settings, user)
            await _register_code_failure(settings, user)
        await audit(session, request, settings, "mfa_blocked" if blocked else "mfa_failed", user.id)
        await session.commit()
        raise HTTPException(status_code=401, detail="That code did not work.")

    await end_current_session(session, request, settings)
    user.last_login_at = utcnow()
    token, customer_session = await start_session(
        session, user, "full", timedelta(hours=settings.portal_session_hours)
    )
    await audit(session, request, settings, "login_ok", user.id)
    department = await session.get(Department, user.department_id)
    if department is None:
        await session.rollback()
        raise HTTPException(status_code=401, detail="Sign in to continue")
    await session.commit()
    await _clear_failures(request, settings, user)
    await get_redis().delete(_code_keys(settings, user)[0])
    set_session_cookie(response, settings, token, settings.portal_session_hours * 3600)
    return _me(Customer(customer_session, user, department))


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, bool]:
    _no_store(response)
    await end_current_session(session, request, settings)
    await audit(session, request, settings, "logout", customer.user.id)
    await session.commit()
    clear_session_cookie(response, settings)
    return {"ok": True}


@router.get("/me")
async def me(response: Response, customer: Customer = Depends(require_customer)) -> dict[str, Any]:
    _no_store(response)
    return _me(customer)


@router.get("/department")
async def department(
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _no_store(response)
    contacts = (
        await session.execute(
            select(CustomerUser)
            .where(
                CustomerUser.department_id == customer.department.id,
                CustomerUser.is_active.is_(True),
            )
            .order_by(CustomerUser.is_primary.desc(), CustomerUser.name, CustomerUser.id)
        )
    ).scalars()
    dept = customer.department
    bought, used = (await hours_by_department(session, [dept.id])).get(dept.id, (0, 0))
    return {
        "department": {
            "name": dept.name,
            "department_type": dept.department_type,
            "location": dept.location,
            "hosting": dept.hosting,
        },
        # Totals only: the admin's time-entry notes are never sent here.
        "plan": {
            "name": dept.plan_name,
            "renews_on": dept.plan_renews_on.isoformat() if dept.plan_renews_on else None,
            "minutes_bought": bought,
            "minutes_used": used,
        },
        "contacts": [
            {
                "id": c.id,
                "name": c.name,
                "role": c.role,
                "email": c.email,
                "phone": c.phone,
                "is_primary": c.is_primary,
            }
            for c in contacts
        ],
    }


def _ticket_summary(ticket: Ticket) -> dict[str, Any]:
    return {
        "id": ticket.id,
        "subject": ticket.subject,
        "status": ticket.status,
        "created_at": ticket.created_at.isoformat() + "Z",
        "last_activity_at": ticket.last_activity_at.isoformat() + "Z",
    }


@router.get("/tickets")
async def list_tickets(
    response: Response,
    page: int = Query(default=1, ge=1, le=100000),
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _no_store(response)
    rows = list(
        (
            await session.execute(
                select(Ticket)
                .where(Ticket.department_id == customer.department.id)
                .order_by(Ticket.last_activity_at.desc(), Ticket.id.desc())
                .offset((page - 1) * PAGE_SIZE)
                .limit(PAGE_SIZE + 1)
            )
        ).scalars()
    )
    return {
        "tickets": [_ticket_summary(t) for t in rows[:PAGE_SIZE]],
        "page": page,
        "has_next": len(rows) > PAGE_SIZE,
    }


async def _user_limit(user_id: int, bucket: str, limit: int) -> None:
    if not await hit(get_redis(), f"{bucket}:{user_id}", limit, 3600):
        raise HTTPException(status_code=429, detail="Too many messages. Try again in an hour.")


class SuggestionQuery(BaseModel):
    text: str = Field(default="", max_length=2000)


# POST, so the draft is never in a URL, where access logs and proxies keep it.
@router.post("/help-suggestions")
async def help_suggestions(
    payload: SuggestionQuery,
    response: Response,
    customer: Customer = Depends(require_customer),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Guides from /help that may answer what the contact is typing into a
    new ticket. The text is only matched, never stored or logged."""
    _no_store(response)
    if not await hit(get_redis(), f"suggest:{customer.user.id}", SUGGESTIONS_PER_HOUR, 3600):
        raise HTTPException(status_code=429, detail="Too many requests. Try again later.")
    found = suggest(help_pages(settings), payload.text)
    return {"suggestions": [{"url": s.url, "title": s.title, "snippet": s.snippet} for s in found]}


@router.post("/tickets", status_code=201)
async def create_ticket(
    payload: NewTicket,
    request: Request,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _no_store(response)
    _refuse_if_too_long(payload.body)
    await _user_limit(customer.user.id, "ticket", TICKETS_PER_HOUR)
    now = utcnow()
    ticket = Ticket(
        department_id=customer.department.id,
        opened_by=customer.user.id,
        subject=payload.subject,
        status="new",
        priority=DEFAULT_PRIORITY,
        waiting_since=now,
        created_at=now,
        last_activity_at=now,
    )
    session.add(ticket)
    await session.flush()
    first = TicketMessage(
        ticket_id=ticket.id,
        author_type="customer",
        customer_user_id=customer.user.id,
        body=payload.body,
        created_at=now,
    )
    session.add(first)
    await audit(
        session, request, settings, "ticket_opened", customer.user.id, f"ticket:{ticket.id}"
    )
    await notify_ticket_opened(session, settings, ticket, customer.department)
    await session.commit()
    # message_id lets the portal attach files to the first message.
    return {"id": ticket.id, "message_id": first.id}


async def _department_ticket(
    session: AsyncSession, customer: Customer, ticket_id: int, lock: bool = False
) -> Ticket:
    query = select(Ticket).where(
        Ticket.id == ticket_id, Ticket.department_id == customer.department.id
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    ticket = (await session.execute(query)).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    return ticket


@router.get("/tickets/{ticket_id}")
async def get_ticket(
    ticket_id: int,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    _no_store(response)
    ticket = await _department_ticket(session, customer, ticket_id)
    rows = (
        await session.execute(
            select(TicketMessage, CustomerUser.name)
            .outerjoin(CustomerUser, CustomerUser.id == TicketMessage.customer_user_id)
            .where(TicketMessage.ticket_id == ticket.id)
            .order_by(TicketMessage.id)
        )
    ).all()
    files = await attachments_by_message(session, ticket.id)
    messages = []
    for message, customer_name in rows:
        if message.author_type == "admin":
            author = SUPPORT_NAME
        else:
            author = customer_name or "Former contact"
        messages.append(
            {
                "id": message.id,
                "author_type": message.author_type,
                "author_name": author,
                "body": message.body,
                "created_at": message.created_at.isoformat() + "Z",
                "attachments": [
                    {"id": a.id, "filename": a.filename, "size": a.size_bytes}
                    for a in files.get(message.id, [])
                ],
            }
        )
    rating = (
        await session.execute(select(TicketRating).where(TicketRating.ticket_id == ticket.id))
    ).scalar_one_or_none()
    return {
        "ticket": _ticket_summary(ticket),
        "messages": messages,
        "rating": _rating(rating),
    }


def _rating(rating: TicketRating | None) -> dict[str, Any] | None:
    if rating is None:
        return None
    return {"score": rating.score, "comment": rating.comment}


async def upsert_rating(
    session: AsyncSession,
    ticket_id: int,
    user_id: int,
    score: int,
    comment: str,
    now: datetime,
) -> None:
    """Insert or replace a ticket's rating, keeping its first created_at.
    One upsert on the unique ticket_id: a locking read for a missing row
    would take a gap lock that a first rating on another ticket can
    deadlock with."""
    upsert = mysql_insert(TicketRating).values(
        ticket_id=ticket_id,
        customer_user_id=user_id,
        score=score,
        comment=comment,
        created_at=now,
        updated_at=now,
    )
    await session.execute(
        upsert.on_duplicate_key_update(
            customer_user_id=upsert.inserted.customer_user_id,
            score=upsert.inserted.score,
            comment=upsert.inserted.comment,
            updated_at=upsert.inserted.updated_at,
        )
    )


@router.put("/tickets/{ticket_id}/rating")
async def rate_ticket(
    ticket_id: int,
    payload: NewRating,
    request: Request,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Rate the help on a resolved or closed ticket. One rating per ticket;
    rating again replaces it. Locking the ticket keeps two contacts' ratings
    from racing."""
    _no_store(response)
    await _user_limit(customer.user.id, "message", MESSAGES_PER_HOUR)
    ticket = await _department_ticket(session, customer, ticket_id, lock=True)
    if ticket.status not in TICKET_CLOSED:
        await session.rollback()
        raise HTTPException(
            status_code=409, detail="You can rate a ticket once it is resolved or closed."
        )
    now = utcnow()
    await upsert_rating(session, ticket.id, customer.user.id, payload.score, payload.comment, now)
    rating = TicketRating(score=payload.score, comment=payload.comment)
    await audit(
        session,
        request,
        settings,
        "ticket_rated",
        customer.user.id,
        f"ticket:{ticket.id} score:{payload.score}",
    )
    await session.commit()
    return {"rating": _rating(rating)}


@router.post("/tickets/{ticket_id}/messages", status_code=201)
async def add_message(
    ticket_id: int,
    payload: NewMessage,
    request: Request,
    response: Response,
    customer: Customer = Depends(require_customer),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    _no_store(response)
    _refuse_if_too_long(payload.body)
    await _user_limit(customer.user.id, "message", MESSAGES_PER_HOUR)
    ticket = await _department_ticket(session, customer, ticket_id, lock=True)
    if ticket.status not in TICKET_REOPENABLE:
        await session.rollback()
        raise HTTPException(
            status_code=409, detail="This ticket is closed. Open a new ticket to continue."
        )
    now = utcnow()
    message = TicketMessage(
        ticket_id=ticket.id,
        author_type="customer",
        customer_user_id=customer.user.id,
        body=payload.body,
        created_at=now,
    )
    session.add(message)
    ticket.status = "waiting_on_us"
    mark_waiting(ticket, now)
    ticket.last_activity_at = now
    await audit(session, request, settings, "ticket_reply", customer.user.id, f"ticket:{ticket.id}")
    await notify_customer_replied(session, settings, ticket, customer.department)
    await session.commit()
    return {"id": message.id, "status": ticket.status}
