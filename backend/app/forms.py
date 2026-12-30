"""Validation for the public quote and contact forms."""

from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, Field, ValidationError, field_validator

from app.models import DEPARTMENT_TYPES, HOSTING_CHOICES, SERVICE_CHOICES

# Apostrophes are allowed before the @ (o'brien@example.org is a real
# mailbox) but not in the domain, where they are never valid.
EMAIL_RE = re.compile(r"^[^@\s<>\"]+@[^@\s<>\"']+\.[^@\s<>\"']+$")
PHONE_RE = re.compile(r"^[0-9+().\-\s]{0,40}$")
COUNT_RE = re.compile(r"[0-9]+")
# A local number without its area code. Shorter than this can't be called.
MIN_PHONE_DIGITS = 7


# What a MySQL TEXT column holds. A long message can pass its limit in
# characters and still not fit, because an emoji takes four bytes.
MAX_TEXT_BYTES = 65535


def fits_text(value: str) -> bool:
    return len(value.encode("utf-8", "surrogatepass")) <= MAX_TEXT_BYTES


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


Text = Annotated[str, BeforeValidator(_strip)]


def _email(value: str) -> str:
    if len(value) > 254 or not EMAIL_RE.match(value):
        raise ValueError("Enter a valid email address")
    return value


class QuoteForm(BaseModel):
    department_name: Text = Field(min_length=2, max_length=200)
    # Only the name, email, department and kind of help are required. The rest
    # is stored as an empty string when left blank.
    department_type: Text = ""
    member_count: int | None = Field(default=None, ge=1, le=100000)
    location: Text = Field(default="", max_length=200)
    contact_name: Text = Field(min_length=2, max_length=200)
    contact_role: Text = Field(default="", max_length=200)
    email: Text
    phone: Text = Field(default="", max_length=40)
    hosting: Text = ""
    services: list[str] = Field(min_length=1)
    # No longer asked on the page; still accepted from a form already open.
    timeline: Text = Field(default="", max_length=200)
    message: Text = Field(default="", max_length=5000)

    @field_validator("member_count", mode="before")
    @classmethod
    def _count(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        value = value.strip()
        if not value:
            return None
        # Digits only: int parsing would also take "35.0", "+35" and "3_5".
        if not COUNT_RE.fullmatch(value):
            raise ValueError("Enter a whole number, using digits only")
        return value

    @field_validator("department_type")
    @classmethod
    def _dept(cls, value: str) -> str:
        if value and value not in DEPARTMENT_TYPES:
            raise ValueError("Choose a department type")
        return value

    @field_validator("hosting")
    @classmethod
    def _hosting(cls, value: str) -> str:
        if value and value not in HOSTING_CHOICES:
            raise ValueError("Choose where The Logbook runs, or will run")
        return value

    @field_validator("services")
    @classmethod
    def _services(cls, value: list[str]) -> list[str]:
        chosen = [v for v in dict.fromkeys(value) if v in SERVICE_CHOICES]
        if not chosen or len(chosen) != len(set(value)):
            raise ValueError("Choose at least one kind of help")
        return chosen

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        return _email(value)

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        if not PHONE_RE.match(value):
            raise ValueError("Use digits, spaces and + ( ) - only")
        if value and sum(c in "0123456789" for c in value) < MIN_PHONE_DIGITS:
            raise ValueError("Enter a full phone number, with at least 7 digits")
        return value


class ContactForm(BaseModel):
    name: Text = Field(min_length=2, max_length=200)
    email: Text
    organization: Text = Field(default="", max_length=200)
    subject: Text = Field(min_length=2, max_length=200)
    message: Text = Field(min_length=10, max_length=5000)

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        return _email(value)


FIELD_LABELS = {
    "department_name": "Department name",
    "department_type": "Department type",
    "member_count": "Number of members",
    "location": "Location",
    "contact_name": "Your name",
    "contact_role": "Your role",
    "email": "Email",
    "phone": "Phone",
    "hosting": "Hosting",
    "services": "Help wanted",
    "timeline": "Timeline",
    "message": "Message",
    "name": "Your name",
    "organization": "Department or organization",
    "subject": "Subject",
}


# What to say when a required field was left empty. The shared messages below
# can't name it: the admin forms use the same field names for other things.
QUOTE_EMPTY = {
    "contact_name": "Enter your name",
    "email": "Enter your email address",
    "department_name": "Enter your department's name",
}
CONTACT_EMPTY = {
    "name": "Enter your name",
    "email": "Enter your email address",
    "subject": "Enter a subject",
    "message": "Enter a message",
}


def errors_by_field(exc: ValidationError, empty: dict[str, str] | None = None) -> dict[str, str]:
    """One plain message per field, for showing beside the inputs. `empty` has
    the message for each field that must not be left blank."""
    out: dict[str, str] = {}
    for err in exc.errors():
        field = str(err["loc"][0]) if err["loc"] else "form"
        if field in out:
            continue
        msg = str(err.get("msg", "Check this field"))
        msg = msg.removeprefix("Value error, ")
        kind = err.get("type", "")
        given = err.get("input")
        if empty and field in empty and (given is None or not str(given).strip()):
            msg = empty[field]
        elif kind == "string_too_short":
            least = err["ctx"]["min_length"]
            msg = "Write something first" if least == 1 else f"Use at least {least} characters"
        elif kind == "string_too_long":
            msg = f"Use {err['ctx']['max_length']:,} characters or fewer"
        elif kind in ("missing", "list_type"):
            msg = "This is required"
        elif kind == "too_short" and field == "services":
            msg = "Choose at least one kind of help"
        elif kind.startswith("int_") or kind in ("greater_than_equal", "less_than_equal"):
            msg = "Enter a whole number"
        out[field] = msg
    return out
