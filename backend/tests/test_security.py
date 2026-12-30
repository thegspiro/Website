from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pyotp
import pytest

from app.admin_auth import is_locked, register_failure, verify_totp
from app.config import get_settings
from app.models import AdminUser
from app.security import (
    check_form_token,
    decrypt_secret,
    encrypt_secret,
    hash_password,
    ip_hash,
    make_form_token,
    same_text,
    verify_password,
)


def test_password_hash_roundtrip() -> None:
    hashed = hash_password("correct horse battery")
    assert verify_password(hashed, "correct horse battery")
    assert not verify_password(hashed, "wrong horse battery")
    assert not verify_password(None, "anything")
    assert not verify_password("not-a-hash", "anything")


def test_short_passwords_rejected() -> None:
    with pytest.raises(ValueError):
        hash_password("short")


def test_form_token_valid_and_expiring() -> None:
    settings = get_settings()
    token = make_form_token(settings, now=1_000_000)
    assert check_form_token(settings, token, token, now=1_000_010)
    assert not check_form_token(settings, token, token, now=1_000_000 + 3 * 3600)
    assert not check_form_token(settings, token, None)
    assert not check_form_token(settings, token, token + "x")


def test_form_token_cannot_be_forged() -> None:
    settings = get_settings()
    forged = "1000000.nonce.deadbeef"
    assert not check_form_token(settings, forged, forged, now=1_000_010)


def test_ip_hash_is_keyed_and_stable() -> None:
    settings = get_settings()
    assert ip_hash("203.0.113.5", settings) == ip_hash("203.0.113.5", settings)
    assert ip_hash("203.0.113.5", settings) != ip_hash("203.0.113.6", settings)
    assert "203.0.113.5" not in ip_hash("203.0.113.5", settings)
    assert ip_hash("", settings) == ""


def test_secret_encryption_roundtrip() -> None:
    settings = get_settings()
    token = encrypt_secret(settings, "JBSWY3DPEHPK3PXP")
    assert "JBSWY3DP" not in token
    assert decrypt_secret(settings, token) == "JBSWY3DPEHPK3PXP"
    assert encrypt_secret(settings, "same") != encrypt_secret(settings, "same")


def _user(secret: str) -> AdminUser:
    settings = get_settings()
    return AdminUser(
        email="a@example.org",
        password_hash="x",
        totp_secret_enc=encrypt_secret(settings, secret),
        totp_enabled=True,
        totp_last_step=None,
        failed_logins=0,
    )


def test_totp_accepts_current_code_once() -> None:
    settings = get_settings()
    secret = pyotp.random_base32()
    user = _user(secret)
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    code = pyotp.TOTP(secret).at(now)
    assert verify_totp(settings, user, code, now=now)
    # The same code again is a replay.
    assert not verify_totp(settings, user, code, now=now)


def test_totp_rejects_old_and_malformed_codes() -> None:
    settings = get_settings()
    secret = pyotp.random_base32()
    user = _user(secret)
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    old = pyotp.TOTP(secret).at(now - timedelta(minutes=5))
    assert not verify_totp(settings, user, old, now=now)
    assert not verify_totp(settings, user, "abcdef", now=now)
    assert not verify_totp(settings, user, "12345", now=now)


def test_totp_refused_when_not_enrolled() -> None:
    settings = get_settings()
    user = _user(pyotp.random_base32())
    user.totp_enabled = False
    assert not verify_totp(settings, user, "123456")


def test_lockout_after_five_failures() -> None:
    user = _user(pyotp.random_base32())
    for _ in range(4):
        register_failure(user)
    assert not is_locked(user)
    register_failure(user)
    assert is_locked(user)


def test_same_text_refuses_characters_outside_ascii() -> None:
    assert same_text("abc", "abc")
    assert same_text("é", "é")
    for supplied in ("", "abd", "é", "🚒", "\ud800"):
        assert not same_text(supplied, "abc")


def test_a_mangled_form_token_is_refused() -> None:
    settings = get_settings()
    token = make_form_token(settings)
    assert not check_form_token(settings, token, "é")
    assert not check_form_token(settings, "1.é.é", "1.é.é")
