"""Admin pages for a department's history, and the notes kept in it."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_auth import audit, check_csrf, require_admin, utcnow
from app.admin_nav import admin_nav
from app.config import Settings, get_settings
from app.db import get_session
from app.history import NOTE_KIND_LABELS, department_history, parse_note
from app.models import Department, DepartmentNote
from app.routes.admin_customers import (
    NO_STORE,
    TICKET_LABELS,
    Auth,
    _base_context,
    _form_dict,
    _get_department,
)
from app.support import form_version
from app.web import render

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])

PAGE_SIZE = 50


def note_version(note: DepartmentNote) -> str:
    return form_version(note.kind, note.happened_on.isoformat(), note.body)


@router.get("/departments/{dept_id}/history", response_class=HTMLResponse)
async def history(
    dept_id: int,
    request: Request,
    page: int = Query(default=1, ge=1, le=10_000),
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    dept = await _get_department(session, dept_id)
    entries, older = await department_history(
        session, dept.id, TICKET_LABELS, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE
    )
    return render(
        request,
        "admin/history.html",
        {**_base_context(auth), "dept": dept, "entries": entries, "page": page, "older": older},
        headers=NO_STORE,
    )


def _note_page(
    request: Request,
    auth: Auth,
    dept: Department,
    values: dict[str, Any],
    note: DepartmentNote | None = None,
    errors: dict[str, str] | None = None,
) -> Response:
    return render(
        request,
        "admin/note.html",
        {
            **_base_context(auth),
            "dept": dept,
            "note": note,
            "version": note_version(note) if note else "",
            "note_kinds": NOTE_KIND_LABELS,
            "note_values": values,
            "note_errors": errors or {},
        },
        status_code=422 if errors else 200,
        headers=NO_STORE,
    )


@router.post("/departments/{dept_id}/notes")
async def add_note(
    dept_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    dept = await _get_department(session, dept_id)
    values = await _form_dict(request)
    fields, errors = parse_note(values, utcnow().date())
    if errors:
        return _note_page(request, auth, dept, values, errors=errors)
    note = DepartmentNote(department_id=dept.id, created_by=auth[1].id, **fields)
    session.add(note)
    await session.flush()
    await audit(session, request, settings, "note_added", auth[1].id, f"note:{note.id}")
    await session.commit()
    return RedirectResponse(f"/admin/departments/{dept_id}#history", status_code=303)


async def _get_note(session: AsyncSession, note_id: int, version: str | None) -> DepartmentNote:
    """The note; with a version, locked and checked to be the one the form
    showed."""
    query = select(DepartmentNote).where(DepartmentNote.id == note_id)
    if version is not None:
        query = query.with_for_update()
    note = (await session.execute(query)).scalar_one_or_none()
    if note is None:
        raise HTTPException(status_code=404)
    if version is not None and version != note_version(note):
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="This note changed after you opened it. Reload the page and try again.",
        )
    return note


@router.get("/notes/{note_id}", response_class=HTMLResponse)
async def note_detail(
    note_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> Response:
    note = await _get_note(session, note_id, None)
    dept = await _get_department(session, note.department_id)
    values = {"kind": note.kind, "happened_on": note.happened_on.isoformat(), "body": note.body}
    return _note_page(request, auth, dept, values, note)


@router.post("/notes/{note_id}")
async def save_note(
    note_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _form_dict(request)
    note = await _get_note(session, note_id, values.get("version", ""))
    dept = await _get_department(session, note.department_id)
    fields, errors = parse_note(values, utcnow().date())
    if errors:
        return _note_page(request, auth, dept, values, note, errors)
    for name, value in fields.items():
        setattr(note, name, value)
    await audit(session, request, settings, "note_saved", auth[1].id, f"note:{note_id}")
    await session.commit()
    return RedirectResponse(f"/admin/departments/{note.department_id}#history", status_code=303)


@router.post("/notes/{note_id}/delete")
async def delete_note(
    note_id: int,
    request: Request,
    auth: Auth = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await check_csrf(request, auth[0])
    values = await _form_dict(request)
    note = await _get_note(session, note_id, values.get("version", ""))
    dept_id = note.department_id
    await session.delete(note)
    await audit(session, request, settings, "note_deleted", auth[1].id, f"note:{note_id}")
    await session.commit()
    return RedirectResponse(f"/admin/departments/{dept_id}#history", status_code=303)
