from __future__ import annotations

import httpx

from app.config import get_settings
from app.turnstile import verify_turnstile


def _client(handler) -> httpx.AsyncClient:  # noqa: ANN001
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_skipped_without_secret() -> None:
    settings = get_settings().model_copy(update={"turnstile_secret_key": ""})
    assert await verify_turnstile(settings, None, "")


async def test_success_and_failure() -> None:
    settings = get_settings().model_copy(update={"turnstile_secret_key": "secret"})
    seen = {}

    def ok(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"success": True})

    async with _client(ok) as client:
        assert await verify_turnstile(settings, "tok", "203.0.113.9", client)
    assert "remoteip=203.0.113.9" in seen["body"]

    async with _client(lambda r: httpx.Response(200, json={"success": False})) as client:
        assert not await verify_turnstile(settings, "tok", "", client)


async def test_missing_token_and_outage_fail_closed() -> None:
    settings = get_settings().model_copy(update={"turnstile_secret_key": "secret"})
    assert not await verify_turnstile(settings, None, "")

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    async with _client(boom) as client:
        assert not await verify_turnstile(settings, "tok", "", client)
