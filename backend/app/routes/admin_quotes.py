"""Admin pages for priced quotes: write a draft, send it, withdraw or copy it.

Quote *requests* (the public form) live at /admin/quotes/{id}; the quotes
written for departments live at /admin/quotations/{id}.
"""

from __future__ import annotations

import re
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import audit, check_csrf, require_admin, utcnow
from app.admin_nav import admin_nav
from app.config import Settings, get_settings
from app.db import get_session
from app.follow_ups import panel
from app.mail import contact_for_department
from app.models import CustomerUser, Department, PriceItem, Quote, QuoteItem, QuoteRequest
from app.quotes import (
    BILLING_LABELS,
    ITEM_KIND_LABELS,
    ITEM_ROWS,
    LOST_REASON_LABELS,
    QUOTE_STATUS_LABELS,
    ItemInput,
    dollars,
    hours_minutes,
    is_expired,
    money,
    notify_quote_sent,
    parse_items,
    price_list,
    price_text,
    quote_items,
    read_lost,
    recurring_text,
    replace_items,
    row_is_empty,
)
from app.routes.admin_customers import NO_STORE, Auth, _base_context, _form_dict, _get_department
from app.routes.admin_inquiries import SERVICE_LABELS
from app.security import same_text
from app.support import form_version
from app.web import render

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])

MAX_NOTE = 5000


def quote_version(quote: Quote, items: list[QuoteItem]) -> str:
    return form_version(
        quote.status,
        quote.title,
        quote.valid_until,
        quote.note,
        *(f"{i.kind}|{i.description}|{i.quantity}|{i.unit_cents}|{i.billing}" for i in items),
    )


def lost_version(quote: Quote) -> str:
    return form_version(quote.status, quote.lost_reason, quote.lost_note)


def _item_values(items: list[QuoteItem]) -> dict[str, str]:
    values: dict[str, str] = {}
    for n, item in enumerate(items):
        values[f"item-{n}-kind"] = item.kind
        values[f"item-{n}-billing"] = item.billing
        values[f"item-{n}-description"] = item.description
        values[f"item-{n}-quantity"] = f"{item.quantity.normalize():f}"
        values[f"item-{n}-price"] = dollars(item.unit_cents)
    return values


def _parse_quote(form: dict[str, str]) -> tuple[dict[str, object], list[ItemInput], dict[str, str]]:
    errors: dict[str, str] = {}
    title = " ".join(form.get("title", "").split())
    if not 3 <= len(title) <= 200:
        errors["title"] = "Give the quote a title of 3 to 200 characters"
    valid_text = form.get("valid_until", "").strip()
    valid_until: date | None = None
    if valid_text:
        try:
            valid_until = date.fromisoformat(valid_text)
        except ValueError:
            errors["valid_until"] = "Enter a date as YYYY-MM-DD, or leave it empty"
    note = form.get("note", "").strip()
    if len(note) > MAX_NOTE:
        errors["note"] = f"Keep the note under {MAX_NOTE} characters"
    items, item_errors = parse_items(form)
    errors.update(item_errors)
    return {"title": title, "valid_until": valid_until, "note": note}, items, errors


def _same_as_saved(
    quote: Quote, items: list[QuoteItem], fields: dict[str, object], submitted: list[ItemInput]
) -> bool:
    saved = [(i.kind, i.description, i.quantity, i.unit_cents, i.billing) for i in items]
    sent = [(i.kind, i.description, i.quantity, i.unit_cents, i.billing) for i in submitted]
    return (
        fields == {"title": quote.title, "valid_until": quote.valid_until, "note": quote.note}
        and saved == sent
    )


async def _get_quote(session: AsyncSession, quote_id: int, lock: bool = False) -> Quote:
    query = select(Quote).where(Quote.id == quote_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    quote = (await session.execute(query)).scalar_one_or_none()
    if quote is None:
        raise HTTPException(status_code=404)
    return quote


async def _refuse_if_stale(session: AsyncSession, supplied: str, current: str) -> None:
    if not same_text(supplied, current):
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="This quote changed after you opened it. Reload it and try again.",
        )


