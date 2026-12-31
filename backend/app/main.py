from __future__ import annotations

import re
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from loguru import logger
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.admin_auth import NotSignedIn
from app.assets import STATIC_DIR, VersionedStaticFiles
from app.attachments import MAX_FILE_BYTES, MAX_FILES_PER_MESSAGE, UploadLimit
from app.config import get_settings
from app.db import dispose_engine, get_sessionmaker
from app.help_site import current_release, resolve_file
from app.ratelimit import close_redis, get_redis
from app.routes import (
    admin,
    admin_customers,
    admin_follow_ups,
    admin_history,
    admin_inquiries,
    admin_legal,
    admin_passkeys,
    admin_prices,
    admin_quotes,
    admin_sales,
    admin_support,
    attachments,
    help,
    portal_api,
    portal_app,
    portal_export,
    portal_passkeys,
    portal_quotes,
    public,
)
from app.web import render

# Request bodies are capped as they arrive. The upload routes allow their
# files; every other request with a body (forms, the portal's JSON) gets 1 MB,
# far above any real form, so nobody can fill memory or the disk with one.
PORTAL_UPLOAD = re.compile(r"^/api/portal/tickets/\d+/messages/\d+/attachments$")
ADMIN_REPLY = re.compile(r"^/admin/tickets/\d+$")
FORM_OVERHEAD = 256 * 1024
REQUEST_LIMIT = 1024 * 1024
NO_BODY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def is_upload_path(path: str) -> bool:
    return bool(PORTAL_UPLOAD.match(path) or ADMIN_REPLY.match(path))


def upload_limit(method: str, path: str) -> int | None:
    if method in NO_BODY_METHODS:
        return None
    if method == "POST" and PORTAL_UPLOAD.match(path):
        return MAX_FILE_BYTES + FORM_OVERHEAD
    if method == "POST" and ADMIN_REPLY.match(path):
        return MAX_FILES_PER_MESSAGE * MAX_FILE_BYTES + FORM_OVERHEAD
    return REQUEST_LIMIT


