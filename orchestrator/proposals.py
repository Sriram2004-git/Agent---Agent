"""Orchestrator Calendar Proposal Store and Safety Gating.

Design and Safety Contract
--------------------------
1. Two-Stage Event Scheduling:
   - Stage 1 (Proposal): Prepares an uncreated calendar event draft from validated
     dates, destinations, and suggestions. Explicitly marks accommodation as
     unconfirmed suggestions unless verified by a trusted booking source.
     Does NOT invoke the Calendar Agent or external Google Calendar APIs.
   - Stage 2 (Confirmation): Requires explicit human confirmation (confirmed=true).
     Validates proposal freshness, integrity (tamper detection), and atomically
     transitions the proposal state to prevent concurrent or duplicate creations.
     Delegates exclusively through the Orchestrator A2A registry and dispatcher.

2. State Management & Concurrency:
   - Proposals are stored in-memory using cryptographically unpredictable IDs
     generated with ``secrets.token_urlsafe``.
   - Stale proposals expire automatically after a configurable TTL
     (default: 900 seconds / 15 minutes).
   - Atomic state transitions (proposed -> in_progress -> confirmed) protected
     by asynchronous locks prevent race conditions and duplicate event submissions.

3. Concurrency Model, State Lifecycle & Distributed Limitations:
   - Single-Process Scope: The proposal store is currently an in-memory dictionary
     protected by an asyncio.Lock. It coordinates concurrent requests within a
     single Python process.
   - Process Restart & Worker Limitations: In-memory state does not survive service
     restarts, process crashes, or coordinate across multiple Uvicorn workers
     (--workers > 1) or horizontal replicas.
   - Future Distributed Architecture Recommendation: For production deployments
     running multiple workers or instances, proposals should be persisted in a
     centralized store (e.g., Redis with Redlock distributed locking or a SQL
     database utilizing ACID transactions and 'SELECT FOR UPDATE' row-level locks).
   - No Exactly-Once Guarantee: Exactly-once creation across distributed networks is
     not guaranteed because the Google Calendar API does not natively support client
     idempotency keys for event insertion. In timeout scenarios (HTTP 504), the
     event may have been created despite the response being dropped. To prevent
     duplicate creation, timed-out proposals are locked into 'timed_out' state and
     cannot be blindly retried.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import re
import secrets
from dataclasses import dataclass, field

from orchestrator.config import settings
from orchestrator.schemas import CalendarDraft, CalendarProposeRequest

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Date validation helpers                                                      #
# --------------------------------------------------------------------------- #


def validate_iso_date(date_str: str, field_name: str) -> datetime.date:
    """Validate that a date string matches strict ISO 8601 (YYYY-MM-DD).

    Raises:
        ValueError: If the string is malformed or represents an invalid date.
    """
    if not isinstance(date_str, str) or not date_str.strip():
        raise ValueError(f"Field '{field_name}' must be a non-empty ISO date string.")

    stripped = date_str.strip()
    # Reject non-standard lengths or date-time strings
    if len(stripped) != 10 or stripped.count("-") != 2:
        raise ValueError(
            f"Field '{field_name}' must be formatted as YYYY-MM-DD (got: {stripped!r})."
        )

    try:
        return datetime.date.fromisoformat(stripped)
    except ValueError as exc:
        raise ValueError(
            f"Field '{field_name}' contains an invalid date ({stripped}): {exc}"
        ) from exc


# --------------------------------------------------------------------------- #
# Draft construction & parsing                                                 #
# --------------------------------------------------------------------------- #


def build_proposal_draft(req: CalendarProposeRequest) -> CalendarDraft:
    """Construct and validate a CalendarDraft from a proposal request.

    Enforces all safety rules:
    - Never invents unprovided dates, times, or bookings.
    - Labels hotel listings as search suggestions unless explicitly confirmed.
    - Defaults to all-day events.
    """
    start_dt = validate_iso_date(req.start_date, "start_date")
    end_dt = validate_iso_date(req.end_date, "end_date")

    if end_dt < start_dt:
        raise ValueError(
            f"end_date ({req.end_date}) must be greater than or equal to "
            f"start_date ({req.start_date})."
        )

    # Resolve summary
    summary = ""
    if req.summary and req.summary.strip():
        summary = req.summary.strip()
    elif req.destination and req.destination.strip():
        summary = f"Trip to {req.destination.strip()}"
    else:
        raise ValueError(
            "Either 'summary' or 'destination' must be provided to form an event title."
        )

    # Resolve location
    location: str | None = None
    if req.location and req.location.strip():
        location = req.location.strip()
    elif req.destination and req.destination.strip():
        location = req.destination.strip()

    # Build description and annotate unconfirmed hotel suggestions
    desc_sections: list[str] = []

    if req.description and req.description.strip():
        desc_sections.append(req.description.strip())

    if req.hotel_suggestions:
        cleaned_suggestions = [
            s.strip() for s in req.hotel_suggestions if s and s.strip()
        ]
        if cleaned_suggestions:
            if req.hotel_booking_confirmed:
                lines = ["Accommodation (Confirmed):"]
                lines.extend(f"- {s}" for s in cleaned_suggestions)
                desc_sections.append("\n".join(lines))
            else:
                lines = [
                    "Accommodation (Suggestions - Not Booked):",
                    *(f"- {s}" for s in cleaned_suggestions),
                    "",
                    (
                        "Notice: Accommodation details are suggestions from search "
                        "results, not confirmed bookings."
                    ),
                ]
                desc_sections.append("\n".join(lines))

    if req.itinerary and req.itinerary.strip():
        desc_sections.append(f"Trip Itinerary Notes:\n{req.itinerary.strip()}")

    description = "\n\n".join(desc_sections) if desc_sections else None

    return CalendarDraft(
        summary=summary,
        start_date=req.start_date.strip(),
        end_date=req.end_date.strip(),
        location=location,
        description=description,
        is_all_day=True,
    )


class AmbiguousCalendarResultError(ValueError):
    """Raised when the specialist agent result is missing verified event evidence."""


def parse_calendar_result(text: str) -> tuple[str, str | None]:
    """Extract and strictly validate (event_id, event_url) from the agent result.

    Never invents event IDs, URLs, or success states. Fails safely if the
    event result is missing, incomplete, or ambiguous.

    Returns:
        tuple[str, str | None]: Verified event_id and optional event_url.

    Raises:
        AmbiguousCalendarResultError: If text is empty, malformed, or missing
            a verified event ID from Google Calendar.
    """
    if not text or not text.strip():
        raise AmbiguousCalendarResultError(
            "Calendar agent returned an empty response; no event ID present."
        )

    stripped = text.strip()

    # 1. Structured JSON representation support
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            data = json.loads(stripped)
            if isinstance(data, dict):
                raw_id = data.get("event_id") or data.get("id")
                if (
                    raw_id
                    and str(raw_id).strip()
                    and str(raw_id).strip().lower() != "none"
                ):
                    event_id = str(raw_id).strip()
                    raw_link = (
                        data.get("html_link")
                        or data.get("event_url")
                        or data.get("url")
                    )
                    event_url = (
                        str(raw_link).strip()
                        if (raw_link and str(raw_link).strip().lower() != "none")
                        else None
                    )
                    return event_id, event_url
                raise AmbiguousCalendarResultError(
                    "Calendar agent JSON response missing verified event ID."
                )
        except json.JSONDecodeError:
            pass

    # 2. Strict text parsing: must explicitly contain Event ID
    id_match = re.search(r"^Event ID:\s*(\S+)", text, re.MULTILINE)
    if (
        not id_match
        or not id_match.group(1).strip()
        or id_match.group(1).strip().lower() == "none"
    ):
        raise AmbiguousCalendarResultError(
            "Calendar agent response does not contain a verified Event ID."
        )

    event_id = id_match.group(1).strip()

    event_url = None
    link_match = re.search(r"^Link:\s*(\S+)", text, re.MULTILINE)
    if link_match:
        val = link_match.group(1).strip()
        if val and val.lower() != "none":
            event_url = val

    return event_id, event_url


# --------------------------------------------------------------------------- #
# Proposal Record & Store                                                      #
# --------------------------------------------------------------------------- #


@dataclass
class ProposalRecord:
    """Server-held proposal record with lifecycle state and concurrency lock."""

    proposal_id: str
    draft: CalendarDraft
    status: str  # "proposed" | "in_progress" | "confirmed" | "failed" | "timed_out"
    created_at: datetime.datetime
    expires_at: datetime.datetime
    confirmed_at: datetime.datetime | None = None
    event_id: str | None = None
    event_url: str | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def is_expired(self, now: datetime.datetime | None = None) -> bool:
        """Check if proposal has exceeded its TTL."""
        current = now or datetime.datetime.now(datetime.timezone.utc)
        return current > self.expires_at


class ProposalStore:
    """In-memory proposal store managing drafts, TTLs, and concurrency."""

    def __init__(self, ttl_seconds: int | None = None) -> None:
        self.ttl_seconds = (
            ttl_seconds
            if ttl_seconds is not None
            else settings.calendar_proposal_ttl_seconds
        )
        self._proposals: dict[str, ProposalRecord] = {}
        self._store_lock = asyncio.Lock()

    async def create(self, draft: CalendarDraft) -> ProposalRecord:
        """Create and store a new proposal record with an unpredictable ID."""
        proposal_id = f"prop_{secrets.token_urlsafe(18)}"
        now = datetime.datetime.now(datetime.timezone.utc)
        expires_at = now + datetime.timedelta(seconds=self.ttl_seconds)

        record = ProposalRecord(
            proposal_id=proposal_id,
            draft=draft,
            status="proposed",
            created_at=now,
            expires_at=expires_at,
        )

        async with self._store_lock:
            self._proposals[proposal_id] = record

        return record

    async def get(self, proposal_id: str) -> ProposalRecord | None:
        """Retrieve a proposal record by ID."""
        async with self._store_lock:
            return self._proposals.get(proposal_id)

    @staticmethod
    def validate_draft_match(stored: CalendarDraft, supplied: CalendarDraft) -> bool:
        """Verify that a client-supplied draft matches the stored proposal draft.

        Detects client tampering with summary, dates, location, or notes.
        """
        return (
            stored.summary == supplied.summary
            and stored.start_date == supplied.start_date
            and stored.end_date == supplied.end_date
            and (stored.location or "") == (supplied.location or "")
            and (stored.description or "") == (supplied.description or "")
            and stored.is_all_day == supplied.is_all_day
        )

    def clear(self) -> None:
        """Reset the proposal store (primarily for unit tests)."""
        self._proposals.clear()


# Global application proposal store
proposal_store = ProposalStore()
