"""Admin pages for what arrives through the public forms: quote requests and
contact messages. An admin can reply by email, add the person's emailed
answer, turn the conversation into a ticket, or delete it."""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import audit, check_csrf, require_admin, utcnow
from app.admin_nav import admin_nav
from app.config import Settings, get_settings
from app.db import get_session
from app.follow_ups import move_to_department, panel
from app.mail import (
    delivery_text,
    email_inquiry_reply,
    forget_new_request_alerts,
    mail_enabled,
    reading_enabled,
)
from app.models import (
    CONTACT_STATUSES,
    DEFAULT_PRIORITY,
    REQUEST_STATUSES,
    TICKET_PRIORITIES,
    AdminSession,
    AdminUser,
    CannedReply,
    ContactMessage,
    CustomerUser,
    Department,
    EmailOutbox,
    InquiryReply,
    Quote,
    QuoteRequest,
    Ticket,
    TicketMessage,
    TicketNote,
)
from app.quotes import LOST_REASON_LABELS, QUOTE_STATUS_LABELS, money, read_lost
from app.sales import SOURCE_LABELS
from app.support import PRIORITY_LABELS, categories, mark_waiting
from app.web import render

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])

NO_STORE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"}
MAX_REPLY = 10000
CHANGED = (
    "This conversation changed after you opened it. Read the latest messages below, "
    "then try again. Nothing has been sent or saved yet."
)
SERVICE_LABELS = {
    "install": "Install help",
    "setup": "Full setup",
    "hourly": "Hourly sessions",
    "block": "Prepaid hours",
    "retainer": "Monthly support",
    "annual": "Annual support",
    "other": "Something else",
}

Auth = tuple[AdminSession, AdminUser]
Item = QuoteRequest | ContactMessage


@dataclass(frozen=True)
class Kind:
    """What differs between the two forms. name is used in audit entries and,
    with an s, in the page's address."""

    name: str
    model: Any
    statuses: tuple[str, ...]
    # The column of inquiry_replies that points at this kind.
    link: str
    # The status a new inquiry moves to once it has been answered.
    answered: str

    def path(self, item_id: int) -> str:
        return f"/admin/{self.name}s/{item_id}"


QUOTE = Kind("quote", QuoteRequest, REQUEST_STATUSES, "quote_request_id", "reviewed")
CONTACT = Kind("contact", ContactMessage, CONTACT_STATUSES, "contact_message_id", "replied")


def record_version(item: Item) -> str:
    """A fingerprint of the editable fields, sent with the edit form.

    Saving compares it with the row as it is now, so a save from a tab opened
    before someone else's edit is refused instead of overwriting their notes.
    """
    raw = f"{item.status}\0{item.admin_notes}"
    if isinstance(item, QuoteRequest):
        raw += f"\0{item.lost_reason}\0{item.lost_note}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def thread_version(item: Item, last_reply_id: int | None) -> str:
    """What the admin saw of the conversation. It changes with every message,
    so pressing Send twice cannot email the person twice."""
    return f"{last_reply_id or 0}:{item.ticket_id or 0}"


def person(item: Item) -> str:
    return item.contact_name if isinstance(item, QuoteRequest) else item.name


def organization(item: Item) -> str:
    return item.department_name if isinstance(item, QuoteRequest) else item.organization


def opening_message(item: Item) -> str:
    """The form as the first message of a ticket."""
    if isinstance(item, ContactMessage):
        return item.message
    if item.source == "website":
        lines = ["Quote request from the website"]
    else:
        lines = [f"Quote request ({SOURCE_LABELS.get(item.source, item.source).lower()})"]
    if item.services:
        lines.append("Help wanted: " + ", ".join(SERVICE_LABELS.get(s, s) for s in item.services))
    if item.member_count is not None:
        lines.append(f"Members: {item.member_count}")
    if item.timeline:
        lines.append(f"Timeline: {item.timeline}")
    text = "\n".join(lines)
    return f"{text}\n\n{item.message}" if item.message else text


async def _load(session: AsyncSession, kind: Kind, item_id: int, *, lock: bool = False) -> Item:
    query = select(kind.model).where(kind.model.id == item_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    item = (await session.execute(query)).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404)
    return item


