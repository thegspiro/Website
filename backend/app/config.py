"""Settings read from the environment.

Every value that differs between a laptop, Unraid and AWS comes from here, so
nothing about a host is written into code. Secrets have no defaults: the app
refuses to start without them rather than run with a guessable value.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import re
from functools import lru_cache
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_URL_LENGTH = 2048


def _is_ipv6(host: str) -> bool:
    try:
        ipaddress.IPv6Address(host)
    except ValueError:
        return False
    return True


# An address that is also a valid mailto: URI as written: no characters that
# mailto: gives a meaning to (#, ?, %) or that need quoting, and a domain
# with at least one dot.
SECURITY_EMAIL_RE = re.compile(
    r"[A-Za-z0-9.!$&'*+=^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+"
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    environment: str = Field(default="production", pattern="^(production|development|test)$")

    # Async URL for the app (mysql+aiomysql://...) and a sync URL for Alembic
    # (mysql+pymysql://...). Both point at the same database.
    database_url: str
    database_url_sync: str
    redis_url: str

    # The public address of the site, with no trailing slash. Used for
    # canonical links and for the /help build's sitemap.
    public_base_url: str = "https://thelogbook.us"

    # 32 random bytes, base64-encoded. Signs the public forms' CSRF tokens.
    secret_key: str
    # 32 random bytes, base64-encoded. Encrypts admin TOTP secrets at rest.
    encryption_key: str

    # Cookies are Secure unless explicitly turned off for local HTTP work.
    cookie_secure: bool = True
    admin_session_hours: int = Field(default=12, ge=1, le=168)
    # Customer portal sign-in lifetime, and how long an invite link works.
    portal_session_hours: int = Field(default=12, ge=1, le=168)
    portal_invite_days: int = Field(default=7, ge=1, le=30)
    # Tickets waiting on the department: a reminder email after this many
    # days without a reply, then the ticket is marked resolved after
    # ticket_auto_resolve_days. Replying reopens a resolved ticket.
    # TICKET_AUTO_RESOLVE_DAYS=0 turns both off.
    ticket_reminder_days: int = Field(default=7, ge=1, le=60)
    ticket_auto_resolve_days: int = Field(default=14, ge=0, le=90)
    # The built React portal (frontend/dist), copied here by the Dockerfile.
    portal_dir: str = "/app/portal"

    # Behind Cloudflare Tunnel the visitor's address arrives in
    # CF-Connecting-IP. Only trust it when nothing but the tunnel can reach
    # the app, which is how docker-compose.yml wires it.
    trust_cloudflare_headers: bool = True

    # Cloudflare Turnstile. When the secret is unset the forms still work but
    # rely on the honeypot and rate limit only; production should set both.
    turnstile_site_key: str = ""
    turnstile_secret_key: str = ""

    form_rate_limit_per_hour: int = Field(default=5, ge=1, le=1000)
    login_rate_limit_per_15min: int = Field(default=10, ge=1, le=1000)

    # Content refresh from The Logbook's repository.
    source_repo: str = Field(default="thegspiro/the-logbook", pattern=r"^[\w.-]+/[\w.-]+$")
    source_branch: str = Field(default="main", pattern=r"^[\w./-]+$")
    github_token: str = ""
    github_api_url: str = "https://api.github.com"
    content_sync_minutes: int = Field(default=60, ge=5, le=1440)

    # New videos on The Logbook's YouTube channel, added to /help once a day.
    # Off until YOUTUBE_API_KEY is set: a Google API key that may use only the
    # YouTube Data API v3.
    youtube_api_key: str = ""
    youtube_channel_id: str = Field(
        default="UCMNJacGMXHzFb0J211eKjAA", pattern=r"^UC[A-Za-z0-9_-]{22}$"
    )
    youtube_check_hour: int = Field(default=5, ge=0, le=23)
    youtube_check_timezone: str = "America/New_York"

    # Terms and Privacy pages; also need every [FILL-IN] field replaced.
    legal_pages_enabled: bool = False

    # Where the /help builds are kept. Shared by the worker (writes) and the
    # API (reads) through a volume.
    help_dir: str = "/data/help"
    # Ticket attachments, on a volume the API can write. Back it up with the
    # database.
    attachments_dir: str = "/data/attachments"
    help_keep_releases: int = Field(default=3, ge=1, le=20)
    help_build_timeout_seconds: int = Field(default=900, ge=60, le=7200)

    # Email (Google Workspace or any SMTP server). Email is off until
    # SMTP_HOST and MAIL_FROM are both set. For Google Workspace use
    # smtp.gmail.com, port 587, the support mailbox as SMTP_USERNAME and an
    # app password as SMTP_PASSWORD.
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_timeout_seconds: int = Field(default=20, ge=5, le=120)
    # The address emails come from (the support mailbox) and its display name.
    mail_from: str = ""
    mail_from_name: str = Field(default="The Logbook support", max_length=80)
    # Where new-ticket and reply alerts go when nobody handles the ticket.
    # Empty means MAIL_FROM.
    mail_notify_to: str = ""

    # Reading people's emailed answers from the support mailbox over IMAP.
    # Off until IMAP_HOST is set (imap.gmail.com for Google Workspace). The
    # mailbox is opened read-only. An empty username or password means the
    # SMTP one.
    imap_host: str = ""
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_username: str = ""
    imap_password: str = ""

    # Where people report security problems, published at
    # /.well-known/security.txt (RFC 9116): an email address or an https://
    # page. Empty means the file is not served.
    security_contact: str = ""

    @field_validator("youtube_api_key")
    @classmethod
    def _header_safe_key(cls, value: str) -> str:
        value = value.strip()
        if value and not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            raise ValueError("must be a Google API key: letters, digits, '-', '_' and '.' only")
        return value

    @field_validator("youtube_check_timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
            raise ValueError("must be a time zone name, such as America/New_York") from exc
        return value

    @field_validator("security_contact")
    @classmethod
    def _security_contact(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return value
        if any(c.isspace() or not c.isprintable() for c in value):
            raise ValueError("must be an email address or an https:// address, on one line")
        if value.startswith("https://"):
            if len(value) > MAX_URL_LENGTH:
                raise ValueError(f"must be at most {MAX_URL_LENGTH} characters")
            try:
                parts = urlsplit(value)
                parts.port  # noqa: B018 - raises ValueError on a bad port
            except ValueError as exc:
                raise ValueError("must be a valid https:// address") from exc
            if not parts.hostname or not ("." in parts.hostname or _is_ipv6(parts.hostname)):
                raise ValueError("must be an https:// address with a host name")
            return value
        if not SECURITY_EMAIL_RE.fullmatch(value) or len(value) > 254:
            raise ValueError("must be an email address, such as security@example.org")
        return value

    @field_validator("mail_from", "mail_notify_to")
    @classmethod
    def _plain_address(cls, value: str) -> str:
        value = value.strip()
        if value and (
            value.count("@") != 1 or any(c in value for c in ' <>,;\r\n"') or len(value) > 254
        ):
            raise ValueError("must be a plain email address, such as support@example.org")
        return value

    @field_validator("mail_from")
    @classmethod
    def _ascii_sender(cls, value: str) -> str:
        # The From header and Message-ID are built from this address without
        # SMTPUTF8, which Google Workspace sender addresses never need. Alert
        # recipients (MAIL_NOTIFY_TO) may be any address, like a contact's.
        if not value.isascii():
            raise ValueError("must use only ASCII letters, such as support@example.org")
        return value

    @field_validator("mail_from_name")
    @classmethod
    def _one_line_name(cls, value: str) -> str:
        if "\r" in value or "\n" in value:
            raise ValueError("must be one line")
        return value

    @field_validator("secret_key", "encryption_key")
    @classmethod
    def _must_be_32_bytes(cls, value: str) -> str:
        try:
            raw = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("must be base64") from exc
        if len(raw) != 32:
            raise ValueError("must decode to exactly 32 bytes")
        return value

    @field_validator("public_base_url")
    @classmethod
    def _no_trailing_slash(cls, value: str) -> str:
        if not value.startswith(("https://", "http://")):
            raise ValueError("must start with https:// or http://")
        return value.rstrip("/")

    @model_validator(mode="after")
    def _resolve_after_reminder(self) -> Settings:
        if 0 < self.ticket_auto_resolve_days <= self.ticket_reminder_days:
            raise ValueError(
                "TICKET_AUTO_RESOLVE_DAYS must be more than TICKET_REMINDER_DAYS, "
                "or 0 to turn automatic resolving off"
            )
        return self

    @property
    def secret_key_bytes(self) -> bytes:
        return base64.b64decode(self.secret_key)

    @property
    def encryption_key_bytes(self) -> bytes:
        return base64.b64decode(self.encryption_key)

    @property
    def help_site_url(self) -> str:
        return f"{self.public_base_url}/help/"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
