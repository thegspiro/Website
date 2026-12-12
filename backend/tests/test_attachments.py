from __future__ import annotations

import asyncio
import io
import os
from datetime import timedelta
from pathlib import Path

import pyotp
import pytest
from fastapi import UploadFile
from sqlalchemy import delete, func, select, update

from app.admin_auth import utcnow
from app.attachments import (
    MAX_FILE_BYTES,
    AttachmentError,
    UploadLimit,
    clean_filename,
    size_text,
    store_upload,
)
from app.config import get_settings
from app.db import get_sessionmaker
from app.models import (
    CustomerSession,
    CustomerUser,
    Department,
    Ticket,
    TicketAttachment,
    TicketMessage,
)
from app.portal_auth import Customer, still_signed_in
from tests.test_admin import _make_admin, _sign_in, _token
from tests.test_portal import PORTAL, _make_department, _signed_in_customer, _write

integration = pytest.mark.integration

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PDF = b"%PDF-1.7\n" + b"x" * 64


def _upload(name: str, data: bytes) -> UploadFile:
    return UploadFile(io.BytesIO(data), filename=name)


def _stored_files() -> list[Path]:
    root = Path(get_settings().attachments_dir)
    return [p for p in root.rglob("*") if p.is_file()]


# Checks that need no database ---------------------------------------------


def test_filenames_are_cleaned() -> None:
    assert clean_filename("../../etc/passwd.TXT") == "passwd.txt"
    assert clean_filename("C:\\Users\\me\\Report.PDF") == "Report.pdf"
    assert clean_filename("bad\x00name\r\n.png") == "badname.png"
    assert clean_filename("...") == "file"
    long = clean_filename("a" * 400 + ".docx")
    assert len(long) == 150 and long.endswith(".docx")


def test_sizes_read_well() -> None:
    assert size_text(10) == "1 KB"
    assert size_text(200 * 1024) == "200 KB"
    assert size_text(3 * 1024 * 1024 + 1) == "3.0 MB"


async def test_good_files_are_stored() -> None:
    settings = get_settings()
    stored = await store_upload(settings, _upload("screen shot.png", PNG))
    assert stored.content_type == "image/png"
    assert stored.size_bytes == len(PNG)
    path = Path(settings.attachments_dir) / stored.key[:2] / stored.key
    assert path.read_bytes() == PNG
    text = await store_upload(settings, _upload("log.txt", "naïve ✓\n".encode()))
    assert text.content_type.startswith("text/plain")
    # A character split across the 64 KB read boundary is still fine.
    split = b"a" * (64 * 1024 - 1) + "✓".encode() * 10
    assert (await store_upload(settings, _upload("long.log", split))).size_bytes == len(split)


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("setup.exe", b"MZ" + b"\x00" * 10, "attach images"),
        ("photo.png", b"MZ" + b"\x00" * 10, "don't match"),
        ("notes.txt", b"abc\x00def", "don't match"),
        ("late.log", b"a" * 70000 + b"\x00", "don't match"),
        ("bad.csv", b"a,b\n" * 20000 + b"\xff\xfe", "don't match"),
        ("cut.txt", b"short \xe2\x9c", "don't match"),
        ("sheet.xlsx", b"%PDF-", "don't match"),
        ("photo.webp", b"RIFF\x00\x00\x00\x00WAVE", "don't match"),
        ("empty.pdf", b"", "empty"),
        ("big.pdf", b"%PDF-" + b"x" * MAX_FILE_BYTES, "10 MB"),
    ],
)
async def test_bad_files_are_refused_and_leave_nothing(
    name: str, data: bytes, message: str
) -> None:
    before = set(_stored_files())
    with pytest.raises(AttachmentError, match=message):
        await store_upload(get_settings(), _upload(name, data))
    assert set(_stored_files()) == before


async def _asgi(app, body_parts: list[bytes], headers: list[tuple[bytes, bytes]]):  # noqa: ANN001
    sent: list[dict] = []
    parts = [
        {"type": "http.request", "body": b, "more_body": i < len(body_parts) - 1}
        for i, b in enumerate(body_parts)
    ]

    async def receive() -> dict:
        return parts.pop(0)

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/up", "headers": headers}
    await app(scope, receive, send)
    return sent


