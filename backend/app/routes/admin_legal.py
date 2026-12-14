"""Admin preview of the Terms and Privacy pages and what keeps them hidden."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response

from app.admin_auth import require_admin
from app.admin_nav import admin_nav
from app.config import Settings, get_settings
from app.legal import PAGES, is_live, legal_html, legal_text, placeholders
from app.routes.admin_customers import NO_STORE, Auth, _base_context
from app.web import render

router = APIRouter(prefix="/admin", dependencies=[Depends(admin_nav)])


@router.get("/legal", response_class=HTMLResponse)
async def legal_preview(
    request: Request,
    auth: Auth = Depends(require_admin),
    settings: Settings = Depends(get_settings),
) -> Response:
    pages = [
        {
            "name": name,
            "title": title,
            "live": is_live(settings, name),
            "missing": placeholders(legal_text(name)),
            "body": legal_html(name),
        }
        for name, title in PAGES.items()
    ]
    return render(
        request,
        "admin/legal.html",
        {**_base_context(auth), "pages": pages, "enabled": settings.legal_pages_enabled},
        headers=NO_STORE,
    )
