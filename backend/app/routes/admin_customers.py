"""Admin pages for customers: departments, contacts, invite links and tickets."""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from app.admin_auth import audit, check_csrf, require_admin, utcnow
from app.admin_nav import admin_nav
from app.attachments import (
    ALLOWED_TEXT,
    MAX_FILES_PER_MESSAGE,
    AttachmentError,
    attachments_by_message,
    remove_stored,
    size_text,
    store_upload,
)
from app.config import Settings, get_settings
from app.db import get_session
from app.follow_ups import panel
from app.forms import PHONE_RE, Text, _email, errors_by_field, fits_text
from app.history import NOTE_KIND_LABELS, department_history
from app.mail import (
    delivery_text,
    email_only_contact,
    mail_enabled,
    notify_support_replied,
    reading_enabled,
)
from app.models import (
    DEPARTMENT_TYPES,
    HOSTING_CHOICES,
    TICKET_AWAITING_SUPPORT,
    TICKET_PRIORITIES,
    TICKET_STATUSES,
    AdminSession,
    AdminUser,
    CannedReply,
    ContactMessage,
    CustomerInvite,
    CustomerPasskey,
    CustomerUser,
    Department,
    EmailOutbox,
    HourBlock,
    Quote,
    QuoteRequest,
    ResponseTarget,
    Ticket,
    TicketAttachment,
    TicketMessage,
)
from app.portal_auth import end_all_sessions
from app.quotes import QUOTE_STATUS_LABELS, money
from app.security import new_token, same_text, token_hash
from app.support import (
    PRIORITY_LABELS,
    TICKET_CLOSED,
    category_labels,
    due_at,
    hours_by_department,
    hours_text,
    mark_waiting,
    overdue_clause,
    plan_version,
    response_targets,
    ticket_tools,
    unassigned_clause,
)
from app.ticket_followup import follow_up_state
from app.web import render

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])

NO_STORE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"}
PAGE_SIZE = 50
# How much of its history a department's own page shows.
HISTORY_SHOWN = 10
TICKET_LABELS = {
    "new": "New",
    "waiting_on_us": "Waiting on you",
    "waiting_on_customer": "Waiting on customer",
    "resolved": "Resolved",
    "closed": "Closed",
}
DEPARTMENT_LABELS = {
    "volunteer": "Volunteer",
    "combination": "Combination",
    "career": "Career",
    "other": "Other",
}
HOSTING_LABELS = {
    "not_installed": "Not installed yet",
    "unraid": "Unraid",
    "docker": "Docker on Linux",
    "cloud": "Cloud server",
    "other": "Other",
    "unsure": "Not sure",
}

Auth = tuple[AdminSession, AdminUser]


class DepartmentForm(BaseModel):
    name: Text = Field(min_length=2, max_length=200)
    department_type: Text
    location: Text = Field(default="", max_length=200)
    hosting: Text
    admin_notes: str = Field(default="", max_length=10000)

    @field_validator("department_type")
    @classmethod
    def _dept(cls, value: str) -> str:
        if value not in DEPARTMENT_TYPES:
            raise ValueError("Choose a department type")
        return value

    @field_validator("hosting")
    @classmethod
    def _hosting(cls, value: str) -> str:
        if value not in HOSTING_CHOICES:
            raise ValueError("Choose where The Logbook runs")
        return value


class ContactPersonForm(BaseModel):
    name: Text = Field(min_length=2, max_length=200)
    email: Text
    role: Text = Field(default="", max_length=200)
    phone: Text = Field(default="", max_length=40)
    is_primary: bool = False

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        return _email(value.lower())

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        if not PHONE_RE.match(value):
            raise ValueError("Use digits, spaces and + ( ) - only")
        return value


