"""Admin ticket and customer tools: ticket details, internal notes, time
logging, canned replies, response targets, plans and purchased hours."""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import audit, check_csrf, require_admin, utcnow
from app.admin_nav import admin_nav
from app.config import Settings, get_settings
from app.db import get_session
from app.forms import Text, errors_by_field
from app.models import (
    TICKET_PRIORITIES,
    AdminUser,
    CannedReply,
    HourBlock,
    ResponseTarget,
    Ticket,
    TicketCategory,
    TicketNote,
    TimeEntry,
)
from app.routes.admin_customers import (
    NO_STORE,
    Auth,
    _base_context,
    _department_page,
    _form_dict,
    _get_department,
    _ticket_page,
)
from app.security import same_text
from app.support import (
    canned_version,
    categories,
    details_version,
    form_version,
    plan_version,
    response_targets,
    targets_version,
)
from app.web import render

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])

VERSION_RE = re.compile(r"^[0-9A-Za-z.\-+ ]{0,40}$")
# ASCII digits only: str.isdigit() also accepts characters int() rejects.
WHOLE_RE = re.compile(r"^[0-9]{1,9}$")
CATEGORY_KEY_RE = re.compile(r"^[a-z0-9_]{1,32}$")


def _date(value: str, *, allow_blank: bool = False) -> date | None:
    if not value and allow_blank:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("Enter a date as YYYY-MM-DD") from None


class TicketDetailsForm(BaseModel):
    priority: Text
    category: Text = ""
    assignee: Text = ""

    @field_validator("priority")
    @classmethod
    def _priority(cls, value: str) -> str:
        if value not in TICKET_PRIORITIES:
            raise ValueError("Choose a priority")
        return value

    @field_validator("category")
    @classmethod
    def _category(cls, value: str) -> str:
        # Shape only here; whether it exists is checked against the table.
        if value and not CATEGORY_KEY_RE.match(value):
            raise ValueError("Choose a category")
        return value

    @field_validator("assignee")
    @classmethod
    def _assignee(cls, value: str) -> str:
        if value and not WHOLE_RE.match(value):
            raise ValueError("Choose who handles it")
        return value


class NoteForm(BaseModel):
    body: Text = Field(min_length=1, max_length=10000)


class TimeForm(BaseModel):
    minutes: int = Field(ge=1, le=1440)
    work_date: Text
    billable: bool = False
    note: Text = Field(default="", max_length=255)

    @field_validator("work_date")
    @classmethod
    def _work_date(cls, value: str) -> str:
        day = _date(value)
        # Same calendar as the form's default date (UTC).
        if day is not None and day > utcnow().date():
            raise ValueError("That date is in the future")
        return value


class PlanForm(BaseModel):
    plan_name: Text = Field(default="", max_length=100)
    plan_renews_on: Text = ""
    logbook_version: Text = Field(default="", max_length=40)

    @field_validator("plan_renews_on")
    @classmethod
    def _renews(cls, value: str) -> str:
        _date(value, allow_blank=True)
        return value

    @field_validator("logbook_version")
    @classmethod
    def _version(cls, value: str) -> str:
        if not VERSION_RE.match(value):
            raise ValueError("Use letters, digits, dots and dashes only")
        return value


class HoursForm(BaseModel):
    hours: Text
    purchased_on: Text
    hours_note: Text = Field(default="", max_length=255)

    @field_validator("hours")
    @classmethod
    def _hours(cls, value: str) -> str:
        try:
            amount = Decimal(value)
        except InvalidOperation:
            raise ValueError("Enter a number of hours, such as 10 or 2.5") from None
        if not amount.is_finite() or amount < Decimal("0.25") or amount > 1000:
            raise ValueError("Enter between 0.25 and 1000 hours")
        return value

    @field_validator("purchased_on")
    @classmethod
    def _purchased(cls, value: str) -> str:
        _date(value)
        return value


class CannedForm(BaseModel):
    title: Text = Field(min_length=2, max_length=120)
    body: Text = Field(min_length=1, max_length=5000)


