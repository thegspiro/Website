"""The sales board: every open sale by stage, and those won or lost lately.

A sale is a quote request with the quotes written for it, or a quote written
without a request. Its stage is worked out from their statuses each time, so
nothing has to be moved by hand and the board cannot disagree with them.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.follow_ups import is_late
from app.models import Department, FollowUp, Quote, QuoteRequest, Ticket
from app.quotes import LOST_REASON_LABELS, is_lost

OPEN_STAGES = (
    ("new", "New"),
    ("talking", "Talking"),
    ("draft", "Writing a quote"),
    ("sent", "Quote sent"),
)
# How long a finished sale stays on the board.
RECENT_DAYS = 90
# A safety limit on what one page loads, far above what the business has.
MAX_ROWS = 1000

SOURCE_LABELS = {
    "website": "Website form",
    "phone": "Phone call",
    "email": "Email",
    "in_person": "In person",
    "event": "Conference or event",
    "referral": "Referral",
    "other": "Something else",
}


def _why(item: Quote | QuoteRequest) -> dict[str, str]:
    return {
        "reason": LOST_REASON_LABELS.get(item.lost_reason or "", ""),
        "why": item.lost_note or "",
    }


def _quote_card(quote: Quote, who: str, stage: str, since: datetime, cents: int) -> dict[str, Any]:
    return {
        "stage": stage,
        "href": f"/admin/quotations/{quote.id}",
        "title": who,
        "about": quote.title,
        "cents": cents,
        "since": since,
        "keys": {("quote_id", quote.id)},
        "expires": quote.valid_until if quote.status == "sent" else None,
    }


def lone_quote(quote: Quote, department: str) -> dict[str, Any] | None:
    """A quote that has no request, or outlived the sale it belonged to."""
    if quote.status == "withdrawn" and not is_lost(quote):
        return None  # taken back to be replaced
    stage = "lost" if is_lost(quote) else {"accepted": "won"}.get(quote.status, quote.status)
    since = {"draft": quote.created_at, "sent": quote.sent_at}.get(quote.status, quote.decided_at)
    card = _quote_card(quote, department, stage, since or quote.updated_at, quote.total_cents)
    return {**card, **_why(quote)}


def sale_cards(
    request: QuoteRequest, quotes: list[tuple[Quote, str]], ticket_open: bool
) -> list[dict[str, Any]]:
    """The cards for one request: one for the sale, and one for each quote
    still open after another was accepted, since it can be accepted too."""
    card: dict[str, Any] = {
        "href": f"/admin/quotes/{request.id}",
        "title": request.department_name,
        "about": request.contact_name,
        "cents": None,
        "keys": {("quote_request_id", request.id)} | {("quote_id", q.id) for q, _ in quotes},
    }
    by_status: dict[str, list[Quote]] = defaultdict(list)
    for quote, _ in sorted(quotes, key=lambda pair: pair[0].id):
        by_status[quote.status].append(quote)

    if accepted := by_status["accepted"]:
        card.update(
            stage="won",
            href=f"/admin/quotations/{accepted[-1].id}",
            cents=sum(q.total_cents for q in accepted),
            since=max(q.decided_at or q.updated_at for q in accepted),
        )
        still_open = [lone_quote(q, name) for q, name in quotes if q.status in ("draft", "sent")]
        return [card, *(c for c in still_open if c)]
    for status in ("sent", "draft"):
        if by_status[status]:
            newest = by_status[status][-1]
            card.update(
                expires=newest.valid_until if status == "sent" else None,
                stage=status,
                href=f"/admin/quotations/{newest.id}",
                cents=newest.total_cents,
                since=(newest.sent_at if status == "sent" else None) or newest.created_at,
            )
            if request.status == "new":
                card["waiting"] = True
                # Sending a quote answers a request, so this is a new message.
                # It is on the request's page, not the quote's.
                if status == "sent":
                    card["href"] = f"/admin/quotes/{request.id}"
            return [card]
    if request.status == "new":
        return [{**card, "stage": "new", "since": request.created_at}]
    if request.ticket_id is not None:
        # The conversation moved to the ticket. Once that is resolved with no
        # quote written, it was a question rather than a sale.
        if not ticket_open:
            return []
        href = f"/admin/tickets/{request.ticket_id}"
        return [{**card, "stage": "talking", "since": request.created_at, "href": href}]
    if lost := [q for q, _ in quotes if is_lost(q)]:
        last = max(lost, key=lambda q: q.id)
        return [
            {
                **card,
                "stage": "lost",
                "cents": last.total_cents,
                "since": last.decided_at or last.updated_at,
                **_why(last if last.lost_reason else request),
            }
        ]
    if request.status == "closed":
        return [{**card, "stage": "lost", "since": request.updated_at, **_why(request)}]
    return [{**card, "stage": "talking", "since": request.created_at}]


async def board(session: AsyncSession, now: datetime) -> dict[str, Any]:
    recent = now - timedelta(days=RECENT_DAYS)
    wanted_quotes = or_(
        Quote.status.in_(("draft", "sent")),
        and_(Quote.status.in_(("accepted", "declined")), Quote.decided_at >= recent),
        and_(Quote.status == "withdrawn", Quote.lost_reason != "", Quote.updated_at >= recent),
    )
    with_quotes = select(Quote.quote_request_id).where(
        wanted_quotes, Quote.quote_request_id.is_not(None)
    )
    ticket_open = Ticket.status.in_(("new", "waiting_on_us", "waiting_on_customer"))
    requests = (
        await session.execute(
            select(QuoteRequest, func.coalesce(ticket_open, False))
            .outerjoin(Ticket, Ticket.id == QuoteRequest.ticket_id)
            .where(
                or_(
                    QuoteRequest.status != "closed",
                    QuoteRequest.updated_at >= recent,
                    ticket_open,
                    QuoteRequest.id.in_(with_quotes),
                )
            )
            .order_by(QuoteRequest.id.desc())
            .limit(MAX_ROWS)
        )
    ).all()
    ids = [request.id for request, _ in requests]
    # Every quote of those requests, however old: they decide the stage.
    rows = (
        await session.execute(
            select(Quote, Department.name)
            .join(Department, Department.id == Quote.department_id)
            .where(or_(wanted_quotes, Quote.quote_request_id.in_(ids)))
            .order_by(Quote.id.desc())
            .limit(MAX_ROWS)
        )
    ).all()
    by_request: dict[int, list[tuple[Quote, str]]] = defaultdict(list)
    cards: list[dict[str, Any]] = []
    for quote, name in rows:
        if quote.quote_request_id in ids:
            by_request[quote.quote_request_id].append((quote, name))
        elif (alone := lone_quote(quote, name)) is not None:
            cards.append(alone)
    for request, is_open in requests:
        cards.extend(sale_cards(request, by_request[request.id], bool(is_open)))

    due: dict[tuple[str, int], date] = {}
    follow_ups = await session.execute(
        select(FollowUp.quote_request_id, FollowUp.quote_id, func.min(FollowUp.due_on))
        .where(FollowUp.done_at.is_(None))
        .group_by(FollowUp.quote_request_id, FollowUp.quote_id)
    )
    for request_id, quote_id, day in follow_ups:
        if request_id is not None:
            due[("quote_request_id", request_id)] = day
        elif quote_id is not None:
            due[("quote_id", quote_id)] = day
    for card in cards:
        card["next"] = min((due[key] for key in card.pop("keys") if key in due), default=None)
        card["late"] = card["next"] is not None and is_late(card["next"], now)
        expires = card.pop("expires", None)
        card["expired"] = expires is not None and expires < now.date()
        card["days"] = max(0, (now - card["since"]).days)

    stages = []
    for key, name in OPEN_STAGES:
        found = [card for card in cards if card["stage"] == key]
        # What waits on you, then what is due soonest, then the oldest.
        found.sort(
            key=lambda c: (
                not c.get("waiting"),
                c["next"] is None,
                c["next"] or date.max,
                c["since"],
            )
        )
        stages.append({"key": key, "name": name, "cards": found, "cents": _total(found)})
    finished = {}
    for key in ("won", "lost"):
        found = [c for c in cards if c["stage"] == key and c["since"] >= recent]
        found.sort(key=lambda c: c["since"], reverse=True)
        finished[key] = {"cards": found, "cents": _total(found)}
    reasons = Counter(c["reason"] or "Not recorded" for c in finished["lost"]["cards"])
    return {
        "stages": stages,
        **finished,
        "days": RECENT_DAYS,
        "reasons": sorted(reasons.items(), key=lambda pair: (-pair[1], pair[0])),
    }


def _total(cards: list[dict[str, Any]]) -> int:
    return sum(card["cents"] or 0 for card in cards)