async def _quote_page(
    request: Request,
    session: AsyncSession,
    auth: Auth,
    dept: Department,
    quote: Quote | None,
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    problem: str = "",
    status_code: int = 200,
    source: QuoteRequest | None = None,
    added: str = "",
) -> Response:
    if quote is not None and quote.quote_request_id is not None:
        source = await session.get(QuoteRequest, quote.quote_request_id)
    items = await quote_items(session, quote.id) if quote else []
    if values is None:
        values = {}
        if quote is not None:
            values = {
                "title": quote.title,
                "valid_until": quote.valid_until.isoformat() if quote.valid_until else "",
                "note": quote.note,
                **_item_values(items),
            }
    today = utcnow().date()
    return render(
        request,
        "admin/quotation.html",
        {
            **_base_context(auth),
            "dept": dept,
            "quote": quote,
            "items": items,
            "version": quote_version(quote, items) if quote else "",
            "values": values,
            "errors": errors or {},
            "problem": problem,
            "rows": range(ITEM_ROWS),
            "kinds": ITEM_KIND_LABELS,
            "billings": BILLING_LABELS,
            "price_text": price_text,
            "recurring": recurring_text(items),
            "prices": await price_list(session),
            "added": added,
            "status_labels": QUOTE_STATUS_LABELS,
            "money": money,
            "hours_minutes": hours_minutes(items),
            "expired": bool(quote and is_expired(quote, today)),
            "follow_up": (await panel(session, "quotation", quote.id, utcnow()) if quote else None),
            "today": today.isoformat(),
            "lost_reasons": LOST_REASON_LABELS,
            "lost_version": lost_version(quote) if quote else "",
            "source": source,
            "service_labels": SERVICE_LABELS,
            # Without one, sending emails nobody and nobody can accept it.
            "can_open": await contact_for_department(session, dept.id) is not None,
        },
        status_code=status_code,
        headers=NO_STORE,
    )


def _request_id(form: dict[str, str]) -> int | None:
    raw = form.get("request", "")
    return int(raw) if re.fullmatch(r"[0-9]{1,9}", raw) else None


async def _source(
    session: AsyncSession, dept: Department, request_id: int | None
) -> QuoteRequest | None:
    """The request a new quote answers. Its sender must be a contact of the
    department, so a quote never ends up on someone else's request."""
    if request_id is None:
        return None
    source = (
        await session.execute(
            select(QuoteRequest)
            .join(CustomerUser, CustomerUser.email == QuoteRequest.email)
            .where(QuoteRequest.id == request_id, CustomerUser.department_id == dept.id)
        )
    ).scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=404)
    return source


