"""Admin page for the price list: services and hours to start quotes from."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import audit, check_csrf, require_admin
from app.admin_nav import admin_nav
from app.config import Settings, get_settings
from app.db import get_session
from app.models import PriceItem
from app.quotes import (
    BILLING_LABELS,
    ITEM_KIND_LABELS,
    ItemInput,
    dollars,
    money,
    parse_item,
    price_list,
    price_text,
)
from app.routes.admin_customers import NO_STORE, Auth, _base_context, _form_dict
from app.support import form_version
from app.web import render

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])


def price_version(item: PriceItem) -> str:
    return form_version(item.description, item.kind, item.billing, item.unit_cents)


async def _prices_page(
    request: Request,
    session: AsyncSession,
    auth: Auth,
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    editing: int | None = None,
) -> Response:
    return render(
        request,
        "admin/prices.html",
        {
            **_base_context(auth),
            "items": await price_list(session),
            "price_version": price_version,
            "price_text": price_text,
            "dollars": dollars,
            "money": money,
            "kinds": ITEM_KIND_LABELS,
            "billings": BILLING_LABELS,
            "values": values or {},
            "errors": errors or {},
            "editing": editing,
        },
        status_code=422 if errors else 200,
        headers=NO_STORE,
    )


async def _get_item(session: AsyncSession, item_id: int, version: str) -> PriceItem:
    item = (
        await session.execute(select(PriceItem).where(PriceItem.id == item_id).with_for_update())
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404)
    if version != price_version(item):
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="This price changed after you opened it. Reload the page and try again.",
        )
    return item


def _read(values: dict[str, str]) -> tuple[ItemInput | None, dict[str, str]]:
    # Quantity belongs to a quote, not to the list.
    return parse_item({**values, "quantity": "1"})


def _fields(item: ItemInput) -> dict[str, Any]:
    return {
        "description": item.description,
        "kind": item.kind,
        "billing": item.billing,
        "unit_cents": item.unit_cents,
    }


@router.get("/prices", response_class=HTMLResponse)
async def prices(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    return await _prices_page(request, session, auth)


@router.post("/prices")
async def add_price(
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _form_dict(request)
    parsed, errors = _read(values)
    if parsed is None:
        return await _prices_page(request, session, auth, values=values, errors=errors)
    item = PriceItem(**_fields(parsed))
    session.add(item)
    await session.flush()
    await audit(session, request, settings, "price_added", auth[1].id, f"price:{item.id}")
    await session.commit()
    return RedirectResponse("/admin/prices", status_code=303)


@router.post("/prices/{item_id}")
async def save_price(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _form_dict(request)
    item = await _get_item(session, item_id, values.get("version", ""))
    parsed, errors = _read(values)
    if parsed is None:
        return await _prices_page(
            request, session, auth, values=values, errors=errors, editing=item_id
        )
    for name, value in _fields(parsed).items():
        setattr(item, name, value)
    await audit(session, request, settings, "price_saved", auth[1].id, f"price:{item_id}")
    await session.commit()
    return RedirectResponse("/admin/prices", status_code=303)


@router.post("/prices/{item_id}/delete")
async def delete_price(
    item_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _form_dict(request)
    item = await _get_item(session, item_id, values.get("version", ""))
    await session.delete(item)
    await audit(session, request, settings, "price_deleted", auth[1].id, f"price:{item_id}")
    await session.commit()
    return RedirectResponse("/admin/prices", status_code=303)
