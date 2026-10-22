from typing import Any

from pydantic import BaseModel, Field


class SkillSummary(BaseModel):
    id: str
    name: str
    description: str
    tags: list[str] = Field(default_factory=list)


class AgentResponse(BaseModel):
    id: str
    name: str
    description: str
    url: str
    version: str = "1.0.0"
    skills: list[SkillSummary] = Field(default_factory=list)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    card: dict[str, Any] = Field(default_factory=dict)


class AgentRegistrationRequest(BaseModel):
    """Optional wrapper for agent registration request carrying an A2A Agent Card."""

    card: dict[str, Any] | None = None


class AgentRegistrationResponse(BaseModel):
    status: str
    message: str
    agent: AgentResponse


class AgentListResponse(BaseModel):
    agents: list[AgentResponse]
    count: int


# ---------------------------------------------------------------------------
# Phase 3: Task delegation schemas
# ---------------------------------------------------------------------------


class DelegateRequest(BaseModel):
    """Request sent by a caller to the orchestrator to delegate a travel task.

    The orchestrator resolves `capability` against its agent registry, selects
    the appropriate specialist, forwards the request, and returns the result.
    """

    destination: str = Field(
        ...,
        min_length=1,
        description="Travel destination (city or region name).",
    )
    start_date: str = Field(
        ...,
        min_length=1,
        description="Departure / check-in date in ISO 8601 format (YYYY-MM-DD).",
    )
    end_date: str = Field(
        ...,
        min_length=1,
        description="Return / check-out date in ISO 8601 format (YYYY-MM-DD).",
    )
    capability: str = Field(
        ...,
        min_length=1,
        description=(
            "Skill identifier to invoke, e.g. 'accommodation-search' "
            "or 'weather-lookup'."
        ),
    )
    summary: str | None = Field(
        default=None,
        description="Event summary (required for calendar-scheduling).",
    )
    location: str | None = Field(
        default=None,
        description="Event location.",
    )
    description: str | None = Field(
        default=None,
        description="Event description or notes.",
    )


class DelegateResponse(BaseModel):
    """Structured response returned by the orchestrator after delegation."""

    capability: str
    agent_id: str
    result: str
    task_state: str