@router.get("/departments/{dept_id}/quotes/new", response_class=HTMLResponse)
async def new_quote(
    dept_id: int,
    request: Request,
    request_id: int | None = Query(default=None, alias="request", ge=1, le=999_999_999),
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    dept = await _get_department(session, dept_id)
    source = await _source(session, dept, request_id)
    return await _quote_page(request, session, auth, dept, None, source=source)


@router.post("/departments/{dept_id}/quotes")
async def create_quote(
    dept_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    dept = await _get_department(session, dept_id)
    form = await _form_dict(request)
    source = await _source(session, dept, _request_id(form))
    fields, items, errors = _parse_quote(form)
    if errors:
        return await _quote_page(
            request,
            session,
            auth,
            dept,
            None,
            values=form,
            errors=errors,
            status_code=422,
            source=source,
        )
    quote = Quote(
        department_id=dept.id,
        quote_request_id=source.id if source else None,
        status="draft",
        created_by=auth[1].id,
        **fields,
    )
    session.add(quote)
    await session.flush()
    session.add_all(replace_items(quote, [], items))
    await audit(session, request, settings, "quote_created", auth[1].id, f"quote:{quote.id}")
    await session.commit()
    return RedirectResponse(f"/admin/quotations/{quote.id}", status_code=303)


async def _add_from_list(
    request: Request,
    session: AsyncSession,
    auth: Auth,
    dept: Department,
    quote: Quote | None,
    form: dict[str, str],
    source: QuoteRequest | None = None,
) -> Response:
    """Show the editor again as it was typed, with an item from the price list
    in the first empty row. Nothing is saved."""
    values, problem, added = dict(form), "", ""
    raw = form.get("price_item", "")
    item = await session.get(PriceItem, int(raw)) if re.fullmatch(r"[0-9]{1,9}", raw) else None
    row = next((n for n in range(ITEM_ROWS) if row_is_empty(form, n)), None)
    if item is None:
        problem = "Choose something from the price list first."
    elif row is None:
        problem = f"A quote holds {ITEM_ROWS} items. Empty a row first."
    else:
        prefix = f"item-{row}-"
        values.update(
            {
                prefix + "description": item.description,
                prefix + "kind": item.kind,
                prefix + "billing": item.billing,
                prefix + "quantity": "1",
                prefix + "price": dollars(item.unit_cents),
            }
        )
        added = item.description
    return await _quote_page(
        request,
        session,
        auth,
        dept,
        quote,
        values=values,
        problem=problem,
        status_code=422 if problem else 200,
        source=source,
        added=added,
    )


@router.post("/departments/{dept_id}/quotes/add-item", response_class=HTMLResponse)
async def add_item_to_new(
    dept_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    await check_csrf(request, auth[0])
    dept = await _get_department(session, dept_id)
    form = await _form_dict(request)
    source = await _source(session, dept, _request_id(form))
    return await _add_from_list(request, session, auth, dept, None, form, source)


@router.post("/quotations/{quote_id}/add-item", response_class=HTMLResponse)
async def add_item_to_draft(
    quote_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    await check_csrf(request, auth[0])
    quote = await _get_quote(session, quote_id)
    form = await _form_dict(request)
    # The page shows the version of the draft as it is now, so a draft someone
    # else saved must be refused here as it would be on saving.
    items = await quote_items(session, quote.id)
    await _refuse_if_stale(session, form.get("version", ""), quote_version(quote, items))
    if quote.status != "draft":
        raise HTTPException(status_code=409, detail="Only a draft can be changed.")
    dept = await _get_department(session, quote.department_id)
    return await _add_from_list(request, session, auth, dept, quote, form)


@router.get("/quotations/{quote_id}", response_class=HTMLResponse)
async def quote_detail(
    quote_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    quote = await _get_quote(session, quote_id)
    dept = await _get_department(session, quote.department_id)
    return await _quote_page(request, session, auth, dept, quote)


@router.post("/quotations/{quote_id}")
async def save_quote(
    quote_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    quote = await _get_quote(session, quote_id, lock=True)
    form = await _form_dict(request)
    existing = await quote_items(session, quote.id, locking=True)
    await _refuse_if_stale(session, form.get("version", ""), quote_version(quote, existing))
    dept = await _get_department(session, quote.department_id)
    if quote.status != "draft":
        await session.rollback()
        raise HTTPException(status_code=409, detail="Only a draft can be changed.")
    fields, items, errors = _parse_quote(form)
    if errors:
        return await _quote_page(
            request, session, auth, dept, quote, values=form, errors=errors, status_code=422
        )
    quote.title = str(fields["title"])
    quote.valid_until = fields["valid_until"]  # type: ignore[assignment]
    quote.note = str(fields["note"])
    await session.execute(delete(QuoteItem).where(QuoteItem.quote_id == quote.id))
    session.add_all(replace_items(quote, existing, items))
    await audit(session, request, settings, "quote_saved", auth[1].id, f"quote:{quote.id}")
    await session.commit()
    return RedirectResponse(f"/admin/quotations/{quote.id}", status_code=303)


@router.post("/quotations/{quote_id}/send")
async def send_quote(
    quote_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    quote = await _get_quote(session, quote_id, lock=True)
    form = await _form_dict(request)
    items = await quote_items(session, quote.id, locking=True)
    await _refuse_if_stale(session, form.get("version", ""), quote_version(quote, items))
    dept = await _get_department(session, quote.department_id)
    if quote.status != "draft":
        await session.rollback()
        raise HTTPException(status_code=409, detail="Only a draft can be sent.")
    # Send is a button in the editor, so the boxes come with it: refuse if
    # they differ from the saved draft rather than send what wasn't seen.
    fields, submitted, errors = _parse_quote(form)
    if errors or not _same_as_saved(quote, items, fields, submitted):
        return await _quote_page(
            request,
            session,
            auth,
            dept,
            quote,
            values=form,
            errors=errors,
            problem="You changed the draft. Save it, check the summary, then send.",
            status_code=409,
        )
    if not items:
        return await _quote_page(
            request, session, auth, dept, quote, problem="Add an item first.", status_code=422
        )
    if is_expired(quote, utcnow().date()):
        return await _quote_page(
            request,
            session,
            auth,
            dept,
            quote,
            problem="Its valid-until date has passed. Change it before sending.",
            status_code=422,
        )
    quote.status = "sent"
    quote.sent_at = utcnow()
    if quote.quote_request_id is not None:
        source = await session.get(QuoteRequest, quote.quote_request_id, with_for_update=True)
        if source is not None and source.status in ("new", "reviewed"):
            source.status = "quoted"
    await notify_quote_sent(session, settings, quote, dept)
    await audit(session, request, settings, "quote_sent", auth[1].id, f"quote:{quote.id}")
    await session.commit()
    return RedirectResponse(f"/admin/quotations/{quote.id}", status_code=303)


def _lost(form: dict[str, str]) -> tuple[str, str]:
    try:
        return read_lost(form)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.post("/quotations/{quote_id}/reason")
async def save_reason(
    quote_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Note why a quote was lost, when the department didn't say."""
    await check_csrf(request, auth[0])
    quote = await _get_quote(session, quote_id, lock=True)
    form = await _form_dict(request)
    await _refuse_if_stale(session, form.get("version", ""), lost_version(quote))
    if quote.status not in ("declined", "withdrawn"):
        await session.rollback()
        raise HTTPException(status_code=409, detail="Only a quote that was not accepted.")
    quote.lost_reason, quote.lost_note = _lost(form)
    await audit(session, request, settings, "quote_reason", auth[1].id, f"quote:{quote.id}")
    await session.commit()
    return RedirectResponse(f"/admin/quotations/{quote.id}", status_code=303)


@router.post("/quotations/{quote_id}/withdraw")
async def withdraw_quote(
    quote_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    quote = await _get_quote(session, quote_id, lock=True)
    form = await _form_dict(request)
    items = await quote_items(session, quote.id, locking=True)
    await _refuse_if_stale(session, form.get("version", ""), quote_version(quote, items))
    if quote.status != "sent":
        await session.rollback()
        raise HTTPException(status_code=409, detail="Only a quote waiting for an answer.")
    quote.lost_reason, quote.lost_note = _lost(form)
    quote.status = "withdrawn"
    await audit(session, request, settings, "quote_withdrawn", auth[1].id, f"quote:{quote.id}")
    await session.commit()
    return RedirectResponse(f"/admin/quotations/{quote.id}", status_code=303)


@router.post("/quotations/{quote_id}/copy")
async def copy_quote(
    quote_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Start a new draft from any quote, to revise one already sent."""
    await check_csrf(request, auth[0])
    original = await _get_quote(session, quote_id)
    items = await quote_items(session, original.id)
    copy = Quote(
        department_id=original.department_id,
        # A copy of an accepted quote is a new sale, such as next year's
        # renewal. Any other copy is another try at the same one.
        quote_request_id=None if original.status == "accepted" else original.quote_request_id,
        status="draft",
        title=original.title,
        note=original.note,
        valid_until=None,
        created_by=auth[1].id,
    )
    session.add(copy)
    await session.flush()
    session.add_all(
        replace_items(
            copy,
            [],
            [ItemInput(i.kind, i.description, i.quantity, i.unit_cents, i.billing) for i in items],
        )
    )
    await audit(
        session, request, settings, "quote_copied", auth[1].id, f"quote:{original.id}:{copy.id}"
    )
    await session.commit()
    return RedirectResponse(f"/admin/quotations/{copy.id}", status_code=303)


@router.post("/quotations/{quote_id}/delete")
async def delete_quote(
    quote_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    quote = await _get_quote(session, quote_id, lock=True)
    form = await _form_dict(request)
    items = await quote_items(session, quote.id, locking=True)
    # Only delete the draft this page showed, not one revised since.
    await _refuse_if_stale(session, form.get("version", ""), quote_version(quote, items))
    if quote.status != "draft":
        await session.rollback()
        raise HTTPException(status_code=409, detail="Only a draft can be deleted.")
    dept_id = quote.department_id
    await session.delete(quote)
    await audit(session, request, settings, "quote_deleted", auth[1].id, f"quote:{quote_id}")
    await session.commit()
    return RedirectResponse(f"/admin/departments/{dept_id}#quotes", status_code=303)
