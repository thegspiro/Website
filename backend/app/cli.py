"""Server-side commands.

    python -m app.cli create-admin EMAIL     create an admin, or reset one's
                                             password and authenticator and
                                             remove their passkeys
    python -m app.cli disable-admin EMAIL    stop an admin signing in
    python -m app.cli sync-content           refresh content from GitHub now
    python -m app.cli build-help [--force]   rebuild /help now
    python -m app.cli check-videos           look for new YouTube videos now
                                             and rebuild /help if there are any

Run inside the api container, e.g.
    docker compose exec api python -m app.cli create-admin you@example.com
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import re
import sys

import pyotp
import qrcode
from sqlalchemy import delete, select

from app.config import get_settings
from app.db import dispose_engine, get_sessionmaker
from app.models import AdminPasskey, AdminSession, AdminUser
from app.security import MIN_PASSWORD_LENGTH, encrypt_secret, hash_password
from app.worker import run_content_sync, run_help_build, run_video_check
from app.youtube import enabled as youtube_enabled

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _ask_password() -> str:
    while True:
        first = getpass.getpass(f"Password (at least {MIN_PASSWORD_LENGTH} characters): ")
        if len(first) < MIN_PASSWORD_LENGTH:
            print("Too short.")
            continue
        if getpass.getpass("Repeat password: ") != first:
            print("The two did not match.")
            continue
        return first


def _enrol_totp(email: str) -> str:
    secret = pyotp.random_base32()
    uri = pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="The Logbook website")
    qr = qrcode.QRCode(border=1)
    qr.add_data(uri)
    qr.print_ascii(invert=True)
    print(f"\nOr enter this key in your authenticator app: {secret}\n")
    totp = pyotp.TOTP(secret)
    for _ in range(3):
        code = input("Enter the 6-digit code your app shows: ").strip()
        if totp.verify(code, valid_window=1):
            return secret
        print("That code did not match. Check the clock on this server and your phone.")
    raise SystemExit("Authenticator not confirmed; nothing was saved.")


async def create_admin(email: str) -> None:
    email = email.strip().lower()
    if not EMAIL_RE.match(email) or len(email) > 254:
        raise SystemExit("That is not a valid email address.")
    settings = get_settings()
    password_hash = hash_password(_ask_password())
    secret = _enrol_totp(email)
    async with get_sessionmaker()() as session:
        user = (
            await session.execute(select(AdminUser).where(AdminUser.email == email))
        ).scalar_one_or_none()
        created = user is None
        if user is None:
            user = AdminUser(email=email)
            session.add(user)
        user.password_hash = password_hash
        user.totp_secret_enc = encrypt_secret(settings, secret)
        user.totp_enabled = True
        user.totp_last_step = None
        user.failed_logins = 0
        user.locked_until = None
        user.is_active = True
        await session.flush()
        # Resetting credentials drops the old passkeys, which may be on a lost
        # device, and signs the admin out everywhere.
        await session.execute(delete(AdminPasskey).where(AdminPasskey.user_id == user.id))
        await session.execute(delete(AdminSession).where(AdminSession.user_id == user.id))
        await session.commit()
    print(f"Admin {'created' if created else 'updated'}: {email}")


async def disable_admin(email: str) -> None:
    async with get_sessionmaker()() as session:
        user = (
            await session.execute(select(AdminUser).where(AdminUser.email == email.strip().lower()))
        ).scalar_one_or_none()
        if user is None:
            raise SystemExit("No admin with that email.")
        user.is_active = False
        await session.execute(delete(AdminSession).where(AdminSession.user_id == user.id))
        await session.commit()
    print(f"Admin disabled: {email}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p_create = sub.add_parser("create-admin")
    p_create.add_argument("email")
    p_disable = sub.add_parser("disable-admin")
    p_disable.add_argument("email")
    sub.add_parser("sync-content")
    p_help = sub.add_parser("build-help")
    p_help.add_argument("--force", action="store_true")
    sub.add_parser("check-videos")
    args = parser.parse_args(argv)

    async def run() -> None:
        try:
            if args.command == "create-admin":
                await create_admin(args.email)
            elif args.command == "disable-admin":
                await disable_admin(args.email)
            elif args.command == "sync-content":
                print(f"Content synced at {(await run_content_sync())[:12]}")
            elif args.command == "build-help":
                sha = await run_help_build(force=args.force)
                print(f"Help built at {sha[:12]}" if sha else "Help already up to date")
            elif args.command == "check-videos":
                if not youtube_enabled(get_settings()):
                    raise SystemExit("YOUTUBE_API_KEY is not set.")
                print(f"{await run_video_check()} videos on YouTube")
                sha = await run_help_build()
                print(f"Help built at {sha[:12]}" if sha else "Help already up to date")
        finally:
            await dispose_engine()

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
