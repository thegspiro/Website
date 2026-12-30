"""Admin pages for sales: the board, the list of every quote, and leads added
by hand after a call or a meeting."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import audit, check_csrf, require_admin, utcnow
from app.admin_nav import admin_nav
from app.config import Settings, get_settings
from app.db import get_session
from app.follow_ups import DEFAULT_DAYS, parse_due
from app.forms import PHONE_RE, Text, _email, errors_by_field
from app.models import QUOTE_STATUSES, SERVICE_CHOICES, Department, FollowUp, Quote, QuoteRequest
from app.quotes import QUOTE_STATUS_LABELS, is_expired, money
from app.routes.admin_customers import NO_STORE, PAGE_SIZE, Auth, _base_context
from app.routes.admin_inquiries import SERVICE_LABELS
from app.sales import SOURCE_LABELS, board
from app.support import form_version
from app.web import render

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])

# "website" is for requests people send themselves.
HAND_SOURCES = {k: v for k, v in SOURCE_LABELS.items() if k != "website"}
LEAD_FIELDS = (
    "department_name",
    "contact_name",
    "contact_role",
    "email",
    "phone",
    "location",
    "source",
    "services",
)

LEAD_EMPTY = {
    "department_name": "Enter the department's name",
    "contact_name": "Enter the name of the person you talked to",
}


@router.get("/sales", response_class=HTMLResponse)
async def sales_board(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    context = {**_base_context(auth), "board": await board(session, utcnow()), "money": money}
    return render(request, "admin/sales.html", context, headers=NO_STORE)


@router.get("/quotations", response_class=HTMLResponse)
async def quote_list(
    request: Request,
    status: str = "",
    page: int = Query(default=1, ge=1, le=100000),
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    if status not in QUOTE_STATUSES:
        status = ""
    query = (
        select(Quote, Department)
        .join(Department, Department.id == Quote.department_id)
        .order_by(Quote.id.desc())
        .offset((page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE + 1)
    )
    if status:
        query = query.where(Quote.status == status)
    rows = (await session.execute(query)).all()
    today = utcnow().date()
    return render(
        request,
        "admin/quotations.html",
        {
            **_base_context(auth),
            "rows": [
                {"q": q, "dept": d, "expired": q.status == "sent" and is_expired(q, today)}
                for q, d in rows[:PAGE_SIZE]
            ],
            "status": status,
            "page": page,
            "has_next": len(rows) > PAGE_SIZE,
            "status_labels": QUOTE_STATUS_LABELS,
            "money": money,
        },
        headers=NO_STORE,
    )


# Leads added by hand ------------------------------------------------------


class LeadForm(BaseModel):
    department_name: Text = Field(min_length=2, max_length=200)
    contact_name: Text = Field(min_length=2, max_length=200)
    contact_role: Text = Field(default="", max_length=200)
    email: Text = ""
    phone: Annotated[Text, Field(max_length=40)] = ""
    location: Text = Field(default="", max_length=200)
    source: Text
    services: list[str] = []

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        return _email(value) if value else ""

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        if not PHONE_RE.match(value):
            raise ValueError("Use digits, spaces and + ( ) - only")
        return value

    @field_validator("source")
    @classmethod
    def _source(cls, value: str) -> str:
        if value not in HAND_SOURCES:
            raise ValueError("Choose where they came from")
        return value

    @field_validator("services")
    @classmethod
    def _services(cls, value: list[str]) -> list[str]:
        if any(v not in SERVICE_CHOICES for v in value):
            raise ValueError("Choose from the list")
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _reachable(self) -> LeadForm:
        if not self.email and not self.phone:
            raise ValueError("Give an email address or a phone number")
        return self


def lead_version(lead: QuoteRequest) -> str:
    return form_version(*(getattr(lead, name) for name in LEAD_FIELDS))


async def _lead_values(request: Request) -> dict[str, Any]:
    form = await request.form()
    values: dict[str, Any] = {k: str(v) for k, v in form.items() if isinstance(v, str)}
    values["services"] = [str(v) for v in form.getlist("services")]
    return values


def _check(values: dict[str, Any]) -> tuple[LeadForm | None, dict[str, str]]:
    try:
        return LeadForm(**{k: values[k] for k in LEAD_FIELDS if k in values}), {}
    except ValidationError as exc:
        errors = errors_by_field(exc, LEAD_EMPTY)
        if "form" in errors:  # neither an email nor a phone number
            errors["email"] = errors.pop("form")
        return None, errors


def _lead_page(
    request: Request,
    auth: Auth,
    lead: QuoteRequest | None,
    values: dict[str, Any],
    errors: dict[str, str] | None = None,
) -> Response:
    return render(
        request,
        "admin/lead.html",
        {
            **_base_context(auth),
            "lead": lead,
            "version": lead_version(lead) if lead else "",
            "values": values,
            "errors": errors or {},
            "sources": HAND_SOURCES,
            "services": SERVICE_LABELS,
        },
        status_code=422 if errors else 200,
        headers=NO_STORE,
    )


async def _get_lead(session: AsyncSession, lead_id: int, *, lock: bool = False) -> QuoteRequest:
    query = select(QuoteRequest).where(QuoteRequest.id == lead_id, QuoteRequest.source != "website")
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    lead = (await session.execute(query)).scalar_one_or_none()
    # What someone sent through the website stays as they wrote it.
    if lead is None:
        raise HTTPException(status_code=404)
    return lead


@router.get("/leads/new", response_class=HTMLResponse)
async def new_lead(request: Request, auth: Auth = Depends(require_admin)) -> Response:
    due = utcnow().date() + timedelta(days=DEFAULT_DAYS)
    return _lead_page(request, auth, None, {"due_on": due.isoformat()})


@router.post("/leads", response_class=HTMLResponse)
async def add_lead(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _lead_values(request)
    form, errors = _check(values)
    notes = values.get("notes", "").strip()
    if len(notes) > 10000:
        errors["notes"] = "Keep the notes under 10,000 characters"
    due_on = None
    if due_text := values.get("due_on", "").strip():
        try:
            due_on = parse_due(due_text, utcnow())
        except ValueError as exc:
            errors["due_on"] = str(exc)
    if errors or form is None:
        return _lead_page(request, auth, None, values, errors)
    lead = QuoteRequest(
        **form.model_dump(),
        department_type="",
        hosting="",
        # Their own words only. What you wrote down goes in the private notes,
        # because the message is quoted in emails and copied to tickets.
        message="",
        admin_notes=notes,
        # You have already talked to them, so it is not waiting for a reply.
        status="reviewed",
    )
    session.add(lead)
    await session.flush()
    if due_on is not None:
        session.add(FollowUp(quote_request_id=lead.id, due_on=due_on, created_by=auth[1].id))
    await audit(session, request, settings, "lead_added", auth[1].id, f"quote:{lead.id}")
    await session.commit()
    return RedirectResponse(f"/admin/quotes/{lead.id}", status_code=303)


@router.get("/leads/{lead_id}", response_class=HTMLResponse)
async def edit_lead(
    lead_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    lead = await _get_lead(session, lead_id)
    return _lead_page(request, auth, lead, {k: getattr(lead, k) for k in LEAD_FIELDS})


@router.post("/leads/{lead_id}", response_class=HTMLResponse)
async def save_lead(
    lead_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _lead_values(request)
    lead = await _get_lead(session, lead_id, lock=True)
    if values.get("version") != lead_version(lead):
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="This lead changed after you opened it. Reload it and try again.",
        )
    form, errors = _check(values)
    if form is None:
        return _lead_page(request, auth, lead, values, errors)
    for name, value in form.model_dump().items():
        setattr(lead, name, value)
    await audit(session, request, settings, "lead_saved", auth[1].id, f"quote:{lead.id}")
    await session.commit()
    return RedirectResponse(f"/admin/quotes/{lead.id}", status_code=303)