def department_version(dept: Department) -> str:
    raw = "\0".join(
        [dept.name, dept.department_type, dept.location, dept.hosting, dept.admin_notes]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _base_context(auth: Auth) -> dict[str, Any]:
    admin_session, user = auth
    return {
        "user": user,
        "csrf_token": admin_session.csrf_token,
        "department_types": DEPARTMENT_LABELS,
        "hosting_choices": HOSTING_LABELS,
        "ticket_labels": TICKET_LABELS,
        "priority_labels": PRIORITY_LABELS,
        "hours_text": hours_text,
    }


async def _form_dict(request: Request) -> dict[str, str]:
    form = await request.form()
    return {k: str(v) for k, v in form.items() if isinstance(v, str)}


# Departments --------------------------------------------------------------


async def _departments_page(
    request: Request,
    session: AsyncSession,
    auth: Auth,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    status_code: int = 200,
) -> Response:
    contact_count = (
        select(CustomerUser.department_id, func.count().label("n"))
        .group_by(CustomerUser.department_id)
        .subquery()
    )
    open_count = (
        select(Ticket.department_id, func.count().label("n"))
        .where(Ticket.status.in_(("new", "waiting_on_us", "waiting_on_customer")))
        .group_by(Ticket.department_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(Department, contact_count.c.n, open_count.c.n)
            .outerjoin(contact_count, contact_count.c.department_id == Department.id)
            .outerjoin(open_count, open_count.c.department_id == Department.id)
            .order_by(Department.name, Department.id)
        )
    ).all()
    return render(
        request,
        "admin/departments.html",
        {
            **_base_context(auth),
            "departments": [
                {"dept": d, "contacts": c or 0, "open_tickets": t or 0} for d, c, t in rows
            ],
            "values": values or {},
            "errors": errors or {},
        },
        status_code=status_code,
        headers=NO_STORE,
    )


@router.get("/departments", response_class=HTMLResponse)
async def departments(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    return await _departments_page(request, session, auth)


@router.post("/departments")
async def create_department(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _form_dict(request)
    try:
        data = DepartmentForm(**values)
    except ValidationError as exc:
        return await _departments_page(request, session, auth, values, errors_by_field(exc), 422)
    dept = Department(**data.model_dump())
    session.add(dept)
    await session.flush()
    await audit(
        session, request, settings, "department_created", auth[1].id, f"department:{dept.id}"
    )
    await session.commit()
    return RedirectResponse(f"/admin/departments/{dept.id}", status_code=303)


def _contact_state(contact: CustomerUser, pending: CustomerInvite | None) -> str:
    if not contact.is_active:
        return "Disabled"
    if contact.totp_enabled and contact.password_hash:
        return "Signed up"
    if pending is not None:
        return f"Invited, link works until {pending.expires_at.strftime('%Y-%m-%d %H:%M')} UTC"
    return "No sign-in yet"


async def _department_page(
    request: Request,
    session: AsyncSession,
    auth: Auth,
    dept: Department,
    *,
    dept_values: dict[str, str] | None = None,
    dept_errors: dict[str, str] | None = None,
    contact_values: dict[str, str] | None = None,
    contact_errors: dict[str, str] | None = None,
    plan_values: dict[str, str] | None = None,
    plan_errors: dict[str, str] | None = None,
    hours_values: dict[str, str] | None = None,
    hours_errors: dict[str, str] | None = None,
    status_code: int = 200,
) -> Response:
    contacts = list(
        (
            await session.execute(
                select(CustomerUser)
                .where(CustomerUser.department_id == dept.id)
                .order_by(CustomerUser.is_primary.desc(), CustomerUser.name, CustomerUser.id)
            )
        ).scalars()
    )
    pending: dict[int, CustomerInvite] = {}
    if contacts:
        invites = (
            await session.execute(
                select(CustomerInvite)
                .where(
                    CustomerInvite.user_id.in_([c.id for c in contacts]),
                    CustomerInvite.used_at.is_(None),
                    CustomerInvite.expires_at > utcnow(),
                )
                .order_by(CustomerInvite.expires_at)
            )
        ).scalars()
        for invite in invites:
            pending[invite.user_id] = invite
    tickets = list(
        (
            await session.execute(
                select(Ticket)
                .where(Ticket.department_id == dept.id)
                .order_by(Ticket.last_activity_at.desc(), Ticket.id.desc())
                .limit(20)
            )
        ).scalars()
    )
    blocks = list(
        (
            await session.execute(
                select(HourBlock)
                .where(HourBlock.department_id == dept.id)
                .order_by(HourBlock.purchased_on.desc(), HourBlock.id.desc())
            )
        ).scalars()
    )
    bought, used = (await hours_by_department(session, [dept.id])).get(dept.id, (0, 0))
    quotes = list(
        (
            await session.execute(
                select(Quote).where(Quote.department_id == dept.id).order_by(Quote.id.desc())
            )
        ).scalars()
    )
    entries, older = await department_history(session, dept.id, TICKET_LABELS, limit=HISTORY_SHOWN)
    values = dept_values or {
        "name": dept.name,
        "department_type": dept.department_type,
        "location": dept.location,
        "hosting": dept.hosting,
        "admin_notes": dept.admin_notes,
    }
    return render(
        request,
        "admin/department.html",
        {
            **_base_context(auth),
            "dept": dept,
            "version": department_version(dept),
            "follow_up": await panel(session, "department", dept.id, utcnow()),
            "entries": entries,
            "older": older,
            "note_kinds": NOTE_KIND_LABELS,
            "values": values,
            "errors": dept_errors or {},
            "contacts": [{"c": c, "state": _contact_state(c, pending.get(c.id))} for c in contacts],
            "contact_values": contact_values or {},
            "contact_errors": contact_errors or {},
            "tickets": tickets,
            "hour_blocks": blocks,
            "quotes": quotes,
            "quote_labels": QUOTE_STATUS_LABELS,
            "money": money,
            "minutes_bought": bought,
            "minutes_used": used,
            "today": utcnow().date().isoformat(),
            "plan_values": plan_values
            or {
                "plan_name": dept.plan_name,
                "plan_renews_on": (dept.plan_renews_on.isoformat() if dept.plan_renews_on else ""),
                "logbook_version": dept.logbook_version,
            },
            "plan_errors": plan_errors or {},
            "plan_version": plan_version(dept),
            "hours_values": hours_values or {},
            "hours_errors": hours_errors or {},
        },
        status_code=status_code,
        headers=NO_STORE,
    )


async def _get_department(session: AsyncSession, dept_id: int, lock: bool = False) -> Department:
    query = select(Department).where(Department.id == dept_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    dept = (await session.execute(query)).scalar_one_or_none()
    if dept is None:
        raise HTTPException(status_code=404)
    return dept


@router.get("/departments/{dept_id}", response_class=HTMLResponse)
async def department_detail(
    dept_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    dept = await _get_department(session, dept_id)
    return await _department_page(request, session, auth, dept)


@router.post("/departments/{dept_id}")
async def update_department(
    dept_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _form_dict(request)
    dept = await _get_department(session, dept_id, lock=True)
    if not same_text(values.get("version", ""), department_version(dept)):
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "This department changed after you opened it. "
                "Reload it and make your change again."
            ),
        )
    try:
        data = DepartmentForm(**values)
    except ValidationError as exc:
        return await _department_page(
            request,
            session,
            auth,
            dept,
            dept_values=values,
            dept_errors=errors_by_field(exc),
            status_code=422,
        )
    for key, value in data.model_dump().items():
        setattr(dept, key, value)
    await audit(
        session, request, settings, "department_updated", auth[1].id, f"department:{dept.id}"
    )
    await session.commit()
    return RedirectResponse(f"/admin/departments/{dept.id}", status_code=303)


async def _clear_primary(session: AsyncSession, dept_id: int) -> None:
    await session.execute(
        update(CustomerUser).where(CustomerUser.department_id == dept_id).values(is_primary=False)
    )


@router.post("/departments/{dept_id}/contacts")
async def add_contact(
    dept_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _form_dict(request)
    dept = await _get_department(session, dept_id, lock=True)
    try:
        data = ContactPersonForm(**{**values, "is_primary": values.get("is_primary") == "on"})
    except ValidationError as exc:
        return await _department_page(
            request,
            session,
            auth,
            dept,
            contact_values=values,
            contact_errors=errors_by_field(exc),
            status_code=422,
        )
    taken = (
        await session.execute(select(CustomerUser.id).where(CustomerUser.email == data.email))
    ).first()
    has_contacts = (
        await session.execute(select(CustomerUser.id).where(CustomerUser.department_id == dept.id))
    ).first()
    if taken is not None:
        return await _department_page(
            request,
            session,
            auth,
            dept,
            contact_values=values,
            contact_errors={"email": "Another contact already uses this email"},
            status_code=422,
        )
    # The first contact of a department is its primary contact.
    is_primary = data.is_primary or has_contacts is None
    if is_primary:
        await _clear_primary(session, dept.id)
    contact = CustomerUser(
        department_id=dept.id,
        name=data.name,
        email=data.email,
        role=data.role,
        phone=data.phone,
        is_primary=is_primary,
        totp_enabled=False,
        failed_logins=0,
        is_active=True,
    )
    session.add(contact)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        dept = await _get_department(session, dept_id)
        return await _department_page(
            request,
            session,
            auth,
            dept,
            contact_values=values,
            contact_errors={"email": "Another contact already uses this email"},
            status_code=422,
        )
    await audit(session, request, settings, "contact_added", auth[1].id, f"customer:{contact.id}")
    await session.commit()
    return RedirectResponse(f"/admin/departments/{dept.id}", status_code=303)


async def _get_contact(session: AsyncSession, contact_id: int) -> CustomerUser:
    contact = (
        await session.execute(
            select(CustomerUser)
            .where(CustomerUser.id == contact_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if contact is None:
        raise HTTPException(status_code=404)
    return contact


@router.post("/customers/{contact_id}/invite", response_class=HTMLResponse)
async def invite_contact(
    contact_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Make a one-time sign-up link. For a contact who already signed up this
    resets their sign-in: the password, authenticator and passkeys are cleared
    and they are signed out everywhere until they use the new link."""
    await check_csrf(request, auth[0])
    form = await request.form()
    intent = str(form.get("intent") or "")
    if intent not in ("invite", "reset"):
        raise HTTPException(status_code=422, detail="Unknown action")
    contact = await _get_contact(session, contact_id)
    if not contact.is_active:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Enable this contact before inviting them.")
    was_set_up = bool(contact.password_hash or contact.totp_enabled)
    # The page's button says "Create invite link" or "Reset sign-in" from the
    # state it saw. If the contact finished signing up since then, a stale
    # "Create invite link" must not wipe the sign-in they just set up.
    if (intent == "reset") != was_set_up:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "This contact's sign-in changed after you opened the page. "
                "Reload it and choose again."
            ),
        )
    contact.password_hash = None
    contact.totp_secret_enc = None
    contact.totp_enabled = False
    contact.totp_last_step = None
    contact.failed_logins = 0
    contact.locked_until = None
    await session.execute(delete(CustomerPasskey).where(CustomerPasskey.user_id == contact.id))
    await end_all_sessions(session, contact.id)
    # Only the newest link works.
    await session.execute(
        delete(CustomerInvite).where(
            CustomerInvite.user_id == contact.id, CustomerInvite.used_at.is_(None)
        )
    )
    token = new_token()
    expires_at = utcnow() + timedelta(days=settings.portal_invite_days)
    session.add(
        CustomerInvite(
            token_hash=token_hash(token),
            user_id=contact.id,
            created_by=auth[1].id,
            expires_at=expires_at,
        )
    )
    await audit(
        session,
        request,
        settings,
        "contact_signin_reset" if was_set_up else "contact_invited",
        auth[1].id,
        f"customer:{contact.id}",
    )
    await session.commit()
    # The token goes in the fragment, which browsers never send to a server,
    # so it stays out of access logs and Referer headers.
    link = f"{settings.public_base_url}/portal/invite#{token}"
    return render(
        request,
        "admin/invite_link.html",
        {
            **_base_context(auth),
            "contact": contact,
            "link": link,
            "expires_at": expires_at,
            "was_set_up": was_set_up,
        },
        headers=NO_STORE,
    )


@router.post("/customers/{contact_id}/active")
async def set_contact_active(
    contact_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    form = await request.form()
    active = form.get("active") == "1"
    contact = await _get_contact(session, contact_id)
    contact.is_active = active
    if not active:
        await end_all_sessions(session, contact.id)
        await session.execute(
            delete(CustomerInvite).where(
                CustomerInvite.user_id == contact.id, CustomerInvite.used_at.is_(None)
            )
        )
    await audit(
        session,
        request,
        settings,
        "contact_enabled" if active else "contact_disabled",
        auth[1].id,
        f"customer:{contact.id}",
    )
    await session.commit()
    return RedirectResponse(f"/admin/departments/{contact.department_id}", status_code=303)


@router.post("/customers/{contact_id}/primary")
async def make_primary(
    contact_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    contact = await _get_contact(session, contact_id)
    await _clear_primary(session, contact.department_id)
    contact.is_primary = True
    await audit(session, request, settings, "contact_primary", auth[1].id, f"customer:{contact.id}")
    await session.commit()
    return RedirectResponse(f"/admin/departments/{contact.department_id}", status_code=303)


# Tickets ------------------------------------------------------------------


@router.get("/tickets", response_class=HTMLResponse)
async def tickets(
    request: Request,
    status: str | None = None,
    priority: str | None = None,
    assignee: str | None = None,
    overdue: str | None = None,
    page: int = Query(default=1, ge=1, le=100000),
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """The queue. Filters combine; an unknown filter value matches nothing."""
    now = utcnow()
    query = (
        select(Ticket, Department.name, AdminUser.email)
        .join(Department, Department.id == Ticket.department_id)
        .outerjoin(AdminUser, AdminUser.id == Ticket.assignee_id)
        .order_by(Ticket.last_activity_at.desc(), Ticket.id.desc())
        .offset((page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE + 1)
    )
    if status == "waiting":
        query = query.where(Ticket.status.in_(TICKET_AWAITING_SUPPORT))
    elif status == "open":
        query = query.where(Ticket.status.not_in(TICKET_CLOSED))
    elif status:
        query = query.where(Ticket.status == (status if status in TICKET_STATUSES else "__none__"))
    if priority:
        query = query.where(
            Ticket.priority == (priority if priority in TICKET_PRIORITIES else "__")
        )
    if assignee == "me":
        query = query.where(Ticket.assignee_id == auth[1].id)
    elif assignee == "none":
        query = query.where(unassigned_clause())
    elif assignee:
        valid = re.fullmatch(r"[0-9]{1,9}", assignee)
        query = query.where(Ticket.assignee_id == (int(assignee) if valid else -1))
    if overdue:
        query = query.join(ResponseTarget, ResponseTarget.priority == Ticket.priority).where(
            overdue_clause(now)
        )
    rows = (await session.execute(query)).all()
    targets = await response_targets(session)
    filters = {"status": status, "priority": priority, "assignee": assignee, "overdue": overdue}

    def link(target: int) -> str:
        params: dict[str, str | int] = {k: v for k, v in filters.items() if v}
        if target > 1:
            params["page"] = target
        query_string = urlencode(sorted(params.items()))
        return f"/admin/tickets?{query_string}" if query_string else "/admin/tickets"

    admins = list(
        (
            await session.execute(
                select(AdminUser).where(AdminUser.is_active.is_(True)).order_by(AdminUser.email)
            )
        ).scalars()
    )
    return render(
        request,
        "admin/tickets.html",
        {
            **_base_context(auth),
            "rows": [
                {"t": t, "dept": d, "assignee": a, "due": due_at(t, targets)}
                for t, d, a in rows[:PAGE_SIZE]
            ],
            "now": now,
            "category_labels": await category_labels(session),
            "filters": {k: v or "" for k, v in filters.items()},
            "statuses": TICKET_STATUSES,
            "admins": admins,
            "prev": link(page - 1) if page > 1 else None,
            "next": link(page + 1) if len(rows) > PAGE_SIZE else None,
        },
        headers=NO_STORE,
    )


def ticket_version(ticket: Ticket, last_message_id: int | None) -> str:
    """What the admin saw: the status and the newest message.

    Saving compares it with the ticket as it is now, so a status chosen from
    a page opened before the customer replied is refused rather than closing
    over a reply nobody read.
    """
    return f"{ticket.status}:{last_message_id or 0}"


async def _last_message_id(
    session: AsyncSession, ticket_id: int, locking: bool = False
) -> int | None:
    query = select(func.max(TicketMessage.id)).where(TicketMessage.ticket_id == ticket_id)
    if locking:
        # Under REPEATABLE READ a plain SELECT answers from the snapshot taken
        # at the transaction's first read (the session check), which can
        # predate a reply committed just before the ticket lock. A locking
        # read sees the latest committed rows.
        query = query.with_for_update()
    return (await session.execute(query)).scalar_one()


async def _source_inquiry(session: AsyncSession, ticket_id: int) -> dict[str, str] | None:
    """The quote request or contact message a ticket was made from."""
    for model, path, label in (
        (QuoteRequest, "quotes", "quote request"),
        (ContactMessage, "contacts", "contact message"),
    ):
        item_id = (
            await session.execute(select(model.id).where(model.ticket_id == ticket_id).limit(1))
        ).scalar_one_or_none()
        if item_id is not None:
            return {"href": f"/admin/{path}/{item_id}", "label": label}
    return None


async def _reply_emails(session: AsyncSession, ticket_id: int) -> dict[int, EmailOutbox]:
    """For replies that were emailed in full: message id to its email."""
    rows = await session.execute(
        select(TicketMessage.id, EmailOutbox)
        .join(EmailOutbox, EmailOutbox.id == TicketMessage.email_id)
        .where(TicketMessage.ticket_id == ticket_id)
    )
    return {message_id: email for message_id, email in rows.all()}


async def _ticket_page(
    request: Request,
    session: AsyncSession,
    auth: Auth,
    ticket: Ticket,
    problem: str = "",
    body: str = "",
    status_code: int = 200,
    locking: bool = False,
    extra: dict[str, Any] | None = None,
) -> Response:
    dept = await _get_department(session, ticket.department_id)
    query = (
        select(TicketMessage, CustomerUser.name, AdminUser.email)
        .outerjoin(CustomerUser, CustomerUser.id == TicketMessage.customer_user_id)
        .outerjoin(AdminUser, AdminUser.id == TicketMessage.admin_user_id)
        .where(TicketMessage.ticket_id == ticket.id)
        .order_by(TicketMessage.id)
    )
    if locking:
        # Same reason as _last_message_id: inside a transaction that started
        # before the ticket lock, only a locking read shows the newest reply.
        query = query.with_for_update(of=TicketMessage)
    rows = (await session.execute(query)).all()
    tools = await ticket_tools(session, ticket)
    settings = get_settings()
    return render(
        request,
        "admin/ticket.html",
        {
            **_base_context(auth),
            **tools,
            "attachments": await attachments_by_message(session, ticket.id),
            "size_text": size_text,
            "max_files": MAX_FILES_PER_MESSAGE,
            "allowed_files": ALLOWED_TEXT,
            "ticket": ticket,
            "dept": dept,
            "messages": rows,
            "now_utc": utcnow(),
            "today": utcnow().date().isoformat(),
            "followup": await follow_up_state(session, settings, ticket),
            "source": await _source_inquiry(session, ticket.id),
            "reply_emails": await _reply_emails(session, ticket.id),
            "delivery_text": delivery_text,
            "email_contact": await email_only_contact(session, ticket),
            "mail_on": mail_enabled(settings),
            "mail_from": settings.mail_from,
            "reading_on": reading_enabled(settings),
            "answer": "",
            "statuses": TICKET_STATUSES,
            "problem": problem,
            "body": body,
            "version": ticket_version(ticket, rows[-1][0].id if rows else None),
            "time_form": None,
            "note_draft": "",
            "chosen_status": None,
            **(extra or {}),
        },
        status_code=status_code,
        headers=NO_STORE,
    )


@router.get("/tickets/{ticket_id}", response_class=HTMLResponse)
async def ticket_detail(
    ticket_id: int,
    request: Request,
    canned: int | None = Query(default=None, ge=1),
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    ticket = await session.get(Ticket, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404)
    body = ""
    if canned is not None:
        # "Use" on a saved reply reloads the page with it in the reply box;
        # admin pages run no script, so this is how it gets there.
        reply = await session.get(CannedReply, canned)
        if reply is not None:
            body = reply.body
    return await _ticket_page(request, session, auth, ticket, body=body)


@router.post("/tickets/{ticket_id}", response_class=HTMLResponse)
async def ticket_reply(
    ticket_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Reply to the customer and/or change the status, in one step."""
    # The form may carry files: free the database connection used for the
    # sign-in check while the body arrives.
    await session.commit()
    await check_csrf(request, auth[0])
    form = await request.form()
    new_status = str(form.get("status") or "")
    body = str(form.get("body") or "").strip()
    # A file input with nothing chosen still sends one empty, unnamed part.
    uploads = [f for f in form.getlist("files") if isinstance(f, UploadFile) and f.filename]
    ticket = (
        await session.execute(
            select(Ticket)
            .where(Ticket.id == ticket_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404)
    if new_status not in TICKET_STATUSES:
        await session.rollback()
        raise HTTPException(status_code=422, detail="Unknown status")
    current = ticket_version(ticket, await _last_message_id(session, ticket.id, locking=True))
    if not same_text(str(form.get("version") or ""), current):
        # Show the latest conversation with the unsent draft kept in the box,
        # so the admin can read what changed and send again.
        return await _ticket_page(
            request,
            session,
            auth,
            ticket,
            "This ticket changed after you opened it, perhaps with a new reply. "
            "Read the latest messages, then choose the status and send again. "
            "Your reply has not been sent yet.",
            body[:20000],
            409,
            locking=True,
        )
    # A refused reply keeps the status the admin chose, as well as the text.
    kept = {"chosen_status": new_status}
    if len(body) > 20000 or not fits_text(body):
        return await _ticket_page(
            request,
            session,
            auth,
            ticket,
            "The reply is too long.",
            body[:20000],
            422,
            extra=kept,
        )
    if uploads and not body:
        return await _ticket_page(
            request,
            session,
            auth,
            ticket,
            "Write a short note to go with the files, then choose them again.",
            body,
            422,
            extra=kept,
        )
    if len(uploads) > MAX_FILES_PER_MESSAGE:
        return await _ticket_page(
            request,
            session,
            auth,
            ticket,
            f"Attach up to {MAX_FILES_PER_MESSAGE} files to one reply. Choose them again.",
            body,
            422,
            extra=kept,
        )
    email_contact = await email_only_contact(session, ticket) if body else None
    if email_contact is not None:
        problem = ""
        if not mail_enabled(settings):
            problem = (
                f"Email is off, and {email_contact.name} has no portal sign-in, "
                "so this reply cannot reach them. Nothing was sent."
            )
        elif uploads:
            problem = (
                f"Files cannot go by email, and {email_contact.name} has no portal sign-in. "
                "Invite them from the department page to share files, or send the reply "
                "without them. Nothing was sent."
            )
        if problem:
            return await _ticket_page(
                request, session, auth, ticket, problem, body, 422, locking=True, extra=kept
            )
    # Files are checked and saved before anything changes in the database,
    # so a refused file leaves the ticket exactly as it was.
    stored = []
    try:
        for upload in uploads:
            stored.append(await store_upload(settings, upload))
    except AttachmentError as exc:
        remove_stored(settings, [s.key for s in stored])
        return await _ticket_page(
            request,
            session,
            auth,
            ticket,
            f"{exc} Nothing was sent; choose the files again.",
            body,
            422,
            locking=True,
            extra=kept,
        )
    stored_keys = [s.key for s in stored]
    now = utcnow()
    if body:
        message = TicketMessage(
            ticket_id=ticket.id,
            author_type="admin",
            admin_user_id=auth[1].id,
            body=body,
            created_at=now,
        )
        session.add(message)
        ticket.last_activity_at = now
        if stored:
            await session.flush()
            for item in stored:
                session.add(
                    TicketAttachment(
                        ticket_id=ticket.id,
                        message_id=message.id,
                        storage_key=item.key,
                        filename=item.filename,
                        content_type=item.content_type,
                        size_bytes=item.size_bytes,
                        sha256=item.sha256,
                        created_at=now,
                    )
                )
    changed = new_status != ticket.status
    ticket.status = new_status
    mark_waiting(ticket, now, answered=bool(body))
    if body or changed:
        await audit(
            session,
            request,
            settings,
            "ticket_reply" if body else "ticket_status",
            auth[1].id,
            f"ticket:{ticket.id}:{new_status}",
        )
    if body:
        emailed = await notify_support_replied(session, settings, ticket, body)
        if emailed is not None:
            await session.flush()
            message.email_id = emailed.id
    try:
        await session.commit()
    except BaseException:
        remove_stored(settings, stored_keys)
        raise
    return RedirectResponse(f"/admin/tickets/{ticket.id}", status_code=303)


@router.post("/tickets/{ticket_id}/answer", response_class=HTMLResponse)
async def ticket_answer(
    ticket_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Add the emailed answer of a contact who has no portal sign-in."""
    await check_csrf(request, auth[0])
    form = await request.form()
    body = str(form.get("body") or "").strip()
    ticket = (
        await session.execute(
            select(Ticket)
            .where(Ticket.id == ticket_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404)
    contact = await email_only_contact(session, ticket)
    current = ticket_version(ticket, await _last_message_id(session, ticket.id, locking=True))
    problem, code = "", 422
    if contact is None:
        problem, code = "This contact answers in the portal. Nothing was added.", 409
    elif not same_text(str(form.get("version") or ""), current):
        problem = (
            "This ticket changed after you opened it. Read the latest messages, "
            "then add the answer again. It has not been added yet."
        )
        code = 409
    elif ticket.status == "closed":
        problem, code = "This ticket is closed. Change its status first.", 409
    elif not body:
        problem = "Paste their answer first."
    elif len(body) > 20000 or not fits_text(body):
        problem = "The answer is too long."
    if problem:
        return await _ticket_page(
            request,
            session,
            auth,
            ticket,
            problem,
            status_code=code,
            locking=True,
            extra={"answer": body[:20000]},
        )
    now = utcnow()
    session.add(
        TicketMessage(
            ticket_id=ticket.id,
            author_type="customer",
            customer_user_id=contact.id if contact else None,
            body=body,
            created_at=now,
        )
    )
    ticket.last_activity_at = now
    ticket.status = "waiting_on_us"
    mark_waiting(ticket, now)
    await audit(
        session, request, settings, "ticket_answer_added", auth[1].id, f"ticket:{ticket.id}"
    )
    await session.commit()
    return RedirectResponse(f"/admin/tickets/{ticket.id}", status_code=303)