async def _ticket(session: AsyncSession, ticket_id: int, lock: bool = False) -> Ticket:
    query = select(Ticket).where(Ticket.id == ticket_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    ticket = (await session.execute(query)).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404)
    return ticket


async def _refuse_if_stale(session: AsyncSession, supplied: str, current: str, what: str) -> None:
    if not same_text(supplied, current):
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"{what} changed after you opened it. Reload it and make your change again.",
        )


def _problem(errors: dict[str, str]) -> str:
    return " ".join(errors.values())


def _back(ticket_id: int, anchor: str) -> RedirectResponse:
    return RedirectResponse(f"/admin/tickets/{ticket_id}#{anchor}", status_code=303)


# Ticket tools -------------------------------------------------------------


@router.post("/tickets/{ticket_id}/details")
async def ticket_details(
    ticket_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    ticket = await _ticket(session, ticket_id, lock=True)
    values = await _form_dict(request)
    await _refuse_if_stale(
        session, values.pop("version", ""), details_version(ticket), "This ticket's details"
    )
    try:
        form = TicketDetailsForm(**values)
    except ValidationError as exc:
        return await _ticket_page(
            request, session, auth, ticket, _problem(errors_by_field(exc)), status_code=422
        )
    assignee_id = int(form.assignee) if form.assignee else None
    if assignee_id is not None and assignee_id != ticket.assignee_id:
        # A disabled owner can be kept, never newly chosen.
        admin = await session.get(AdminUser, assignee_id)
        if admin is None or not admin.is_active:
            return await _ticket_page(
                request, session, auth, ticket, "Choose who handles it.", status_code=422
            )
    if form.category and form.category != ticket.category:
        category = await session.get(TicketCategory, form.category)
        if category is None or not category.is_active:
            return await _ticket_page(
                request, session, auth, ticket, "Choose a category.", status_code=422
            )
    ticket.priority = form.priority
    ticket.category = form.category
    ticket.assignee_id = assignee_id
    await audit(
        session,
        request,
        settings,
        "ticket_details",
        auth[1].id,
        f"ticket:{ticket.id}:{form.priority}:{form.category}:{assignee_id or ''}",
    )
    await session.commit()
    return _back(ticket.id, "details")


@router.post("/tickets/{ticket_id}/notes")
async def add_note(
    ticket_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    ticket = await _ticket(session, ticket_id)
    values = await _form_dict(request)
    try:
        form = NoteForm(**values)
    except ValidationError as exc:
        return await _ticket_page(
            request,
            session,
            auth,
            ticket,
            _problem(errors_by_field(exc)),
            status_code=422,
            extra={"note_draft": str(values.get("body") or "")},
        )
    session.add(TicketNote(ticket_id=ticket.id, admin_user_id=auth[1].id, body=form.body))
    await audit(session, request, settings, "ticket_note", auth[1].id, f"ticket:{ticket.id}")
    await session.commit()
    return _back(ticket.id, "notes")


@router.post("/tickets/{ticket_id}/time")
async def log_time(
    ticket_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    ticket = await _ticket(session, ticket_id)
    values = await _form_dict(request)
    values["billable"] = "billable" in values
    try:
        form = TimeForm(**values)
    except ValidationError as exc:
        # Redraw the form as sent, including an unticked Billable box.
        return await _ticket_page(
            request,
            session,
            auth,
            ticket,
            _problem(errors_by_field(exc)),
            status_code=422,
            extra={"time_form": values},
        )
    session.add(
        TimeEntry(
            ticket_id=ticket.id,
            admin_user_id=auth[1].id,
            minutes=form.minutes,
            work_date=date.fromisoformat(form.work_date),
            billable=form.billable,
            note=form.note,
        )
    )
    await audit(
        session,
        request,
        settings,
        "time_logged",
        auth[1].id,
        f"ticket:{ticket.id}:{form.minutes}{'' if form.billable else ':unbilled'}",
    )
    await session.commit()
    return _back(ticket.id, "time")


# Departments: plan and purchased hours -------------------------------------


@router.post("/departments/{dept_id}/plan")
async def update_plan(
    dept_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    dept = await _get_department(session, dept_id, lock=True)
    values = await _form_dict(request)
    await _refuse_if_stale(session, values.pop("version", ""), plan_version(dept), "This plan")
    try:
        form = PlanForm(**values)
    except ValidationError as exc:
        return await _department_page(
            request,
            session,
            auth,
            dept,
            plan_values=values,
            plan_errors=errors_by_field(exc),
            status_code=422,
        )
    dept.plan_name = form.plan_name
    dept.plan_renews_on = _date(form.plan_renews_on, allow_blank=True)
    dept.logbook_version = form.logbook_version
    await audit(session, request, settings, "department_plan", auth[1].id, f"department:{dept.id}")
    await session.commit()
    return RedirectResponse(f"/admin/departments/{dept.id}#plan", status_code=303)


@router.post("/departments/{dept_id}/hours")
async def add_hours(
    dept_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    dept = await _get_department(session, dept_id)
    values = await _form_dict(request)
    try:
        form = HoursForm(**values)
    except ValidationError as exc:
        return await _department_page(
            request,
            session,
            auth,
            dept,
            hours_values=values,
            hours_errors=errors_by_field(exc),
            status_code=422,
        )
    # Nearest whole minute, halves up: 1.33 h is 80 minutes, shown as 1.33 h.
    minutes = int((Decimal(form.hours) * 60).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    session.add(
        HourBlock(
            department_id=dept.id,
            minutes=minutes,
            purchased_on=date.fromisoformat(form.purchased_on),
            note=form.hours_note,
            created_by=auth[1].id,
        )
    )
    await audit(
        session, request, settings, "hours_added", auth[1].id, f"department:{dept.id}:{minutes}"
    )
    await session.commit()
    return RedirectResponse(f"/admin/departments/{dept.id}#hours", status_code=303)


# Canned replies -----------------------------------------------------------


async def _canned_page(
    request: Request,
    session: AsyncSession,
    auth: Auth,
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    editing: int | None = None,
    status_code: int = 200,
) -> Response:
    replies = list(
        (await session.execute(select(CannedReply).order_by(CannedReply.title))).scalars()
    )
    return render(
        request,
        "admin/canned.html",
        {
            **_base_context(auth),
            "replies": replies,
            "canned_version": canned_version,
            "values": values or {},
            "errors": errors or {},
            "editing": editing,
        },
        status_code=status_code,
        headers=NO_STORE,
    )


@router.get("/canned", response_class=HTMLResponse)
async def canned(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    return await _canned_page(request, session, auth)


async def _save_canned(
    request: Request,
    session: AsyncSession,
    auth: Auth,
    settings: Settings,
    reply: CannedReply | None,
) -> Response:
    values = await _form_dict(request)
    editing = reply.id if reply else None
    supplied = values.pop("version", "")
    if reply is not None:
        await _refuse_if_stale(session, supplied, canned_version(reply), "This saved reply")
    try:
        form = CannedForm(**values)
    except ValidationError as exc:
        return await _canned_page(
            request,
            session,
            auth,
            values=values,
            errors=errors_by_field(exc),
            editing=editing,
            status_code=422,
        )
    taken = (
        await session.execute(select(CannedReply.id).where(CannedReply.title == form.title))
    ).scalar_one_or_none()
    duplicate = {"title": "Another saved reply already has this title"}
    if taken is not None and taken != editing:
        return await _canned_page(
            request,
            session,
            auth,
            values=values,
            errors=duplicate,
            editing=editing,
            status_code=422,
        )
    if reply is None:
        reply = CannedReply(title=form.title, body=form.body)
        session.add(reply)
    else:
        reply.title = form.title
        reply.body = form.body
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        return await _canned_page(
            request,
            session,
            auth,
            values=values,
            errors=duplicate,
            editing=editing,
            status_code=422,
        )
    await audit(session, request, settings, "canned_saved", auth[1].id, f"canned:{reply.id}")
    await session.commit()
    return RedirectResponse("/admin/canned", status_code=303)


@router.post("/canned")
async def create_canned(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    return await _save_canned(request, session, auth, settings, None)


@router.post("/canned/{reply_id}")
async def update_canned(
    reply_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    reply = await session.get(CannedReply, reply_id, with_for_update=True)
    if reply is None:
        raise HTTPException(status_code=404)
    return await _save_canned(request, session, auth, settings, reply)


@router.post("/canned/{reply_id}/delete")
async def delete_canned(
    reply_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    reply = (
        await session.execute(
            select(CannedReply).where(CannedReply.id == reply_id).with_for_update()
        )
    ).scalar_one_or_none()
    if reply is None:
        return RedirectResponse("/admin/canned", status_code=303)
    values = await _form_dict(request)
    # Only delete the reply this page showed, not one edited since.
    await _refuse_if_stale(
        session, values.get("version", ""), canned_version(reply), "This saved reply"
    )
    await session.delete(reply)
    await audit(session, request, settings, "canned_deleted", auth[1].id, f"canned:{reply_id}")
    await session.commit()
    return RedirectResponse("/admin/canned", status_code=303)


# Response targets ----------------------------------------------------------


async def _targets_page(
    request: Request,
    session: AsyncSession,
    auth: Auth,
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    status_code: int = 200,
) -> Response:
    current = await response_targets(session)
    if values is None:
        values = {p: str(current[p]) if p in current else "" for p in TICKET_PRIORITIES}
    return render(
        request,
        "admin/targets.html",
        {
            **_base_context(auth),
            "priorities": TICKET_PRIORITIES,
            "version": targets_version(current),
            "values": values,
            "errors": errors or {},
        },
        status_code=status_code,
        headers=NO_STORE,
    )


@router.get("/targets", response_class=HTMLResponse)
async def targets(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    return await _targets_page(request, session, auth)


@router.post("/targets")
async def save_targets(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Hours to respond within, per priority. A blank box means no target."""
    await check_csrf(request, auth[0])
    form = await _form_dict(request)
    # Lock the rows (and, when there are none, the empty range) so two saves
    # cannot both pass the check below.
    locked = (await session.execute(select(ResponseTarget).with_for_update())).scalars()
    current = {t.priority: t.hours for t in locked}
    await _refuse_if_stale(
        session, form.get("version", ""), targets_version(current), "Response targets"
    )
    values = {p: form.get(p, "").strip() for p in TICKET_PRIORITIES}
    errors = {
        p: "Enter whole hours from 1 to 720, or leave it blank"
        for p, v in values.items()
        if v and not (WHOLE_RE.match(v) and 1 <= int(v) <= 720)
    }
    if errors:
        return await _targets_page(
            request, session, auth, values=values, errors=errors, status_code=422
        )
    await session.execute(delete(ResponseTarget))
    for priority, hours in values.items():
        if hours:
            session.add(ResponseTarget(priority=priority, hours=int(hours)))
    summary = ",".join(f"{p}={h or '-'}" for p, h in values.items())
    await audit(session, request, settings, "targets_saved", auth[1].id, summary)
    await session.commit()
    return RedirectResponse("/admin/targets", status_code=303)


# Ticket categories ----------------------------------------------------------


class CategoryForm(BaseModel):
    label: Text = Field(min_length=2, max_length=60)


def category_version(category: TicketCategory) -> str:
    return form_version(category.label, category.is_active)


def _new_key(label: str, taken: set[str]) -> str:
    """A stable key from the first label: "Radio programming" -> "radio_programming"."""
    base = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:28] or "category"
    key, n = base, 2
    while key in taken:
        key = f"{base[:28]}_{n}"
        n += 1
    return key


async def _categories_page(
    request: Request,
    session: AsyncSession,
    auth: Auth,
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    editing: str | None = None,
    status_code: int = 200,
) -> Response:
    counts = dict(
        (
            await session.execute(
                select(Ticket.category, func.count())
                .where(Ticket.category != "")
                .group_by(Ticket.category)
            )
        ).all()
    )
    return render(
        request,
        "admin/categories.html",
        {
            **_base_context(auth),
            "categories": await categories(session),
            "counts": counts,
            "category_version": category_version,
            "values": values or {},
            "errors": errors or {},
            "editing": editing,
        },
        status_code=status_code,
        headers=NO_STORE,
    )


async def _category(session: AsyncSession, key: str) -> TicketCategory:
    if not CATEGORY_KEY_RE.match(key):
        raise HTTPException(status_code=404)
    category = await session.get(TicketCategory, key, with_for_update=True)
    if category is None:
        raise HTTPException(status_code=404)
    return category


async def _label_taken(session: AsyncSession, label: str, key: str | None) -> bool:
    # The column's collation ignores case, so "install" matches "Install".
    found = (
        await session.execute(select(TicketCategory.key).where(TicketCategory.label == label))
    ).scalar_one_or_none()
    return found is not None and found != key


DUPLICATE_LABEL = {"label": "Another category already has this name"}


@router.get("/categories", response_class=HTMLResponse)
async def categories_page(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    return await _categories_page(request, session, auth)


@router.post("/categories")
async def add_category(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _form_dict(request)
    try:
        form = CategoryForm(**values)
    except ValidationError as exc:
        return await _categories_page(
            request, session, auth, values=values, errors=errors_by_field(exc), status_code=422
        )
    existing = await categories(session)
    if await _label_taken(session, form.label, None):
        return await _categories_page(
            request, session, auth, values=values, errors=DUPLICATE_LABEL, status_code=422
        )
    category = TicketCategory(
        key=_new_key(form.label, {c.key for c in existing}),
        label=form.label,
        sort_order=max((c.sort_order for c in existing), default=0) + 1,
        is_active=True,
    )
    session.add(category)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        return await _categories_page(
            request, session, auth, values=values, errors=DUPLICATE_LABEL, status_code=422
        )
    await audit(
        session, request, settings, "category_added", auth[1].id, f"category:{category.key}"
    )
    await session.commit()
    return RedirectResponse("/admin/categories", status_code=303)


@router.post("/categories/{key}")
async def rename_category(
    key: str,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    category = await _category(session, key)
    values = await _form_dict(request)
    await _refuse_if_stale(
        session, values.pop("version", ""), category_version(category), "This category"
    )
    try:
        form = CategoryForm(**values)
    except ValidationError as exc:
        return await _categories_page(
            request,
            session,
            auth,
            values=values,
            errors=errors_by_field(exc),
            editing=key,
            status_code=422,
        )
    if await _label_taken(session, form.label, key):
        return await _categories_page(
            request,
            session,
            auth,
            values=values,
            errors=DUPLICATE_LABEL,
            editing=key,
            status_code=422,
        )
    category.label = form.label
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        return await _categories_page(
            request,
            session,
            auth,
            values=values,
            errors=DUPLICATE_LABEL,
            editing=key,
            status_code=422,
        )
    await audit(session, request, settings, "category_renamed", auth[1].id, f"category:{key}")
    await session.commit()
    return RedirectResponse("/admin/categories", status_code=303)


@router.post("/categories/{key}/active")
async def show_or_hide_category(
    key: str,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Hide a category from the picker, or show it again. Nothing is deleted:
    tickets that use a hidden category keep it."""
    await check_csrf(request, auth[0])
    category = await _category(session, key)
    values = await _form_dict(request)
    await _refuse_if_stale(
        session, values.get("version", ""), category_version(category), "This category"
    )
    category.is_active = values.get("active") == "1"
    action = "category_shown" if category.is_active else "category_hidden"
    await audit(session, request, settings, action, auth[1].id, f"category:{key}")
    await session.commit()
    return RedirectResponse("/admin/categories", status_code=303)
