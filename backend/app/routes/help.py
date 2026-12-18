from __future__ import annotations

import mimetypes

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from app.config import Settings, get_settings
from app.help_site import cache_control_for, current_release, resolve_file
from app.help_theme import HIDDEN_PAGES
from app.web import render

router = APIRouter()

# MkDocs writes a few types mimetypes may not know on a slim image.
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("font/woff2", ".woff2")


def _help_headers(csp: str, cache: str) -> dict[str, str]:
    return {
        "Content-Security-Policy": csp,
        "Cache-Control": cache,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
    }


@router.get("/help", include_in_schema=False)
async def help_root() -> Response:
    return RedirectResponse("/help/", status_code=301)


@router.api_route("/help/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
async def help_page(
    path: str, request: Request, settings: Settings = Depends(get_settings)
) -> Response:
    # Pages the website has its own copy of: their tabs are hidden in /help,
    # and links to them (from guides, search and old bookmarks) go to the
    # website's page.
    hidden = HIDDEN_PAGES.get(path.removesuffix("index.html").strip("/"))
    if hidden is not None:
        return RedirectResponse(hidden, status_code=301)
    release = current_release(settings)
    if release is None:
        return render(
            request,
            "help_unavailable.html",
            status_code=503,
            headers={"Retry-After": "300", "Cache-Control": "no-store"},
        )
    found, needs_slash = resolve_file(release, path)
    if needs_slash:
        return RedirectResponse(f"/help/{path}/", status_code=301)
    if found is None:
        not_found = release.site / "404.html"
        if not_found.is_file():
            return FileResponse(
                not_found,
                status_code=404,
                media_type="text/html",
                headers=_help_headers(release.csp, "no-cache"),
            )
        return Response("Not found", status_code=404, media_type="text/plain")
    rel = found.relative_to(release.site.resolve()).as_posix()
    media_type = mimetypes.guess_type(found.name)[0] or "application/octet-stream"
    return FileResponse(
        found, media_type=media_type, headers=_help_headers(release.csp, cache_control_for(rel))
    )