# Turnstile's widget is the only third-party script, and only the two form
# pages load it. The home page frames the overview video from YouTube's
# no-cookie address, the same one /help allows.
SITE_CSP = (
    "default-src 'self'; "
    "script-src 'self' https://challenges.cloudflare.com; "
    "frame-src https://challenges.cloudflare.com https://www.youtube-nocookie.com; "
    "img-src 'self' data: https:; "
    "style-src 'self'; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)


# In the order they are tried.
ROUTERS = (
    public.router,
    help.router,
    admin.router,
    admin_inquiries.router,
    admin_customers.router,
    admin_support.router,
    admin_quotes.router,
    admin_prices.router,
    admin_sales.router,
    admin_follow_ups.router,
    admin_history.router,
    admin_legal.router,
    admin_passkeys.router,
    portal_api.router,
    portal_quotes.router,
    portal_export.router,
    portal_passkeys.router,
    attachments.portal_router,
    attachments.download_router,
    portal_app.router,
)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()  # fail fast on missing or malformed configuration
    try:
        # Uploads are parsed into temporary files here when TMPDIR points at
        # it (see docker-compose.yml), so large files don't fill a small /tmp.
        Path(settings.attachments_dir, ".incoming").mkdir(parents=True, exist_ok=True)
        tempfile.tempdir = None  # look at TMPDIR again now that it exists
    except OSError as exc:
        logger.error("attachments folder {} is not writable: {}", settings.attachments_dir, exc)
    yield
    await dispose_engine()
    await close_redis()


def _answer_head() -> None:
    """Let uptime monitors and link checkers ask for a page with HEAD.

    FastAPI answers a GET route's HEAD with 405, unlike Starlette. The
    server leaves out the body. The portal's JSON API stays GET only."""
    for router in ROUTERS:
        for route in router.routes:
            if isinstance(route, APIRoute) and not route.path.startswith("/api/"):
                if "GET" in route.methods:
                    route.methods.add("HEAD")


def _is_page(path: str) -> bool:
    """Is this the address of something one of this app's routers serves?"""
    return any(
        isinstance(route, APIRoute) and "GET" in route.methods and route.path_regex.match(path)
        for router in ROUTERS
        for route in router.routes
    )


def create_app() -> FastAPI:
    settings = get_settings()
    docs = settings.environment == "development"
    app = FastAPI(
        title="The Logbook website",
        lifespan=lifespan,
        # Off so a trailing-slash address gets a permanent, relative redirect
        # from old_address_redirect below instead of a 307 to an absolute URL.
        redirect_slashes=False,
        docs_url="/api/docs" if docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs else None,
    )

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", SITE_CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response

    app.add_middleware(UploadLimit, limit_for=upload_limit, is_upload=is_upload_path)

    app.mount("/static", VersionedStaticFiles(directory=str(STATIC_DIR)), name="static")
    _answer_head()
    for router in ROUTERS:
        app.include_router(router)

    @app.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
    async def healthz() -> PlainTextResponse:
        return PlainTextResponse("ok")

    @app.api_route("/readyz", methods=["GET", "HEAD"], include_in_schema=False)
    async def readyz() -> PlainTextResponse:
        try:
            async with get_sessionmaker()() as session:
                await session.execute(text("SELECT 1"))
            await get_redis().ping()
        except Exception as exc:  # noqa: BLE001 - any failure means not ready
            logger.warning("readiness check failed: {}", type(exc).__name__)
            return PlainTextResponse("not ready", status_code=503)
        return PlainTextResponse("ok")

    @app.exception_handler(NotSignedIn)
    async def not_signed_in(request: Request, _: NotSignedIn) -> Response:
        # Come back to the page asked for (such as a ticket linked from an
        # email) once signed in; admin.safe_next decides what is allowed.
        next_path = admin.safe_next(request.url.path) if request.method == "GET" else ""
        if next_path:
            return RedirectResponse(
                f"/admin/login?{urlencode({'next': next_path})}", status_code=303
            )
        return RedirectResponse("/admin/login", status_code=303)

    def is_api(request: Request) -> bool:
        return request.url.path.startswith("/api/")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> Response:
        if not is_api(request):
            # A mistyped address such as /admin/tickets/abc is a missing page.
            if any(err.get("loc", ("",))[0] == "path" for err in exc.errors()):
                return await http_error(request, StarletteHTTPException(status_code=404))
            message = "Something in this address or form is not valid."
            return await http_error(request, StarletteHTTPException(422, message))
        # Field names and messages only: the default handler echoes the
        # submitted values back, which would include passwords.
        problems = [
            {"field": ".".join(str(p) for p in err.get("loc", ())[1:]), "message": err.get("msg")}
            for err in exc.errors()
        ]
        return JSONResponse({"detail": "Check the highlighted fields", "problems": problems}, 422)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
        if is_api(request):
            detail = exc.detail if isinstance(exc.detail, str) else "Request failed"
            return JSONResponse(
                {"detail": detail}, exc.status_code, headers=getattr(exc, "headers", None)
            )
        if exc.status_code == 404 and request.method in ("GET", "HEAD"):
            redirect = old_address_redirect(request.url.path)
            if redirect:
                return RedirectResponse(redirect, status_code=301)
        if exc.status_code == 404:
            return render(request, "404.html", status_code=404)
        message = exc.detail if isinstance(exc.detail, str) else "Something went wrong"
        return render(
            request,
            "error.html",
            {"status": exc.status_code, "message": message},
            status_code=exc.status_code,
        )

    @app.exception_handler(Exception)
    async def server_error(request: Request, exc: Exception) -> Response:
        logger.exception("unhandled error on {}", request.url.path)
        if is_api(request):
            return JSONResponse({"detail": "Something went wrong on our side."}, 500)
        return render(
            request,
            "error.html",
            {"status": 500, "message": "Something went wrong on our side."},
            status_code=500,
        )

    def old_address_redirect(path: str) -> str | None:
        """Keep links to the old docs site at the domain root working.

        thelogbook.us used to serve the docs at its root. A path that is not a
        page of this site but is a page of the /help build is sent there with
        a permanent redirect. A trailing-slash form of one of this site's own
        pages (the old /faq/) goes to that page.
        """
        if len(path) > 1 and path.endswith("/") and _is_page(path.rstrip("/")):
            return path.rstrip("/")
        if path.startswith(("/help", "/admin", "/static", "/portal", "/api")):
            return None
        release = current_release(settings)
        if release is None:
            return None
        found, needs_slash = resolve_file(release, path)
        if found is not None:
            return f"/help{path}"
        if needs_slash:
            return f"/help{path}/"
        return None

    return app


app = create_app()
