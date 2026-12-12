"""Files attached to ticket messages.

Files live on disk under ATTACHMENTS_DIR (a Docker volume), named by a
random key; the database keeps the name people see, the type we decided
on and a checksum. A file is accepted only if its extension is on the list
below and its first bytes match that type, so a renamed program is refused.
Downloads always come back as attachments with nosniff and a sandboxing
CSP, so nothing uploaded can run in the site's pages.
"""

from __future__ import annotations

import codecs
import hashlib
import os
import re
import secrets
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import Settings
from app.models import TicketAttachment

MAX_FILES_PER_MESSAGE = 5
MAX_FILE_BYTES = 10 * 1024 * 1024
CHUNK = 64 * 1024

# Extension -> (content type served, check on the first bytes).
TEXT = "text"
TYPES: dict[str, tuple[str, str | bytes | tuple[bytes, ...]]] = {
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".gif": ("image/gif", (b"GIF87a", b"GIF89a")),
    ".webp": ("image/webp", b"RIFF"),
    ".pdf": ("application/pdf", b"%PDF-"),
    ".txt": ("text/plain; charset=utf-8", TEXT),
    ".log": ("text/plain; charset=utf-8", TEXT),
    ".csv": ("text/csv; charset=utf-8", TEXT),
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        b"PK\x03\x04",
    ),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        b"PK\x03\x04",
    ),
}
ALLOWED_TEXT = (
    "images (PNG, JPG, GIF, WebP), PDF, text or log files, CSV, Word or Excel (.docx, .xlsx)"
)
KEY_RE = re.compile(r"^[0-9a-f]{32}$")


class AttachmentError(ValueError):
    """Shown to the person uploading: says what to change."""


@dataclass(frozen=True)
class StoredFile:
    key: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str


def clean_filename(name: str) -> str:
    """A safe display name: no folders, no control characters, at most 150
    characters, extension kept."""
    name = unicodedata.normalize("NFC", name.replace("\\", "/").rsplit("/", 1)[-1])
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C").strip(" .")
    stem, ext = os.path.splitext(name)
    stem = stem[: 150 - len(ext)] or "file"
    return stem + ext.lower()


def _matches(kind: str | bytes | tuple[bytes, ...], head: bytes, ext: str) -> bool:
    """Whether a binary file's first bytes fit its type. Text files are
    checked in full while they are read (see store_upload)."""
    if kind == TEXT:
        return True
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    prefixes = kind if isinstance(kind, tuple) else (kind,)
    return any(head.startswith(p) for p in prefixes if isinstance(p, bytes))


def storage_path(settings: Settings, key: str) -> Path:
    if not KEY_RE.match(key):
        raise AttachmentError("Unknown file")
    return Path(settings.attachments_dir) / key[:2] / key