async def _replies(
    session: AsyncSession, kind: Kind, item_id: int, *, locking: bool = False
) -> list[InquiryReply]:
    query = (
        select(InquiryReply)
        .where(getattr(InquiryReply, kind.link) == item_id)
        .order_by(InquiryReply.id)
    )
    if locking:
        # Under REPEATABLE READ a plain SELECT answers from the snapshot taken
        # at the session check, which can predate a reply saved just before
        # the lock on the inquiry. A locking read sees the latest rows.
        query = query.with_for_update()
    return list((await session.execute(query)).scalars())


async def _known_contact(
    session: AsyncSession, email: str
) -> tuple[CustomerUser, Department] | None:
    row = (
        await session.execute(
            select(CustomerUser, Department)
            .join(Department, Department.id == CustomerUser.department_id)
            .where(CustomerUser.email == email.lower())
        )
    ).first()
    return (row[0], row[1]) if row else None


async def _page(
    request: Request,
    session: AsyncSession,
    settings: Settings,
    auth: Auth,
    kind: Kind,
    item: Item,
    *,
    problem: str = "",
    body: str = "",
    answer: str = "",
    ticket_values: dict[str, str] | None = None,
    ticket_errors: dict[str, str] | None = None,
    quote_values: dict[str, str] | None = None,
    quote_errors: dict[str, str] | None = None,
    status_code: int = 200,
    locking: bool = False,
) -> Response:
    admin_session, user = auth
    replies = await _replies(session, kind, item.id, locking=locking)
    admins = dict((await session.execute(select(AdminUser.id, AdminUser.email))).all())
    email_ids = [r.email_id for r in replies if r.email_id is not None]
    emails = (
        {
            e.id: e
            for e in (
                await session.execute(select(EmailOutbox).where(EmailOutbox.id.in_(email_ids)))
            ).scalars()
        }
        if email_ids
        else {}
    )
    departments = list(
        (
            await session.execute(select(Department).order_by(Department.name, Department.id))
        ).scalars()
    )
    known = await _known_contact(session, item.email)
    name = organization(item).strip()
    same_name = [d.id for d in departments if d.name.casefold() == name.casefold()]
    guess = {
        "department": str(same_name[0]) if same_name else "new",
        "department_name": name,
    }
    quotations = (
        list(
            (
                await session.execute(
                    select(Quote).where(Quote.quote_request_id == item.id).order_by(Quote.id.desc())
                )
            ).scalars()
        )
        if kind is QUOTE
        else []
    )
    if ticket_values is None:
        ticket_values = {
            **guess,
            "subject": (
                f"Quote request: {name}"[:200] if isinstance(item, QuoteRequest) else item.subject
            ),
            "priority": DEFAULT_PRIORITY,
            "category": "",
        }
    return render(
        request,
        f"admin/{kind.name}.html",
        {
            "user": user,
            "csrf_token": admin_session.csrf_token,
            "item": item,
            "action": kind.path(item.id),
            "kind": kind.name,
            "kind_label": "quote request" if kind is QUOTE else "message",
            "statuses": kind.statuses,
            "follow_up": await panel(session, kind.name, item.id, utcnow()),
            "version": record_version(item),
            "thread_version": thread_version(item, replies[-1].id if replies else None),
            "person": person(item),
            "replies": [
                {
                    "r": r,
                    "admin": admins.get(r.admin_user_id),
                    "delivery": delivery_text(emails.get(r.email_id)),
                    "failed": r.email_id in emails and emails[r.email_id].gave_up_at is not None,
                }
                for r in replies
            ],
            "mail_on": mail_enabled(settings),
            "mail_from": settings.mail_from,
            "reading_on": reading_enabled(settings),
            "max_reply": MAX_REPLY,
            "canned": list(
                (await session.execute(select(CannedReply).order_by(CannedReply.title))).scalars()
            ),
            "departments": departments,
            "known": known,
            "priorities": PRIORITY_LABELS,
            "categories": [c for c in await categories(session) if c.is_active],
            "problem": problem,
            "body": body,
            "answer": answer,
            "values": ticket_values,
            "errors": ticket_errors or {},
            "quotations": quotations,
            "quote_values": quote_values or guess,
            "quote_errors": quote_errors or {},
            "quote_labels": QUOTE_STATUS_LABELS,
            "money": money,
            "lost_reasons": LOST_REASON_LABELS,
            "source_labels": SOURCE_LABELS,
            "service_labels": SERVICE_LABELS,
        },
        status_code=status_code,
        headers=NO_STORE,
    )


