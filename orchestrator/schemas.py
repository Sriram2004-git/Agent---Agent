from pydantic import BaseModel, Field


class PlanRequest(BaseModel):
    """Request to generate a comprehensive travel plan.

    The orchestrator uses an LLM to analyze the request, delegate tasks to
    specialist agents, and synthesize a final itinerary.
    """

    destination: str = Field(..., min_length=1)
    start_date: str = Field(..., min_length=1, description="YYYY-MM-DD")
    end_date: str = Field(..., min_length=1, description="YYYY-MM-DD")
    requested_services: list[str] = Field(
        default_factory=list,
        description="Optional list of services (e.g., 'hotel', 'weather').",
    )


class PlanResponse(BaseModel):
    """The final synthesized travel plan."""

    itinerary: str
    task_state: str
    agent_contributions: dict[str, str] = Field(
        default_factory=dict,
        description="Mapping of agent_id to their specific contribution.",
    )


# --------------------------------------------------------------------------- #
# Phase 8.3: Calendar Proposal and Confirmation Schemas                       #
# --------------------------------------------------------------------------- #


class CalendarDraft(BaseModel):
    """Reviewed draft representation of a proposed calendar event."""

    summary: str = Field(..., min_length=1, description="Event title.")
    start_date: str = Field(
        ..., min_length=1, description="Inclusive start date (YYYY-MM-DD)."
    )
    end_date: str = Field(
        ..., min_length=1, description="Inclusive end date (YYYY-MM-DD)."
    )
    location: str | None = Field(default=None, description="Optional event location.")
    description: str | None = Field(
        default=None, description="Optional event description or notes."
    )
    is_all_day: bool = Field(
        default=True,
        description="Whether the event is an all-day event (default True).",
    )


class CalendarProposeRequest(BaseModel):
    """Request to generate a calendar event proposal draft.

    Does not create any calendar events.
    """

    destination: str | None = Field(
        default=None,
        description=(
            "Travel destination name (used to build summary/location if omitted)."
        ),
    )
    start_date: str = Field(
        ..., min_length=1, description="Inclusive start date (YYYY-MM-DD)."
    )
    end_date: str = Field(
        ..., min_length=1, description="Inclusive end date (YYYY-MM-DD)."
    )
    summary: str | None = Field(
        default=None,
        description="Explicit event summary. If omitted, constructed from destination.",
    )
    location: str | None = Field(default=None, description="Optional event location.")
    description: str | None = Field(
        default=None, description="Optional event description or notes."
    )
    itinerary: str | None = Field(
        default=None,
        description="Optional synthesized itinerary text to include in event notes.",
    )
    hotel_suggestions: list[str] | None = Field(
        default=None,
        description="Optional hotel listings, strictly labeled as suggestions.",
    )
    hotel_booking_confirmed: bool = Field(
        default=False,
        description=(
            "Whether hotel booking is explicitly confirmed by a trusted source."
        ),
    )


class CalendarProposeResponse(BaseModel):
    """Response containing an uncreated proposal draft and unpredictable ID."""

    proposal_id: str = Field(
        ..., description="Cryptographically unpredictable proposal ID."
    )
    status: str = Field(
        default="proposed", description="Current proposal state ('proposed')."
    )
    created_at: str = Field(..., description="ISO 8601 creation timestamp.")
    expires_at: str = Field(..., description="ISO 8601 expiration timestamp.")
    draft: CalendarDraft = Field(..., description="The reviewed calendar event draft.")
    message: str = Field(
        default=(
            "Proposal generated successfully. This event has NOT been created in "
            "Google Calendar yet. Review the draft and submit to "
            "POST /tasks/calendar/confirm with confirmed=true to schedule."
        ),
        description="Human-readable safety notice.",
    )
    is_created: bool = Field(
        default=False,
        description="Safety guarantee flag indicating no event has been created.",
    )


class CalendarConfirmRequest(BaseModel):
    """Request to confirm and execute event creation for a proposed draft."""

    proposal_id: str = Field(
        ...,
        min_length=1,
        description="Unpredictable proposal ID from /tasks/calendar/propose.",
    )
    confirmed: bool = Field(
        ...,
        description="Explicit confirmation flag. Must be strictly True to proceed.",
    )
    draft: CalendarDraft | None = Field(
        default=None,
        description=(
            "Optional reviewed draft. If provided, verified against stored proposal "
            "to detect unauthorized tampering or modifications."
        ),
    )


class CalendarConfirmResponse(BaseModel):
    """Response returned upon successful creation of the Google Calendar event."""

    proposal_id: str
    status: str = "confirmed"
    event_id: str | None = Field(
        default=None, description="Real Google Calendar event ID from MCP."
    )
    event_url: str | None = Field(
        default=None, description="Real Google Calendar HTML link from MCP."
    )
    summary: str
    start_date: str
    end_date: str
    location: str | None = None
    description: str | None = None
    agent_id: str = Field(
        ..., description="ID of the specialist agent that performed creation."
    )
    raw_result: str = Field(
        ..., description="Sanitized result text from the Calendar Agent."
    )
    message: str = "Calendar event created successfully."
