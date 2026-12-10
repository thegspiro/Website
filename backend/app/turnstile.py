from __future__ import annotations

import httpx
from loguru import logger

from app.config import Settings

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


async def verify_turnstile(
    settings: Settings,
    token: str | None,
    remote_ip: str,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Check a Turnstile token with Cloudflare.

    With no secret configured the check is skipped (development, or before
    the Turnstile widget is set up); the honeypot and rate limit still apply.
    A network failure counts as a failed check so a bot cannot get through by
    racing an outage.
    """
    if not settings.turnstile_secret_key:
        return True
    if not token or len(token) > 2048:
        return False
    data = {"secret": settings.turnstile_secret_key, "response": token}
    if remote_ip:
        data["remoteip"] = remote_ip
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=10)
    try:
        response = await http.post(VERIFY_URL, data=data)
        response.raise_for_status()
        return bool(response.json().get("success"))
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Turnstile verification failed: {}", type(exc).__name__)
        return False
    finally:
        if owns_client:
            await http.aclose()