# The lists ----------------------------------------------------------------

PAGE_SIZE = 50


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
        return f"/admin/inquiries?{query}" if query else "/admin/inquiries"

    return {
        "prev": link(page - 1) if page > 1 else None,
        "next": link(page + 1) if has_next else None,
    }


async def _list(
    session: AsyncSession, kind: Kind, status: str | None, page: int
) -> tuple[list[Item], bool]:
    """One page, newest first, and whether another follows. A status this
    kind does not have matches nothing."""
    # One extra row tells whether a next page exists. id breaks ties between
    # submissions in the same second so rows never shift between pages.
    query = (
        select(kind.model)
        .order_by(kind.model.created_at.desc(), kind.model.id.desc())
        .offset((page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE + 1)
    )
    if status:
        query = query.where(
            kind.model.status == (status if status in kind.statuses else "__none__")
        )
    rows = list((await session.execute(query)).scalars())
    return rows[:PAGE_SIZE], len(rows) > PAGE_SIZE


@router.get("/inquiries", response_class=HTMLResponse)
async def inquiries(
    request: Request,
    status: str | None = None,
    qpage: int = Query(default=1, ge=1, le=100000),
    cpage: int = Query(default=1, ge=1, le=100000),
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    quotes, more_quotes = await _list(session, QUOTE, status, qpage)
    contacts, more_contacts = await _list(session, CONTACT, status, cpage)
    return render(
        request,
        "admin/inquiries.html",
        {
            "user": auth[1],
            "csrf_token": auth[0].csrf_token,
            "quotes": quotes,
            "contacts": contacts,
            "quote_pages": _pager(status, "qpage", qpage, more_quotes, cpage=cpage),
            "contact_pages": _pager(status, "cpage", cpage, more_contacts, qpage=qpage),
            "status": status or "",
            "statuses": sorted(set(REQUEST_STATUSES) | set(CONTACT_STATUSES)),
        },
        headers=NO_STORE,
    )


async def _detail(
    request: Request,
    session: AsyncSession,
    settings: Settings,
    auth: Auth,
    kind: Kind,
    item_id: int,
    canned: int | None,
) -> Response:
    item = await _load(session, kind, item_id)
    body = ""
    if canned is not None:
        saved = await session.get(CannedReply, canned)
        body = saved.body if saved is not None else ""
    return await _page(request, session, settings, auth, kind, item, body=body)


@router.get("/quotes/{item_id}", response_class=HTMLResponse)
async def quote_detail(
    item_id: int,
    request: Request,
    canned: int | None = Query(default=None, ge=1),
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _detail(request, session, settings, auth, QUOTE, item_id, canned)


@router.get("/contacts/{item_id}", response_class=HTMLResponse)
async def contact_detail(
    item_id: int,
    request: Request,
    canned: int | None = Query(default=None, ge=1),
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _detail(request, session, settings, auth, CONTACT, item_id, canned)


# Status and private notes -------------------------------------------------


async def _update(
    request: Request,
    session: AsyncSession,
    settings: Settings,
    auth: Auth,
    kind: Kind,
    item_id: int,
) -> Response:
    admin_session, user = auth
    await check_csrf(request, admin_session)
    form = await request.form()
    new_status = str(form.get("status") or "")
    if new_status not in kind.statuses:
        raise HTTPException(status_code=422, detail="Unknown status")
    item = await _load(session, kind, item_id, lock=True)
    if not hmac.compare_digest(str(form.get("version") or ""), record_version(item)):
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "This request changed after you opened it. Reload it and make your change again."
            ),
        )
    item.status = new_status
    item.admin_notes = str(form.get("admin_notes") or "")[:10000]
    if isinstance(item, QuoteRequest):
        try:
            reason, note = read_lost(form)
        except ValueError as exc:
            await session.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from None
        # A request that is open again is no longer lost.
        lost = new_status == "closed"
        item.lost_reason, item.lost_note = (reason, note) if lost else ("", "")
    await audit(
        session,
        request,
        settings,
        f"{kind.name}_updated",
        user.id,
        f"{kind.name}:{item_id}:{new_status}",
    )
    await session.commit()
    return RedirectResponse(kind.path(item_id), status_code=303)


@router.post("/quotes/{item_id}")
async def quote_update(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _update(request, session, settings, auth, QUOTE, item_id)


@router.post("/contacts/{item_id}")
async def contact_update(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _update(request, session, settings, auth, CONTACT, item_id)


# The conversation ---------------------------------------------------------


async def _add_message(
    request: Request,
    session: AsyncSession,
    settings: Settings,
    auth: Auth,
    kind: Kind,
    item_id: int,
    author_type: str,
) -> Response:
    """Email a reply (author "admin"), or add the person's emailed answer
    (author "sender")."""
    await check_csrf(request, auth[0])
    form = await request.form()
    body = str(form.get("body") or "").strip()
    item = await _load(session, kind, item_id, lock=True)
    replies = await _replies(session, kind, item_id, locking=True)
    current = thread_version(item, replies[-1].id if replies else None)
    draft = {"body" if author_type == "admin" else "answer": body[:MAX_REPLY]}

    async def refuse(problem: str, status_code: int = 422) -> Response:
        return await _page(
            request,
            session,
            settings,
            auth,
            kind,
            item,
            problem=problem,
            status_code=status_code,
            locking=True,
            **draft,
        )

    if not hmac.compare_digest(str(form.get("thread_version") or ""), current):
        return await refuse(CHANGED, 409)
    if item.ticket_id is not None:
        return await refuse("This is a ticket now. Continue the conversation there.", 409)
    if not body:
        return await refuse("Write something first.")
    if author_type == "admin" and not item.email:
        return await refuse("Add their email address first.")
    if len(body) > MAX_REPLY:
        return await refuse(f"That is too long. Keep it under {MAX_REPLY:,} characters.")
    email = None
    if author_type == "admin":
        email = await email_inquiry_reply(session, settings, item, body)
        if email is None:
            return await refuse("Email is off, so this reply cannot be sent.")
        await session.flush()
        if item.status == "new" or kind is CONTACT:
            item.status = kind.answered
    else:
        # Back among what waits for an admin, as when the mailbox is read.
        item.status = "new"
    session.add(
        InquiryReply(
            **{kind.link: item.id},
            author_type=author_type,
            admin_user_id=auth[1].id,
            body=body,
            email_id=email.id if email is not None else None,
            created_at=utcnow(),
        )
    )
    await audit(
        session,
        request,
        settings,
        f"{kind.name}_reply" if author_type == "admin" else f"{kind.name}_answer_added",
        auth[1].id,
        f"{kind.name}:{item.id}",
    )
    await session.commit()
    return RedirectResponse(f"{kind.path(item_id)}#conversation", status_code=303)


@router.post("/quotes/{item_id}/reply", response_class=HTMLResponse)
async def quote_reply(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _add_message(request, session, settings, auth, QUOTE, item_id, "admin")


@router.post("/contacts/{item_id}/reply", response_class=HTMLResponse)
async def contact_reply(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _add_message(request, session, settings, auth, CONTACT, item_id, "admin")


@router.post("/quotes/{item_id}/answer", response_class=HTMLResponse)
async def quote_answer(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _add_message(request, session, settings, auth, QUOTE, item_id, "sender")


@router.post("/contacts/{item_id}/answer", response_class=HTMLResponse)
async def contact_answer(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _add_message(request, session, settings, auth, CONTACT, item_id, "sender")


# Turning it into a ticket -------------------------------------------------


def unanswered_since(item: Item, replies: list[InquiryReply]) -> datetime | None:
    """When the person started waiting: their first message since support's
    last reply, or the day they wrote if there is none. None if support spoke
    last. An answer with no reply before it means support replied from its own
    mail program (the dashboard counts the same way)."""
    since: datetime | None = item.created_at
    answered = True
    for reply in replies:
        if reply.author_type == "admin":
            since, answered = None, True
        elif answered:
            since, answered = reply.created_at, False
    return since


async def _pick_department(
    session: AsyncSession,
    known: tuple[CustomerUser, Department] | None,
    values: dict[str, str],
    errors: dict[str, str],
) -> Department | None:
    """The department chosen on the form, or None to make a new one. What is
    wrong with the choice is added to errors."""
    if known is not None:
        return known[1]
    if values["department"] == "new":
        if not 2 <= len(values["department_name"]) <= 200:
            errors["department_name"] = "Give the new department a name, 2 to 200 characters"
        return None
    dept = None
    if re.fullmatch(r"[0-9]{1,9}", values["department"]):
        dept = (
            await session.execute(
                select(Department)
                .where(Department.id == int(values["department"]))
                .with_for_update()
            )
        ).scalar_one_or_none()
    if dept is None:
        errors["department"] = "Choose a department"
    return dept


async def _customer(
    request: Request,
    session: AsyncSession,
    settings: Settings,
    auth: Auth,
    item: Item,
    known: tuple[CustomerUser, Department] | None,
    dept: Department | None,
    values: dict[str, str],
) -> tuple[Department, CustomerUser]:
    """Make the person who wrote in a contact of the department, and the
    department itself if none was picked. The caller commits."""
    quote = item if isinstance(item, QuoteRequest) else None
    if dept is None:
        dept = Department(
            name=values["department_name"],
            department_type=(quote.department_type if quote else "") or "other",
            location=quote.location if quote else "",
            hosting=(quote.hosting if quote else "") or "unsure",
        )
        session.add(dept)
        await session.flush()
        await audit(
            session, request, settings, "department_created", auth[1].id, f"department:{dept.id}"
        )
    if known:
        return dept, known[0]
    has_contacts = (
        await session.execute(
            select(func.count())
            .select_from(CustomerUser)
            .where(CustomerUser.department_id == dept.id)
        )
    ).scalar_one()
    contact = CustomerUser(
        department_id=dept.id,
        name=person(item),
        email=item.email.lower(),
        role=quote.contact_role if quote else "",
        phone=quote.phone if quote else "",
        is_primary=has_contacts == 0,
        totp_enabled=False,
        failed_logins=0,
        is_active=True,
    )
    session.add(contact)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="Someone just added a contact with this email. Reload and try again.",
        ) from exc
    await audit(session, request, settings, "contact_added", auth[1].id, f"customer:{contact.id}")
    return dept, contact


async def _convert(
    request: Request,
    session: AsyncSession,
    settings: Settings,
    auth: Auth,
    kind: Kind,
    item_id: int,
) -> Response:
    """Make a ticket from an inquiry, with its department and contact.

    Someone who is already a contact keeps their department. Otherwise the
    admin picks a department or names a new one, and the person becomes a
    contact there without a portal sign-in: replies reach them by email until
    they are invited."""
    await check_csrf(request, auth[0])
    form = await request.form()
    values = {
        k: str(form.get(k) or "").strip()
        for k in ("department", "department_name", "subject", "priority", "category")
    }
    item = await _load(session, kind, item_id, lock=True)
    replies = await _replies(session, kind, item_id, locking=True)
    known = await _known_contact(session, item.email)

    async def refuse(
        problem: str, errors: dict[str, str] | None = None, status_code: int = 422
    ) -> Response:
        return await _page(
            request,
            session,
            settings,
            auth,
            kind,
            item,
            problem=problem,
            ticket_values=values,
            ticket_errors=errors,
            status_code=status_code,
            locking=True,
        )

    if item.ticket_id is not None:
        # Pressed twice, or done in another tab: go to the ticket it became.
        return RedirectResponse(f"/admin/tickets/{item.ticket_id}", status_code=303)
    current = thread_version(item, replies[-1].id if replies else None)
    if not hmac.compare_digest(str(form.get("thread_version") or ""), current):
        return await refuse(CHANGED, status_code=409)
    if str(form.get("known") or "") != (str(known[0].id) if known else ""):
        return await refuse(
            f"{person(item)} was added as a contact, or removed, after you opened this page. "
            "Check the department below, then try again.",
            status_code=409,
        )

    if not item.email:
        return await refuse("Add their email address first. Replies on a ticket go there.")
    errors: dict[str, str] = {}
    if not 2 <= len(values["subject"]) <= 200:
        errors["subject"] = "Use 2 to 200 characters"
    if values["priority"] not in TICKET_PRIORITIES:
        errors["priority"] = "Choose a priority"
    active = {c.key for c in await categories(session) if c.is_active}
    if values["category"] and values["category"] not in active:
        errors["category"] = "Choose a category from the list"
    dept = await _pick_department(session, known, values, errors)
    if errors:
        return await refuse("The ticket was not made yet. Check the marked fields.", errors)

    now = utcnow()
    dept, contact = await _customer(request, session, settings, auth, item, known, dept, values)
    ticket = Ticket(
        department_id=dept.id,
        opened_by=contact.id,
        subject=values["subject"],
        status="waiting_on_us",
        priority=values["priority"],
        category=values["category"],
        assignee_id=auth[1].id,
        waiting_since=unanswered_since(item, replies),
        created_at=now,
        last_activity_at=now,
    )
    mark_waiting(ticket, now)
    session.add(ticket)
    await session.flush()
    session.add(
        TicketMessage(
            ticket_id=ticket.id,
            author_type="customer",
            customer_user_id=contact.id,
            body=opening_message(item),
            created_at=item.created_at,
        )
    )
    for reply in replies:
        # One at a time, so the ids keep the order of the conversation.
        await session.flush()
        from_admin = reply.author_type == "admin"
        session.add(
            TicketMessage(
                ticket_id=ticket.id,
                author_type="admin" if from_admin else "customer",
                admin_user_id=reply.admin_user_id if from_admin else None,
                customer_user_id=None if from_admin else contact.id,
                body=reply.body,
                email_id=reply.email_id,
                created_at=reply.created_at,
            )
        )
    if item.admin_notes.strip():
        session.add(
            TicketNote(
                ticket_id=ticket.id,
                admin_user_id=auth[1].id,
                body=item.admin_notes,
                created_at=now,
            )
        )
    await move_to_department(session, kind.name, item.id, dept.id)
    item.ticket_id = ticket.id
    item.status = "closed"
    await audit(
        session,
        request,
        settings,
        f"{kind.name}_to_ticket",
        auth[1].id,
        f"{kind.name}:{item.id}:ticket:{ticket.id}",
    )
    await session.commit()
    return RedirectResponse(f"/admin/tickets/{ticket.id}", status_code=303)


@router.post("/quotes/{item_id}/ticket", response_class=HTMLResponse)
async def quote_to_ticket(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _convert(request, session, settings, auth, QUOTE, item_id)


@router.post("/contacts/{item_id}/ticket", response_class=HTMLResponse)
async def contact_to_ticket(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    return await _convert(request, session, settings, auth, CONTACT, item_id)


# Quoting ------------------------------------------------------------------


@router.post("/quotes/{item_id}/quotation", response_class=HTMLResponse)
async def start_quotation(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Open a new quote for whoever sent this request, making their department
    and contact first if they have none. Nothing is emailed."""
    await check_csrf(request, auth[0])
    form = await request.form()
    values = {k: str(form.get(k) or "").strip() for k in ("department", "department_name")}
    item = await _load(session, QUOTE, item_id, lock=True)
    known = await _known_contact(session, item.email)
    errors: dict[str, str] = {}
    problem = ""
    if not item.email:
        problem = "Add their email address first. The quote goes to them in the portal."
    dept = await _pick_department(session, known, values, errors)
    if problem or errors:
        return await _page(
            request,
            session,
            settings,
            auth,
            QUOTE,
            item,
            problem=problem or "The quote was not started. Check the marked fields.",
            quote_values=values,
            quote_errors=errors,
            status_code=422,
            locking=True,
        )
    dept, _ = await _customer(request, session, settings, auth, item, known, dept, values)
    await session.commit()
    return RedirectResponse(
        f"/admin/departments/{dept.id}/quotes/new?request={item_id}", status_code=303
    )


# Deleting -----------------------------------------------------------------

# Both lists in full, each PAGE_SIZE (50) long.
MAX_DELETE = 100
KINDS = {kind.name: kind for kind in (QUOTE, CONTACT)}


async def _find(
    session: AsyncSession, wanted: list[tuple[str, int]], *, lock: bool = False
) -> list[dict[str, Any]]:
    """The items that still exist, with a token of what the admin saw: which
    item, its newest message, and its status and notes."""
    rows = []
    # In one fixed order, so two deletes at once cannot lock each other out.
    for name, item_id in sorted(set(wanted))[:MAX_DELETE]:
        kind = KINDS[name]
        try:
            item = await _load(session, kind, item_id, lock=lock)
        except HTTPException:
            continue
        replies = await _replies(session, kind, item_id, locking=lock)
        newest = replies[-1].id if replies else 0
        rows.append(
            {
                "kind": kind,
                "item": item,
                "person": person(item),
                "about": item.department_name if isinstance(item, QuoteRequest) else item.subject,
                "href": kind.path(item_id),
                "replies": len(replies),
                "email_ids": [r.email_id for r in replies if r.email_id is not None],
                "token": f"{name}-{item_id}-{newest}-{record_version(item)}",
            }
        )
    return rows


def _confirm_page(
    request: Request, auth: Auth, rows: list[dict[str, Any]], problem: str = "", status: int = 200
) -> Response:
    loose = [row for row in rows if row["item"].ticket_id is None]
    return render(
        request,
        "admin/delete_inquiries.html",
        {
            "user": auth[1],
            "csrf_token": auth[0].csrf_token,
            "rows": loose,
            "kept": len(rows) - len(loose),
            "problem": problem,
        },
        status_code=status,
        headers=NO_STORE,
    )


@router.get("/inquiries/delete", response_class=HTMLResponse)
async def confirm_delete(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """List what was picked and ask before anything is deleted."""
    wanted = [
        (name, int(value))
        for name in KINDS
        for value in request.query_params.getlist(name)
        if re.fullmatch(r"[0-9]{1,9}", value)
    ]
    return _confirm_page(request, auth, await _find(session, wanted))


@router.post("/inquiries/delete", response_class=HTMLResponse)
async def delete_inquiries(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Delete quote requests and messages for good, with their replies.

    One that became a ticket is refused: the ticket uses it to know that the
    person is answered by email."""
    await check_csrf(request, auth[0])
    form = await request.form()
    tokens = {str(value) for value in form.getlist("item")}
    pattern = r"(quote|contact)-([0-9]{1,9})-[0-9]{1,10}-[0-9a-f]{64}"
    matches = [re.fullmatch(pattern, t) for t in tokens]
    rows = await _find(session, [(m[1], int(m[2])) for m in matches if m], lock=True)
    if any(row["token"] not in tokens or row["item"].ticket_id is not None for row in rows):
        return _confirm_page(
            request,
            auth,
            rows,
            "Something here got a new message, new notes or status, or became a ticket after you "
            "opened this page. Nothing was deleted. Open it to check, then try again.",
            409,
        )
    await forget_new_request_alerts(session, [(row["kind"].name, row["item"].id) for row in rows])
    for row in rows:
        kind, item = row["kind"], row["item"]
        if row["email_ids"]:
            # The sent copies quote the person's message. One still waiting to
            # go out is left for the worker, which removes it afterwards.
            await session.execute(
                delete(EmailOutbox).where(
                    EmailOutbox.id.in_(row["email_ids"]),
                    or_(EmailOutbox.sent_at.is_not(None), EmailOutbox.gave_up_at.is_not(None)),
                )
            )
        # The database deletes its replies with it.
        await session.execute(delete(kind.model).where(kind.model.id == item.id))
        await audit(
            session,
            request,
            settings,
            f"{kind.name}_deleted",
            auth[1].id,
            f"{kind.name}:{item.id}",
        )
    await session.commit()
    return RedirectResponse("/admin/inquiries", status_code=303)
