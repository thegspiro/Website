"""Serves the built customer portal (a React single-page app) at /portal."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from app.assets import STATIC_URL
from app.config import Settings, get_settings
from app.web import render

router = APIRouter()

# Vite puts content-hashed bundles under assets/, so they never change.
IMMUTABLE = "public, max-age=31536000, immutable"


def _portal_file(root: Path, sub_path: str) -> Path | None:
    """A file inside the build, or None. Never follows a path out of it."""
    if not sub_path or "\0" in sub_path:
        return None
    try:
        base = root.resolve(strict=True)
        candidate = (base / sub_path).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not candidate.is_relative_to(base) or not candidate.is_file():
        return None
    return candidate


def _app_shell(request: Request, root: Path) -> Response:
    index = root / "index.html"
    if not index.is_file():
        return render(
            request,
            "error.html",
            {"status": 503, "message": "The customer portal is not available right now."},
            status_code=503,
        )
    # The build names the site's stylesheet, font and icon by fixed addresses.
    html = index.read_text("utf-8").replace('="/static/', f'="{STATIC_URL}/')
    return HTMLResponse(
        html,
        headers={"Cache-Control": "no-cache", "X-Robots-Tag": "noindex, nofollow"},
    )


@router.get("/portal", include_in_schema=False)
async def portal_root() -> Response:
    return RedirectResponse("/portal/", status_code=301)


@router.get("/portal/{sub_path:path}", include_in_schema=False)
async def portal(
    sub_path: str, request: Request, settings: Settings = Depends(get_settings)
) -> Response:
    root = Path(settings.portal_dir)
    found = _portal_file(root, sub_path)
    if found is not None:
        cache = IMMUTABLE if sub_path.startswith("assets/") else "no-cache"
        return FileResponse(found, headers={"Cache-Control": cache})
    if sub_path.startswith("assets/"):
        return Response(status_code=404)
    # Any other address is a page of the app; the app's router shows it.
    return _app_shell(request, root)