async def test_upload_limit_counts_the_bytes_that_arrive() -> None:
    async def inner(scope, receive, send) -> None:  # noqa: ANN001
        while (await receive()).get("more_body"):
            pass
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    app = UploadLimit(inner, limit_for=lambda method, path: 10 if path == "/up" else None)
    ok = await _asgi(app, [b"12345", b"12345"], [])
    assert ok[0]["status"] == 200
    # No Content-Length, or a false one: refused once the 11th byte arrives.
    sneaky = await _asgi(app, [b"12345", b"123456"], [(b"content-length", b"3")])
    assert sneaky[0]["status"] == 413
    declared = await _asgi(app, [b""], [(b"content-length", b"11")])
    assert declared[0]["status"] == 413
    # Pages get an HTML answer, the API gets JSON.
    assert (b"content-type", b"text/html; charset=utf-8") in declared[0]["headers"]
    assert b"Nothing was sent" in declared[1]["body"]


# Portal ---------------------------------------------------------------------


async def _open_ticket(client, me: dict) -> dict:  # noqa: ANN001
    response = await client.post(
        "/api/portal/tickets",
        json={"subject": "Printer", "body": "It is jammed"},
        headers=_write(me),
    )
    assert response.status_code == 201, response.text
    return response.json()


def _files_url(ticket: dict) -> str:
    return f"/api/portal/tickets/{ticket['id']}/messages/{ticket['message_id']}/attachments"


