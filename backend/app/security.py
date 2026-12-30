"""Password hashing, tokens, CSRF and at-rest encryption helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import Request

from app.config import Settings

_hasher = PasswordHasher()

# A real hash of a random password, verified against when the email is
# unknown so a missing account takes as long to reject as a wrong password.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(32))

MIN_PASSWORD_LENGTH = 12
FORM_TOKEN_MAX_AGE_SECONDS = 2 * 60 * 60


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and bool(password_hash)
    except (VerificationError, InvalidHashError):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def client_ip(request: Request, settings: Settings) -> str:
    if settings.trust_cloudflare_headers:
        forwarded = request.headers.get("cf-connecting-ip", "").strip()
        if forwarded:
            return forwarded[:64]
    return request.client.host if request.client else ""


def ip_hash(ip: str, settings: Settings) -> str:
    if not ip:
        return ""
    return hmac.new(settings.secret_key_bytes, ip.encode("utf-8"), hashlib.sha256).hexdigest()


def same_text(supplied: str, expected: str) -> bool:
    """Compare a submitted token or page version without leaking timing.

    hmac.compare_digest refuses strings with characters outside ASCII, which
    would turn a mangled value into a server error instead of a refusal."""
    return hmac.compare_digest(
        supplied.encode("utf-8", "surrogatepass"), expected.encode("utf-8", "surrogatepass")
    )


def make_form_token(settings: Settings, now: float | None = None) -> str:
    """A signed, timestamped token for the public forms.

    It is set in a cookie and repeated in a hidden field; a cross-site form
    post cannot read the cookie to copy it. The signature stops a token from
    being made up, and the timestamp stops one from being reused forever.
    """
    issued = int(now if now is not None else time.time())
    nonce = secrets.token_urlsafe(16)
    payload = f"{issued}.{nonce}"
    sig = hmac.new(settings.secret_key_bytes, payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def check_form_token(
    settings: Settings, cookie_value: str | None, form_value: str | None, now: float | None = None
) -> bool:
    if not cookie_value or not form_value:
        return False
    if not same_text(cookie_value, form_value):
        return False
    parts = form_value.split(".")
    if len(parts) != 3:
        return False
    issued_str, nonce, sig = parts
    expected = hmac.new(
        settings.secret_key_bytes, f"{issued_str}.{nonce}".encode(), hashlib.sha256
    ).hexdigest()
    if not same_text(sig, expected):
        return False
    try:
        issued = int(issued_str)
    except ValueError:
        return False
    current = now if now is not None else time.time()
    return 0 <= current - issued <= FORM_TOKEN_MAX_AGE_SECONDS


def encrypt_secret(settings: Settings, plaintext: str) -> str:
    nonce = os.urandom(12)
    ciphertext = AESGCM(settings.encryption_key_bytes).encrypt(
        nonce, plaintext.encode("utf-8"), b"totp"
    )
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def decrypt_secret(settings: Settings, token: str) -> str:
    raw = base64.b64decode(token)
    return (
        AESGCM(settings.encryption_key_bytes).decrypt(raw[:12], raw[12:], b"totp").decode("utf-8")
    )
