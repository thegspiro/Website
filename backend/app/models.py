from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    VARBINARY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Long rendered HTML (the README's module list, the FAQ) exceeds TEXT's 64 KB.
LongText = Text().with_variant(LONGTEXT(), "mysql")

REQUEST_STATUSES = ("new", "reviewed", "quoted", "closed")
CONTACT_STATUSES = ("new", "replied", "closed")
DEPARTMENT_TYPES = ("volunteer", "combination", "career", "other")
HOSTING_CHOICES = ("not_installed", "unraid", "docker", "cloud", "other", "unsure")
SERVICE_CHOICES = ("install", "setup", "hourly", "block", "retainer", "annual", "other")
# Ticket statuses, in the order a ticket usually moves through them.
TICKET_STATUSES = ("new", "waiting_on_us", "waiting_on_customer", "resolved", "closed")
# Statuses a customer reply moves back to "waiting_on_us"; a closed ticket
# takes no more replies.
TICKET_REOPENABLE = ("new", "waiting_on_us", "waiting_on_customer", "resolved")
# Statuses in which the department is waiting on support, so the response
# target applies.
TICKET_AWAITING_SUPPORT = ("new", "waiting_on_us")
# P1 is the most urgent. New tickets start at P3.
TICKET_PRIORITIES = ("P1", "P2", "P3", "P4")
DEFAULT_PRIORITY = "P3"
# Admin-only grouping for the queue and reports; "" means not yet sorted.


class Base(DeclarativeBase):
    pass


class ContentItem(Base):
    """A piece of the public site refreshed from The Logbook's repository."""

    __tablename__ = "content_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    source_path: Mapped[str] = mapped_column(String(255))
    source_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    body_html: Mapped[str] = mapped_column(LongText, default="")
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Release(Base):
    __tablename__ = "releases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tag_name: Mapped[str] = mapped_column(String(128), unique=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    prerelease: Mapped[bool] = mapped_column(Boolean, default=False)
    html_url: Mapped[str] = mapped_column(String(512), default="")
    body_html: Mapped[str] = mapped_column(LongText, default="")


class SyncState(Base):
    """Last outcome of each background job, shown on the admin page."""

    __tablename__ = "sync_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job: Mapped[str] = mapped_column(String(32), unique=True)
    last_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class QuoteRequest(Base):
    __tablename__ = "quote_requests"
    __table_args__ = (Index("ix_quote_requests_status_created", "status", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    department_name: Mapped[str] = mapped_column(String(200))
    department_type: Mapped[str] = mapped_column(String(32))
    member_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    location: Mapped[str] = mapped_column(String(200), default="")
    contact_name: Mapped[str] = mapped_column(String(200))
    contact_role: Mapped[str] = mapped_column(String(200), default="")
    email: Mapped[str] = mapped_column(String(254))
    phone: Mapped[str] = mapped_column(String(40), default="")
    hosting: Mapped[str] = mapped_column(String(32))
    services: Mapped[list] = mapped_column(JSON)
    timeline: Mapped[str] = mapped_column(String(200), default="")
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="new")
    # "website" for the public form; otherwise an admin added it by hand and
    # this says how they heard from the department.
    source: Mapped[str] = mapped_column(String(16), default="website", server_default="website")
    admin_notes: Mapped[str] = mapped_column(Text, default="")
    # Why the sale was lost: a key of LOST_REASONS, and a comment.
    lost_reason: Mapped[str] = mapped_column(String(24), default="", server_default="")
    lost_note: Mapped[str] = mapped_column(String(500), default="", server_default="")
    # A keyed hash, never the raw address: enough to spot repeat senders.
    ip_hash: Mapped[str] = mapped_column(String(64), default="")
    # The ticket this was turned into, if any. From then on the conversation
    # carries on there.
    ticket_id: Mapped[int | None] = mapped_column(
        ForeignKey("tickets.id", ondelete="SET NULL", name="fk_quote_requests_ticket"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ContactMessage(Base):
    __tablename__ = "contact_messages"
    __table_args__ = (Index("ix_contact_messages_status_created", "status", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(254))
    organization: Mapped[str] = mapped_column(String(200), default="")
    subject: Mapped[str] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="new")
    admin_notes: Mapped[str] = mapped_column(Text, default="")
    ip_hash: Mapped[str] = mapped_column(String(64), default="")
    # The ticket this was turned into, if any. From then on the conversation
    # carries on there.
    ticket_id: Mapped[int | None] = mapped_column(
        ForeignKey("tickets.id", ondelete="SET NULL", name="fk_contact_messages_ticket"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class InquiryReply(Base):
    """One message in the conversation about a quote request or a contact
    message, after the form itself: a reply emailed from admin, or the
    person's emailed answer added by an admin. Exactly one of
    quote_request_id and contact_message_id is set."""

    __tablename__ = "inquiry_replies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    quote_request_id: Mapped[int | None] = mapped_column(
        ForeignKey("quote_requests.id", ondelete="CASCADE"), nullable=True
    )
    contact_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("contact_messages.id", ondelete="CASCADE"), nullable=True
    )
    # "admin" for a reply from support, "sender" for the person's answer.
    author_type: Mapped[str] = mapped_column(String(16))
    # Who sent the reply, or who added the answer.
    admin_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    body: Mapped[str] = mapped_column(Text)
    # The email that carried a reply from support.
    email_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_outbox.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AdminUser(Base):
    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    # AES-GCM ciphertext of the base32 TOTP secret; NULL until enrolment.
    totp_secret_enc: Mapped[str | None] = mapped_column(String(255), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # The last accepted TOTP time step, so a code cannot be replayed.
    totp_last_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AdminSession(Base):
    __tablename__ = "admin_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # SHA-256 of the cookie value; the cookie itself is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("admin_users.id", ondelete="CASCADE"))
    # "password" = password accepted, waiting for TOTP; "full" = signed in.
    stage: Mapped[str] = mapped_column(String(16))
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class PasskeyColumns:
    """What is kept for a passkey: only its public half, so nothing here can
    be used to sign in. The private half never leaves the person's device or
    password manager."""

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    credential_id: Mapped[bytes] = mapped_column(VARBINARY(1023), unique=True)
    public_key: Mapped[bytes] = mapped_column(LargeBinary)
    # Counts up on devices that keep a counter; 0 on those that don't. A
    # number that goes backwards means a copied key, and is refused.
    sign_count: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    # The person's own name for it, such as "Work laptop".
    name: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AdminPasskey(PasskeyColumns, Base):
    __tablename__ = "admin_passkeys"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("admin_users.id", ondelete="CASCADE"), index=True
    )


class AdminAuditLog(Base):
    __tablename__ = "admin_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(128), default="")
    ip_hash: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Department(Base):
    """A customer: one fire or EMS department."""

    __tablename__ = "departments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    department_type: Mapped[str] = mapped_column(String(32))
    location: Mapped[str] = mapped_column(String(200), default="")
    hosting: Mapped[str] = mapped_column(String(32))
    # Seen by admins only, never returned by the portal API.
    admin_notes: Mapped[str] = mapped_column(Text, default="")
    # The version of The Logbook the department runs, as last known.
    logbook_version: Mapped[str] = mapped_column(String(40), default="", server_default="")
    # Their support plan, in the admin's words, and when it renews. Shown to
    # the department in the portal.
    plan_name: Mapped[str] = mapped_column(String(100), default="", server_default="")
    plan_renews_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CustomerUser(Base):
    """A department contact who can sign in to the portal.

    Accounts are made by an admin and finished by the contact through a
    one-time invite link, where they choose a password and enrol an
    authenticator. Until then password_hash is NULL and sign-in is refused.
    """

    __tablename__ = "customer_users"
    __table_args__ = (Index("ix_customer_users_department", "department_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    role: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    totp_secret_enc: Mapped[str | None] = mapped_column(String(255), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_last_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CustomerInvite(Base):
    __tablename__ = "customer_invites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # SHA-256 of the link's token; the token itself is shown once and not kept.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("customer_users.id", ondelete="CASCADE"))
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The authenticator secret offered while the invite is being finished
    # (AES-GCM, like admin secrets). It moves to the contact's account only
    # when they confirm a code from it.
    totp_secret_enc: Mapped[str | None] = mapped_column(String(255), nullable=True)


class CustomerSession(Base):
    __tablename__ = "customer_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("customer_users.id", ondelete="CASCADE"))
    # "password" = password accepted, waiting for TOTP; "full" = signed in.
    stage: Mapped[str] = mapped_column(String(16))
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class CustomerPasskey(PasskeyColumns, Base):
    __tablename__ = "customer_passkeys"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("customer_users.id", ondelete="CASCADE"), index=True
    )


class CustomerAuditLog(Base):
    __tablename__ = "customer_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("customer_users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(128), default="")
    ip_hash: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        Index("ix_tickets_department_activity", "department_id", "last_activity_at"),
        Index("ix_tickets_status_activity", "status", "last_activity_at"),
        Index("ix_tickets_waiting", "waiting_since"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id", ondelete="CASCADE"))
    opened_by: Mapped[int | None] = mapped_column(
        ForeignKey("customer_users.id", ondelete="SET NULL"), nullable=True
    )
    subject: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(24), default="new")
    priority: Mapped[str] = mapped_column(String(2), default=DEFAULT_PRIORITY, server_default="P3")
    category: Mapped[str] = mapped_column(String(32), default="", server_default="")
    assignee_id: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    # When the department started waiting on support (a new ticket or a
    # customer reply); None while the ball is in the customer's court. The
    # response due time is this plus the target for the ticket's priority.
    waiting_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_activity_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # When the department was last reminded that support is waiting on them.
    # A reminder counts for the quiet spell it was sent in: one older than
    # last_activity_at belongs to an earlier spell.
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The reminder email for that spell, if one was queued. With email on,
    # the ticket is only resolved once this has actually been sent.
    reminder_email_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_outbox.id", ondelete="SET NULL", name="fk_tickets_reminder_email"),
        nullable=True,
    )


class TicketMessage(Base):
    __tablename__ = "ticket_messages"
    __table_args__ = (Index("ix_ticket_messages_ticket", "ticket_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    # "customer" or "admin"; the matching id column says who.
    author_type: Mapped[str] = mapped_column(String(16))
    customer_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("customer_users.id", ondelete="SET NULL"), nullable=True
    )
    admin_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    body: Mapped[str] = mapped_column(Text)
    # The email that carried the whole reply, for a contact without a portal
    # sign-in. NULL for everything else, including portal notices.
    email_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_outbox.id", ondelete="SET NULL", name="fk_ticket_messages_email"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class TicketNote(Base):
    """An internal note on a ticket. Kept apart from ticket_messages so that
    nothing which lists a conversation for the portal can ever include one."""

    __tablename__ = "ticket_notes"
    __table_args__ = (Index("ix_ticket_notes_ticket", "ticket_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    admin_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class CannedReply(Base):
    """A saved reply an admin can start from."""

    __tablename__ = "canned_replies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(120), unique=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class TimeEntry(Base):
    """Time spent on a ticket. Billable minutes count against the
    department's purchased hours."""

    __tablename__ = "time_entries"
    __table_args__ = (Index("ix_time_entries_ticket", "ticket_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    admin_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    minutes: Mapped[int] = mapped_column(Integer)
    work_date: Mapped[date] = mapped_column(Date)
    billable: Mapped[bool] = mapped_column(Boolean, default=True)
    # Admin-only; the portal shows totals, never these notes.
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class HourBlock(Base):
    """Support hours a department has bought."""

    __tablename__ = "hour_blocks"
    __table_args__ = (Index("ix_hour_blocks_department", "department_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id", ondelete="CASCADE"))
    minutes: Mapped[int] = mapped_column(Integer)
    purchased_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(String(255), default="")
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class TicketCategory(Base):
    """A ticket category admins manage. Tickets store the key, which never
    changes, so renaming a category relabels its tickets. Hidden categories
    leave the picker but stay on the tickets that use them."""

    __tablename__ = "ticket_categories"

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    label: Mapped[str] = mapped_column(String(60), unique=True)
    sort_order: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ResponseTarget(Base):
    """How many hours support aims to respond within, per priority. A
    priority without a row has no target and is never shown as overdue."""

    __tablename__ = "response_targets"

    priority: Mapped[str] = mapped_column(String(2), primary_key=True)
    hours: Mapped[int] = mapped_column(Integer)


class EmailOutbox(Base):
    """Emails waiting to go out, and a short record of those that went.

    Rows are added in the same transaction as the change they report and
    sent by the worker. Emails about portal tickets are notices without the
    ticket's text; only replies to people without a portal sign-in carry the
    reply itself."""

    __tablename__ = "email_outbox"
    __table_args__ = (Index("ix_email_outbox_due", "sent_at", "gave_up_at", "next_attempt_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Set for email to a department contact; checked again before sending.
    customer_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("customer_users.id", ondelete="CASCADE"), nullable=True
    )
    to_addr: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(200))
    body_text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(32))
    # The email's Message-ID, which a reply names in its headers: that is how
    # an answer finds its conversation. NULL on rows older than this column.
    message_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    # The Message-ID of the previous email in the conversation, so mail
    # programs show them as one thread.
    in_reply_to: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    gave_up_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class InboundEmail(Base):
    """An email from the support mailbox that was handled, so it is never
    added twice. Mail that belongs to no conversation is not recorded."""

    __tablename__ = "inbound_emails"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # SHA-256 of the email's Message-ID.
    message_key: Mapped[str] = mapped_column(String(64), unique=True)
    # "answer", "auto_reply" or "returned".
    outcome: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


QUOTE_STATUSES = ("draft", "sent", "accepted", "declined", "withdrawn")
QUOTE_ITEM_KINDS = ("service", "hours")
# How often a line is paid.
BILLINGS = ("once", "monthly", "yearly")
# Why a sale was lost. The portal words these for the department in
# frontend/src/pages/QuotePage.tsx, which leaves out "no_reply".
LOST_REASONS = ("price", "timing", "approval", "elsewhere", "ourselves", "no_reply", "other")


class Quote(Base):
    """A priced quote for one department. Drafts are only seen by admins;
    once sent it is fixed, and the department accepts or declines it in the
    portal. Money is whole cents. The total is what is due at the start: lines
    paid once, and the first month or year of the others."""

    __tablename__ = "quotes"
    __table_args__ = (Index("ix_quotes_department", "department_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id", ondelete="CASCADE"))
    # The request it answers, if it was started from one.
    quote_request_id: Mapped[int | None] = mapped_column(
        ForeignKey("quote_requests.id", ondelete="SET NULL", name="fk_quotes_quote_request"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="draft")
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    total_cents: Mapped[int] = mapped_column(Integer, default=0)
    # Why it was declined, from the department or noted by an admin. Set on a
    # withdrawn quote only when it was given up on, not replaced.
    lost_reason: Mapped[str] = mapped_column(String(24), default="", server_default="")
    lost_note: Mapped[str] = mapped_column(String(500), default="", server_default="")
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    decided_by: Mapped[int | None] = mapped_column(
        ForeignKey("customer_users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class QuoteItem(Base):
    """One line of a quote. A line of kind "hours" is prepaid support time:
    accepting the quote adds those hours to the department's balance."""

    __tablename__ = "quote_items"
    __table_args__ = (Index("ix_quote_items_quote", "quote_id", "position"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("quotes.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16), default="service")
    description: Mapped[str] = mapped_column(String(255))
    billing: Mapped[str] = mapped_column(String(8), default="once", server_default="once")
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    unit_cents: Mapped[int] = mapped_column(Integer)
    line_cents: Mapped[int] = mapped_column(Integer)


class PriceItem(Base):
    """Something on the price list. Quotes copy it, so changing or deleting
    it here leaves them as they are."""

    __tablename__ = "price_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    description: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16), default="service")
    billing: Mapped[str] = mapped_column(String(8), default="once")
    unit_cents: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class TicketAttachment(Base):
    """A file attached to a ticket message. The bytes are on disk under
    ATTACHMENTS_DIR, named by storage_key; nothing here is a path."""

    __tablename__ = "ticket_attachments"
    __table_args__ = (Index("ix_ticket_attachments_message", "message_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    message_id: Mapped[int] = mapped_column(ForeignKey("ticket_messages.id", ondelete="CASCADE"))
    storage_key: Mapped[str] = mapped_column(String(32), unique=True)
    filename: Mapped[str] = mapped_column(String(160))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class TicketRating(Base):
    """How the department rated the help on a resolved or closed ticket: one
    rating per ticket, which a contact can change. 1 is very poor, 5
    excellent."""

    __tablename__ = "ticket_ratings"
    __table_args__ = (
        Index("ix_ticket_ratings_updated", "updated_at"),
        CheckConstraint("score BETWEEN 1 AND 5", name="ck_ticket_ratings_score"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), unique=True
    )
    customer_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("customer_users.id", ondelete="SET NULL"), nullable=True
    )
    score: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class FollowUp(Base):
    """A date an admin set to get back to someone, with a short note. Exactly
    one of the four target columns is set. Seen by admins only."""

    __tablename__ = "follow_ups"
    __table_args__ = (Index("ix_follow_ups_open", "done_at", "due_on"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    quote_request_id: Mapped[int | None] = mapped_column(
        ForeignKey("quote_requests.id", ondelete="CASCADE"), nullable=True, index=True
    )
    contact_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("contact_messages.id", ondelete="CASCADE"), nullable=True, index=True
    )
    quote_id: Mapped[int | None] = mapped_column(
        ForeignKey("quotes.id", ondelete="CASCADE"), nullable=True, index=True
    )
    department_id: Mapped[int | None] = mapped_column(
        ForeignKey("departments.id", ondelete="CASCADE"), nullable=True, index=True
    )
    due_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(String(200), default="", server_default="")
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # Set once it is dealt with; NULL while it is open.
    done_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


NOTE_KINDS = ("call", "meeting", "email", "note")


class DepartmentNote(Base):
    """A call, a meeting or anything else an admin wrote down about a
    department. Seen by admins only, never returned by the portal API."""

    __tablename__ = "department_notes"
    __table_args__ = (Index("ix_department_notes_day", "department_id", "happened_on"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    happened_on: Mapped[date] = mapped_column(Date)
    body: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