async def store_upload(settings: Settings, upload: UploadFile) -> StoredFile:
    """Check and save one upload. Raises AttachmentError with a message for
    the person, and leaves nothing behind on failure."""
    filename = clean_filename(upload.filename or "")
    ext = os.path.splitext(filename)[1]
    if ext not in TYPES:
        raise AttachmentError(f"{filename}: attach {ALLOWED_TEXT}.")
    content_type, kind = TYPES[ext]
    key = secrets.token_hex(16)
    path = storage_path(settings, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    head = b""
    mismatch = AttachmentError(f"{filename}: the file's contents don't match its type.")
    # Text must be UTF-8 with no NUL bytes from start to end; the decoder
    # copes with a character split between chunks.
    text = codecs.getincrementaldecoder("utf-8")() if kind == TEXT else None
    partial = path.with_suffix(".part")
    try:
        with open(partial, "xb") as out:
            while chunk := await upload.read(CHUNK):
                if not head:
                    head = chunk[:4096]
                    if not _matches(kind, head, ext):
                        raise mismatch
                if text is not None:
                    if b"\x00" in chunk:
                        raise mismatch
                    try:
                        text.decode(chunk)
                    except UnicodeDecodeError:
                        raise mismatch from None
                size += len(chunk)
                if size > MAX_FILE_BYTES:
                    raise AttachmentError(f"{filename}: files can be up to 10 MB.")
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            raise AttachmentError(f"{filename}: the file is empty.")
        if text is not None:
            try:
                text.decode(b"", final=True)
            except UnicodeDecodeError:
                raise mismatch from None
        os.replace(partial, path)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return StoredFile(key, filename, content_type, size, digest.hexdigest())


def remove_stored(settings: Settings, keys: list[str]) -> None:
    for key in keys:
        storage_path(settings, key).unlink(missing_ok=True)


def download_response(
    settings: Settings, key: str, filename: str, content_type: str
) -> FileResponse:
    ascii_name = filename.encode("ascii", "ignore").decode() or "file"
    ascii_name = ascii_name.replace('"', "").replace("\\", "")
    return FileResponse(
        storage_path(settings, key),
        media_type=content_type,
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
            ),
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


async def attachments_by_message(
    session: AsyncSession, ticket_id: int
) -> dict[int, list[TicketAttachment]]:
    rows = (
        await session.execute(
            select(TicketAttachment)
            .where(TicketAttachment.ticket_id == ticket_id)
            .order_by(TicketAttachment.id)
        )
    ).scalars()
    grouped: dict[int, list[TicketAttachment]] = {}
    for row in rows:
        grouped.setdefault(row.message_id, []).append(row)
    return grouped


def size_text(size: int) -> str:
    if size < 1024 * 1024:
        return f"{max(1, round(size / 1024))} KB"
    return f"{size / (1024 * 1024):.1f} MB"


class UploadLimit:
    """Refuse request bodies over a route's limit, counting bytes as they
    arrive, so neither a missing Content-Length nor a false one lets a client
    fill the disk. `limit_for(method, path)` gives the limit in bytes, or
    None for routes this does not apply to. `is_upload(path)` says whether
    the refusal should talk about files; other routes get a plain message."""

    def __init__(
        self,
        app: ASGIApp,
        limit_for: Callable[[str, str], int | None],
        is_upload: Callable[[str], bool] = lambda path: True,
    ) -> None:
        self.app = app
        self.limit_for = limit_for
        self.is_upload = is_upload

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = None
        if scope["type"] == "http":
            limit = self.limit_for(scope["method"], scope["path"])
        if limit is None:
            await self.app(scope, receive, send)
            return
        declared = dict(scope.get("headers") or []).get(b"content-length")
        upload = self.is_upload(str(scope["path"]))
        if declared is not None and declared.isdigit() and int(declared) > limit:
            await _too_large(send, scope, upload)
            return
        received = 0
        exceeded = False
        refused = False

        async def limited() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    exceeded = True
                    raise _TooLarge
            return message

        # With no Content-Length the overflow shows only while the app reads
        # the body, and the app may turn the error into its own answer (a 400
        # from the body parser). Whatever it sends then is replaced by 413.
        async def guarded(message: Message) -> None:
            nonlocal refused
            if not exceeded:
                await send(message)
            elif message["type"] == "http.response.start" and not refused:
                refused = True
                await _too_large(send, scope, upload)

        try:
            await self.app(scope, limited, guarded)
        except Exception:
            if not exceeded:
                raise
            if not refused:
                refused = True
                await _too_large(send, scope, upload)


class _TooLarge(Exception):
    pass


TOO_LARGE_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Files too large</title>
<link rel="stylesheet" href="/static/css/site.css"></head>
<body><main id="main"><div class="wrap"><h1>The files are too large</h1>
<p>Nothing was sent. Attach up to 5 files of 10 MB each.</p>
<p>Use your browser's Back button: your reply is usually still in the box.
Remove the large file and save again.</p></div></main></body></html>
"""


TOO_LARGE_REQUEST_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Too much to send</title>
<link rel="stylesheet" href="/static/css/site.css"></head>
<body><main id="main"><div class="wrap"><h1>That was too much to send</h1>
<p>Nothing was sent. Use your browser's Back button, shorten what you typed,
and send it again.</p></div></main></body></html>
"""


async def _too_large(
    send: Callable[[Message], Awaitable[None]], scope: Scope, upload: bool = True
) -> None:
    api = str(scope.get("path", "")).startswith("/api/")
    if api and upload:
        body = b'{"detail":"The upload is too large. Files can be up to 10 MB."}'
        content_type = b"application/json"
    elif api:
        body = b'{"detail":"The request is too large."}'
        content_type = b"application/json"
    else:
        # Admin and public pages are plain HTML forms, so answer with a page.
        body = (TOO_LARGE_PAGE if upload else TOO_LARGE_REQUEST_PAGE).encode()
        content_type = b"text/html; charset=utf-8"
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", content_type),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
                # Sent before the app's own header middleware, so set here.
                (b"content-security-policy", b"default-src 'none'; style-src 'self'"),
                (b"x-content-type-options", b"nosniff"),
                (b"x-frame-options", b"DENY"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