@integration
async def test_contact_attaches_and_downloads_a_file(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket = await _open_ticket(client, me)
    sent = await client.post(
        _files_url(ticket), files={"file": ("jam.png", PNG, "image/png")}, headers=_write(me)
    )
    assert sent.status_code == 201, sent.text
    assert sent.json()["filename"] == "jam.png"

    detail = (await client.get(f"/api/portal/tickets/{ticket['id']}", headers=PORTAL)).json()
    files = detail["messages"][0]["attachments"]
    assert files == [{"id": sent.json()["id"], "filename": "jam.png", "size": len(PNG)}]

    # A plain link works: no portal header needed for a download.
    got = await client.get(f"/api/portal/attachments/{files[0]['id']}")
    assert got.status_code == 200
    assert got.content == PNG
    assert got.headers["content-type"] == "image/png"
    assert got.headers["content-disposition"].startswith("attachment;")
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert "no-store" in got.headers["cache-control"]


@integration
async def test_upload_needs_the_portal_header_and_csrf(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket = await _open_ticket(client, me)
    file = {"file": ("jam.png", PNG, "image/png")}
    assert (await client.post(_files_url(ticket), files=file)).status_code == 403
    assert (await client.post(_files_url(ticket), files=file, headers=PORTAL)).status_code == 403
    # Other portal calls still accept only JSON.
    form = await client.post(
        f"/api/portal/tickets/{ticket['id']}/messages", files=file, headers=_write(me)
    )
    assert form.status_code == 415


@integration
async def test_only_the_department_can_download(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket = await _open_ticket(client, me)
    sent = await client.post(
        _files_url(ticket), files={"file": ("a.pdf", PDF, "application/pdf")}, headers=_write(me)
    )
    file_id = sent.json()["id"]
    async with get_sessionmaker()() as session:
        other = await _make_department("Elm Creek Rescue")
        await session.execute(
            update(Ticket).where(Ticket.id == ticket["id"]).values(department_id=other)
        )
        await session.commit()
    assert (await client.get(f"/api/portal/attachments/{file_id}")).status_code == 404
    client.cookies.clear()
    assert (await client.get(f"/api/portal/attachments/{file_id}")).status_code == 401


@integration
async def test_files_only_go_on_your_own_recent_message(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket = await _open_ticket(client, me)
    url = _files_url(ticket)

    def file(n: int) -> dict:
        return {"file": (f"f{n}.txt", b"line\n", "text/plain")}

    for n in range(5):
        assert (await client.post(url, files=file(n), headers=_write(me))).status_code == 201
    sixth = await client.post(url, files=file(6), headers=_write(me))
    assert sixth.status_code == 409 and "up to 5" in sixth.json()["detail"]

    bad = await client.post(
        url.replace(str(ticket["message_id"]), str(ticket["message_id"] + 999)),
        files=file(0),
        headers=_write(me),
    )
    assert bad.status_code == 404

    async with get_sessionmaker()() as session:
        await session.execute(
            update(TicketMessage)
            .where(TicketMessage.id == ticket["message_id"])
            .values(created_at=utcnow() - timedelta(hours=1))
        )
        await session.commit()
    late = await client.post(url, files=file(0), headers=_write(me))
    assert late.status_code == 409


@integration
async def test_bad_portal_files_are_refused(client) -> None:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket = await _open_ticket(client, me)
    exe = await client.post(
        _files_url(ticket),
        files={"file": ("tool.exe", b"MZ\x90\x00", "application/octet-stream")},
        headers=_write(me),
    )
    assert exe.status_code == 422 and "attach images" in exe.json()["detail"]
    missing = await client.post(
        _files_url(ticket), files={"other": ("a.txt", b"x")}, headers=_write(me)
    )
    assert missing.status_code == 422
    huge = await client.post(
        _files_url(ticket),
        content=b"x" * (MAX_FILE_BYTES + 512 * 1024),
        headers={**_write(me), "Content-Type": "multipart/form-data; boundary=x"},
    )
    assert huge.status_code == 413
    async with get_sessionmaker()() as session:
        count = (
            await session.execute(select(func.count()).select_from(TicketAttachment))
        ).scalar_one()
    assert count == 0


# Admin ----------------------------------------------------------------------


async def _admin_ticket(client) -> tuple[int, dict]:  # noqa: ANN001
    me, _ = await _signed_in_customer(client)
    ticket = await _open_ticket(client, me)
    secret = pyotp.random_base32()
    await _make_admin(secret)
    await _sign_in(client, secret)
    return ticket["id"], me


async def _reply_form(client, ticket_id: int) -> dict:  # noqa: ANN001
    page = await client.get(f"/admin/tickets/{ticket_id}")
    assert 'enctype="multipart/form-data"' in page.text
    reply = page.text.split(f'action="/admin/tickets/{ticket_id}" enctype', 1)[1]
    return {
        "csrf_token": _token(page.text, "csrf_token"),
        "version": _token(reply, "version"),
        "status": "waiting_on_customer",
    }


@integration
async def test_admin_reply_with_files(client) -> None:  # noqa: ANN001
    ticket_id, me = await _admin_ticket(client)
    data = {**await _reply_form(client, ticket_id), "body": "Here is the guide"}
    sent = await client.post(
        f"/admin/tickets/{ticket_id}",
        data=data,
        files=[
            ("files", ("guide.pdf", PDF, "application/pdf")),
            ("files", ("steps.txt", b"1. Open\n", "text/plain")),
        ],
    )
    assert sent.status_code == 303, sent.text
    page = await client.get(f"/admin/tickets/{ticket_id}")
    assert "guide.pdf" in page.text and "steps.txt" in page.text
    async with get_sessionmaker()() as session:
        rows = (await session.execute(select(TicketAttachment))).scalars().all()
    assert len(rows) == 2
    got = await client.get(f"/admin/attachments/{rows[0].id}")
    assert got.status_code == 200 and got.content == PDF

    # The department sees them on the support reply.
    detail = (await client.get(f"/api/portal/tickets/{ticket_id}", headers=PORTAL)).json()
    assert [f["filename"] for f in detail["messages"][1]["attachments"]] == [
        "guide.pdf",
        "steps.txt",
    ]
    del me


@integration
async def test_admin_files_need_a_reply_and_good_files(client) -> None:  # noqa: ANN001
    ticket_id, _ = await _admin_ticket(client)
    before = set(_stored_files())
    no_text = await client.post(
        f"/admin/tickets/{ticket_id}",
        data=await _reply_form(client, ticket_id),
        files=[("files", ("guide.pdf", PDF, "application/pdf"))],
    )
    assert no_text.status_code == 422
    assert "short note" in no_text.text

    bad = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={**await _reply_form(client, ticket_id), "body": "See attached"},
        files=[
            ("files", ("guide.pdf", PDF, "application/pdf")),
            ("files", ("tool.pdf", b"MZ\x90", "application/pdf")),
        ],
    )
    assert bad.status_code == 422
    assert "Nothing was sent" in bad.text and "See attached" in bad.text
    async with get_sessionmaker()() as session:
        messages = (
            await session.execute(
                select(func.count())
                .select_from(TicketMessage)
                .where(TicketMessage.ticket_id == ticket_id)
            )
        ).scalar_one()
        files = (
            await session.execute(select(func.count()).select_from(TicketAttachment))
        ).scalar_one()
    assert (messages, files) == (1, 0)
    assert set(_stored_files()) == before

    # A refused file keeps the status that was chosen, not just the text.
    resolved = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={**await _reply_form(client, ticket_id), "body": "Done", "status": "resolved"},
        files=[("files", ("tool.pdf", b"MZ\x90", "application/pdf"))],
    )
    assert resolved.status_code == 422
    assert '<option value="resolved" selected>' in resolved.text
    assert '<option value="waiting_on_customer" selected>' not in resolved.text

    # Choosing no file still sends a reply as before.
    plain = await client.post(
        f"/admin/tickets/{ticket_id}",
        data={**await _reply_form(client, ticket_id), "body": "Thanks"},
        files=[("files", ("", b"", "application/octet-stream"))],
    )
    assert plain.status_code == 303


@integration
async def test_upload_is_refused_once_the_contact_is_disabled(client) -> None:  # noqa: ANN001
    me, dept_id = await _signed_in_customer(client)
    ticket = await _open_ticket(client, me)
    async with get_sessionmaker()() as session:
        customer_session, user = (
            await session.execute(
                select(CustomerSession, CustomerUser).join(
                    CustomerUser, CustomerUser.id == CustomerSession.user_id
                )
            )
        ).one()
        department = await session.get(Department, dept_id)
        assert department is not None
        customer = Customer(customer_session, user, department)
        assert await still_signed_in(session, customer)
        await session.commit()
        # Disabled while the file was on its way: the upload is refused.
        await session.execute(
            update(CustomerUser).where(CustomerUser.id == user.id).values(is_active=False)
        )
        await session.commit()
        assert not await still_signed_in(session, customer)
        await session.rollback()
    del ticket


@integration
async def test_upload_recheck_waits_for_a_disable_without_deadlock(
    client,  # noqa: ANN001
) -> None:
    """A disable locks the contact, then deletes their sessions. A recheck
    that starts in between waits for the contact and then sees the result,
    instead of holding the session and deadlocking."""
    me, dept_id = await _signed_in_customer(client)
    async with get_sessionmaker()() as upload, get_sessionmaker()() as admin:
        customer_session, user = (
            await upload.execute(
                select(CustomerSession, CustomerUser).join(
                    CustomerUser, CustomerUser.id == CustomerSession.user_id
                )
            )
        ).one()
        department = await upload.get(Department, dept_id)
        assert department is not None
        customer = Customer(customer_session, user, department)
        await upload.commit()
        # The admin's disable has locked the contact.
        await admin.execute(
            select(CustomerUser).where(CustomerUser.id == user.id).with_for_update()
        )
        recheck = asyncio.create_task(still_signed_in(upload, customer))
        await asyncio.sleep(0.3)
        assert not recheck.done()
        await admin.execute(
            update(CustomerUser).where(CustomerUser.id == user.id).values(is_active=False)
        )
        await admin.execute(delete(CustomerSession).where(CustomerSession.user_id == user.id))
        await admin.commit()
        assert await asyncio.wait_for(recheck, timeout=10) is False
        await upload.rollback()
    del me


@integration
async def test_admin_download_needs_sign_in(client) -> None:  # noqa: ANN001
    response = await client.get("/admin/attachments/1")
    assert response.status_code == 303
    assert os.path.isdir(get_settings().attachments_dir)


def test_every_request_body_has_a_limit() -> None:
    from app.main import REQUEST_LIMIT, upload_limit

    assert upload_limit("GET", "/contact") is None
    assert upload_limit("POST", "/contact") == REQUEST_LIMIT
    assert upload_limit("POST", "/api/portal/login") == REQUEST_LIMIT
    assert upload_limit("PATCH", "/api/portal/anything") == REQUEST_LIMIT
    assert upload_limit("POST", "/admin/tickets/3") > MAX_FILE_BYTES
    assert upload_limit("POST", "/api/portal/tickets/1/messages/2/attachments") > MAX_FILE_BYTES


async def test_oversized_requests_are_refused_without_talking_about_files(
    client,
) -> None:  # noqa: ANN001
    big = "x" * (1024 * 1024 + 1)
    page = await client.post(
        "/contact",
        content=f"name={big}".encode(),
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert page.status_code == 413
    assert "too much to send" in page.text and "files" not in page.text.lower()
    api = await client.post(
        "/api/portal/login",
        content=('{"email":"' + big + '"}').encode(),
        headers={**PORTAL, "content-type": "application/json"},
    )
    assert api.status_code == 413
    assert api.json() == {"detail": "The request is too large."}


async def test_streamed_oversized_requests_get_the_same_refusal(
    client,
) -> None:  # noqa: ANN001
    """With no Content-Length the size shows only while the app reads the
    body; the answer is still 413, not a 400 parsing error."""

    def chunks(prefix: bytes, suffix: bytes):  # noqa: ANN202
        async def gen():  # noqa: ANN202
            yield prefix
            for _ in range(17):
                yield b"x" * 65536
            yield suffix

        return gen()

    api = await client.post(
        "/api/portal/login",
        content=chunks(b'{"email":"', b'"}'),
        headers={**PORTAL, "content-type": "application/json"},
    )
    assert "content-length" not in api.request.headers
    assert api.status_code == 413
    assert api.json() == {"detail": "The request is too large."}
    page = await client.post(
        "/contact",
        content=chunks(b"name=", b""),
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert page.status_code == 413
    assert "too much to send" in page.text and "files" not in page.text.lower()
