"""Rules for priced quotes, shared by the admin pages and the portal API."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.mail import contact_for_department, one_line, queue_email, support_inbox
from app.models import QUOTE_ITEM_KINDS, Department, HourBlock, Quote, QuoteItem

ITEM_ROWS = 8
MAX_QUANTITY = Decimal("10000")
MAX_UNIT_CENTS = 100_000_000  # $1,000,000.00
QUOTE_STATUS_LABELS = {
    "draft": "Draft",
    "sent": "Waiting for the department",
    "accepted": "Accepted",
    "declined": "Declined",
    "withdrawn": "Withdrawn",
}
LOST_REASON_LABELS = {
    "price": "Price",
    "timing": "Not the right time",
    "approval": "Not approved",
    "elsewhere": "Chose something else",
    "ourselves": "Doing it themselves",
    "no_reply": "Stopped answering",
    "other": "Something else",
}
MAX_LOST_NOTE = 500
ITEM_KIND_LABELS = {"service": "Service", "hours": "Prepaid support hours"}


@dataclass(frozen=True)
class ItemInput:
    kind: str
    description: str
    quantity: Decimal
    unit_cents: int

    @property
    def line_cents(self) -> int:
        return line_total(self.quantity, self.unit_cents)


def money(cents: int) -> str:
    """Whole cents as dollars for people: 123450 -> "$1,234.50"."""
    sign = "-" if cents < 0 else ""
    dollars, rest = divmod(abs(cents), 100)
    return f"{sign}${dollars:,}.{rest:02d}"


def line_total(quantity: Decimal, unit_cents: int) -> int:
    return int((quantity * unit_cents).quantize(Decimal(1), rounding=ROUND_HALF_UP))


# US number format only: digits, optional thousands commas in the right
# places, optional decimal point; ".5" is fine. "95,50" is refused rather
# than read as 9550.
NUMBER_RE = re.compile(r"^(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)$")


def _decimal(text: str, money: bool = False) -> Decimal | None:
    text = text.strip()
    if money and text.startswith("$"):
        text = text[1:]
    if not NUMBER_RE.match(text):
        return None
    try:
        value = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def parse_items(form: dict[str, str]) -> tuple[list[ItemInput], dict[str, str]]:
    """Read the item rows (item-N-description, -kind, -quantity, -price).

    A row with every box empty is skipped. Errors are keyed by box name so the
    page can mark the box."""
    items: list[ItemInput] = []
    errors: dict[str, str] = {}
    for n in range(ITEM_ROWS):
        prefix = f"item-{n}-"
        description = " ".join(form.get(prefix + "description", "").split())
        quantity_text = form.get(prefix + "quantity", "").strip()
        price_text = form.get(prefix + "price", "").strip()
        kind = form.get(prefix + "kind", "service")
        if not (description or quantity_text or price_text):
            continue
        if not description or len(description) > 255:
            errors[prefix + "description"] = "Describe the item in up to 255 characters"
        if kind not in QUOTE_ITEM_KINDS:
            errors[prefix + "kind"] = "Choose what kind of item this is"
        quantity = _decimal(quantity_text or "1")
        if quantity is None or quantity <= 0 or quantity > MAX_QUANTITY:
            errors[prefix + "quantity"] = "Enter a quantity from 0.01 to 10000, such as 1.5"
        elif quantity != quantity.quantize(Decimal("0.01")):
            errors[prefix + "quantity"] = "Use at most two decimal places"
        price = _decimal(price_text, money=True)
        if price is None or price < 0 or price * 100 > MAX_UNIT_CENTS:
            errors[prefix + "price"] = "Enter a price in dollars, such as 95, 95.50 or 1,250"
        elif price != price.quantize(Decimal("0.01")):
            errors[prefix + "price"] = "Use whole cents"
        if not any(k.startswith(prefix) for k in errors):
            assert quantity is not None and price is not None
            items.append(ItemInput(kind, description, quantity, int(price * 100)))
    if not items and not errors:
        errors["items"] = "Add at least one item"
    return items, errors


def replace_items(
    quote: Quote, existing: list[QuoteItem], items: list[ItemInput]
) -> list[QuoteItem]:
    rows = [
        QuoteItem(
            quote_id=quote.id,
            position=i,
            kind=item.kind,
            description=item.description,
            quantity=item.quantity,
            unit_cents=item.unit_cents,
            line_cents=item.line_cents,
        )
        for i, item in enumerate(items)
    ]
    quote.total_cents = sum(row.line_cents for row in rows)
    return rows


async def quote_items(
    session: AsyncSession, quote_id: int, *, locking: bool = False
) -> list[QuoteItem]:
    """The quote's lines. Pass locking=True after locking the quote in a
    request that changes it: on MySQL's REPEATABLE READ a plain read could
    return lines from before an edit that committed while waiting for the
    lock, and the stale-page check would miss it."""
    query = select(QuoteItem).where(QuoteItem.quote_id == quote_id).order_by(QuoteItem.position)
    if locking:
        query = query.with_for_update().execution_options(populate_existing=True)
    return list((await session.execute(query)).scalars())


def read_lost(form: Mapping[str, object]) -> tuple[str, str]:
    """The reason and comment from an admin form; ValueError if either is not
    one the page could have sent."""
    reason = str(form.get("lost_reason") or "")
    note = " ".join(str(form.get("lost_note") or "").split())
    if reason and reason not in LOST_REASON_LABELS:
        raise ValueError("Choose a reason from the list")
    if len(note) > MAX_LOST_NOTE:
        raise ValueError(f"Keep the comment under {MAX_LOST_NOTE} characters")
    return reason, note


def is_lost(quote: Quote) -> bool:
    return quote.status == "declined" or (quote.status == "withdrawn" and bool(quote.lost_reason))


def is_expired(quote: Quote, today: date) -> bool:
    return quote.valid_until is not None and quote.valid_until < today


def hours_minutes(items: list[QuoteItem]) -> int:
    """Support time an accepted quote adds: hours lines, to the nearest minute."""
    total = sum((item.quantity for item in items if item.kind == "hours"), Decimal(0))
    return math.floor(total * 60 + Decimal("0.5"))


async def credit_hours(
    session: AsyncSession, quote: Quote, items: list[QuoteItem], today: date
) -> int:
    minutes = hours_minutes(items)
    if minutes > 0:
        session.add(
            HourBlock(
                department_id=quote.department_id,
                minutes=minutes,
                purchased_on=today,
                note=f"Quote #{quote.id}",
                created_by=quote.created_by,
            )
        )
    return minutes


async def notify_quote_sent(
    session: AsyncSession, settings: Settings, quote: Quote, department: Department
) -> None:
    contact = await contact_for_department(session, department.id)
    if contact is None:
        return
    link = f"{settings.public_base_url}/portal/quotes/{quote.id}"
    expiry = f" It is valid until {quote.valid_until.isoformat()}." if quote.valid_until else ""
    await queue_email(
        session,
        settings,
        contact.email,
        f"[Quote #{quote.id}] {quote.title}",
        f"Hello {contact.name},\n\n"
        f'The Logbook support sent {department.name} a quote, "{one_line(quote.title)}", '
        f"for {money(quote.total_cents)}.{expiry}\n\n"
        f"Review it and accept or decline it here:\n{link}\n\n"
        "The Logbook support\n",
        "quote_sent",
        customer=contact,
    )


async def notify_quote_decided(
    session: AsyncSession, settings: Settings, quote: Quote, department: Department, who: str
) -> None:
    link = f"{settings.public_base_url}/admin/quotations/{quote.id}"
    why = LOST_REASON_LABELS.get(quote.lost_reason, "")
    if quote.lost_note:
        why = f"{why}. {quote.lost_note}" if why else quote.lost_note
    why = f"Why: {why}\n\n" if why else ""
    await queue_email(
        session,
        settings,
        support_inbox(settings),
        f"[Quote #{quote.id}] {quote.status.capitalize()}: {quote.title}",
        f"{who} at {department.name} {quote.status} quote #{quote.id}, "
        f'"{one_line(quote.title)}" ({money(quote.total_cents)}).\n\n'
        f"{why}Open it in admin:\n{link}\n",
        "quote_decided",
    )


def decided_now(quote: Quote, status: str, customer_id: int, now: datetime) -> None:
    quote.status = status
    quote.decided_at = now
    quote.decided_by = customer_id
