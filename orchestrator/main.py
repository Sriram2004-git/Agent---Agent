import datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, status
from pydantic import BaseModel

from orchestrator.dispatcher import dispatch
from orchestrator.planner import PlanningFlow
from orchestrator.proposals import (
    AmbiguousCalendarResultError,
    build_proposal_draft,
    parse_calendar_result,
    proposal_store,
    validate_iso_date,
)
from orchestrator.registry import RegistryValidationError, registry
from orchestrator.schemas import (
    CalendarConfirmRequest,
    CalendarConfirmResponse,
    CalendarProposeRequest,
    CalendarProposeResponse,
    PlanRequest,
    PlanResponse,
)
from shared.llm_client import GeminiClient
from shared.schemas import (
    AgentListResponse,
    AgentRegistrationResponse,
    AgentResponse,
    DelegateRequest,
    DelegateResponse,
)


class HealthResponse(BaseModel):
    status: str
    service: str


app = FastAPI(
    title="Travel Planner AI - Orchestrator",
    description="Orchestrator service and registry for Travel Planner system",
    version="0.4.0",
)


@app.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Health Check",
    description="Returns the operational status of the orchestrator service.",
)
async def health_check() -> HealthResponse:
    return HealthResponse(status="healthy", service="orchestrator")


@app.post(
    "/agents/register",
    response_model=AgentRegistrationResponse,
    status_code=status.HTTP_200_OK,
    summary="Register Agent",
    description="Accepts an A2A Agent Card and registers or updates the agent.",
)
async def register_agent(payload: dict[str, Any]) -> AgentRegistrationResponse:
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration payload cannot be empty",
        )

    # Support both wrapped {"card": {...}} and direct card dict
    card_data = payload.get("card", payload)
    if not isinstance(card_data, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Agent card must be a JSON object",
        )

    try:
        agent_resp, is_update = registry.register(card_data)
    except RegistryValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": e.message, "details": e.details},
        ) from e

    reg_status = "updated" if is_update else "registered"
    return AgentRegistrationResponse(
        status=reg_status,
        message=f"Agent '{agent_resp.id}' {reg_status} successfully",
        agent=agent_resp,
    )


@app.get(
    "/agents",
    response_model=AgentListResponse,
    status_code=status.HTTP_200_OK,
    summary="List Registered Agents",
    description="Returns all registered agents, optionally filtered by skill.",
)
async def list_agents(
    skill: str | None = Query(
        default=None, description="Filter agents by advertised skill name or tag"
    ),
) -> AgentListResponse:
    agents = registry.list(skill=skill)
    return AgentListResponse(agents=agents, count=len(agents))


@app.get(
    "/agents/{agent_id}",
    response_model=AgentResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Agent Details",
    description="Retrieves a registered agent by identity.",
)
async def get_agent(agent_id: str) -> AgentResponse:
    agent = registry.get(agent_id)
    if not agent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Agent '{agent_id}' not found in registry",
        )
    return agent


@app.post(
    "/tasks/delegate",
    response_model=DelegateResponse,
    status_code=status.HTTP_200_OK,
    summary="Delegate Task to Specialist Agent",
    description=(
        "Accepts a structured travel task, resolves the requested capability "
        "against the agent registry, and forwards the request to the correct "
        "specialist agent via the A2A protocol. Returns the agent's result."
    ),
)
async def delegate_task(req: DelegateRequest) -> DelegateResponse:
    return await dispatch(req, registry)


@app.post(
    "/tasks/plan",
    response_model=PlanResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate Intelligent Travel Plan",
    description=(
        "Analyzes a travel request using Gemini LLM, delegates tasks to "
        "specialist agents, and synthesizes a final itinerary."
    ),
)
async def plan_task(req: PlanRequest) -> PlanResponse:
    # Initialize the planning flow with the registry and LLM client
    planner = PlanningFlow(registry=registry, llm_client=GeminiClient())
    return await planner.plan(req)


# --------------------------------------------------------------------------- #
# Phase 8.3: Calendar Proposal and Confirmation Endpoints                     #
# --------------------------------------------------------------------------- #


@app.post(
    "/tasks/calendar/propose",
    response_model=CalendarProposeResponse,
    status_code=status.HTTP_200_OK,
    summary="Propose Calendar Event",
    description=(
        "Prepares a safe draft for a Google Calendar all-day event without creating "
        "it. Labels hotel suggestions clearly and returns an unpredictable "
        "proposal ID."
    ),
)
async def propose_calendar_event(
    req: CalendarProposeRequest,
) -> CalendarProposeResponse:
    try:
        draft = build_proposal_draft(req)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        ) from e

    proposal = await proposal_store.create(draft)
    return CalendarProposeResponse(
        proposal_id=proposal.proposal_id,
        status=proposal.status,
        created_at=proposal.created_at.isoformat(),
        expires_at=proposal.expires_at.isoformat(),
        draft=draft,
        message=(
            "Proposal generated successfully. This event has NOT been created in "
            "Google Calendar. To schedule the event, call POST /tasks/calendar/confirm "
            "with confirmed=true."
        ),
        is_created=False,
    )


@app.post(
    "/tasks/calendar/confirm",
    response_model=CalendarConfirmResponse,
    status_code=status.HTTP_200_OK,
    summary="Confirm and Create Calendar Event",
    description=(
        "Requires explicit confirmation (confirmed=true). Validates proposal "
        "integrity, prevents duplicate submissions atomically, and delegates "
        "to the Calendar Agent via the A2A protocol."
    ),
)
async def confirm_calendar_event(
    req: CalendarConfirmRequest,
    request: Request,
) -> CalendarConfirmResponse:
    # 1. Explicit confirmation check
    if not req.confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Explicit confirmation is required. Field 'confirmed' must be "
                "set to true."
            ),
        )

    # 2. Look up proposal
    proposal = await proposal_store.get(req.proposal_id)
    if not proposal:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Proposal '{req.proposal_id}' not found.",
        )

    # 3. Check expiration
    if proposal.is_expired():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Proposal '{req.proposal_id}' has expired. "
                "Please create a new proposal."
            ),
        )

    # 4. Check for draft tampering / modification
    if req.draft is not None:
        if not proposal_store.validate_draft_match(proposal.draft, req.draft):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Draft content does not match the stored proposal. "
                    "Proposal modification requires generating a new proposal."
                ),
            )

    # 5. Fast rejection for locked or duplicate proposals
    if proposal.lock.locked() or proposal.status == "in_progress":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Proposal '{req.proposal_id}' is currently being confirmed by "
                "another request."
            ),
        )
    if proposal.status == "confirmed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Proposal '{req.proposal_id}' has already been confirmed.",
        )
    if proposal.status == "timed_out":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Proposal '{req.proposal_id}' previously timed out with uncertain "
                "creation status. Automatic retry is prevented to avoid duplicate "
                "calendar events. Please verify your Google Calendar; if the event "
                "was not created, generate a new proposal."
            ),
        )
    if proposal.status != "proposed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Proposal '{req.proposal_id}' cannot be confirmed in state "
                f"'{proposal.status}'."
            ),
        )

    # 6. Atomic state transition lock
    async with proposal.lock:
        if proposal.status == "confirmed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Proposal '{req.proposal_id}' has already been confirmed.",
            )
        if proposal.status == "timed_out":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Proposal '{req.proposal_id}' previously timed out with uncertain "
                    "creation status. Automatic retry is prevented to avoid duplicate "
                    "calendar events. Please verify your Google Calendar."
                ),
            )
        if proposal.status != "proposed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Proposal '{req.proposal_id}' is currently being confirmed by "
                    "another request."
                ),
            )

        # Mark in-progress
        proposal.status = "in_progress"

        try:
            # 7. Validate fields again before delegation
            draft = proposal.draft
            try:
                validate_iso_date(draft.start_date, "start_date")
                validate_iso_date(draft.end_date, "end_date")
                if not draft.summary or not draft.summary.strip():
                    raise ValueError("Draft summary cannot be empty.")
            except ValueError as e:
                proposal.status = "failed"
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid draft fields: {e}",
                ) from e

            # 8. Delegate only through existing registry/dispatcher
            delegate_req = DelegateRequest(
                destination=draft.location or draft.summary,
                start_date=draft.start_date,
                end_date=draft.end_date,
                capability="calendar-scheduling",
                summary=draft.summary,
                location=draft.location,
                description=draft.description,
            )

            httpx_client = (
                getattr(request.app.state, "httpx_client", None) if request else None
            )

            try:
                delegate_resp = await dispatch(
                    delegate_req, registry, httpx_client=httpx_client
                )
            except HTTPException as exc:
                if exc.status_code == status.HTTP_504_GATEWAY_TIMEOUT:
                    proposal.status = "timed_out"
                else:
                    proposal.status = (
                        "proposed"
                        if exc.status_code
                        in (
                            status.HTTP_503_SERVICE_UNAVAILABLE,
                            status.HTTP_422_UNPROCESSABLE_CONTENT,
                        )
                        else "failed"
                    )
                raise exc
            except Exception as exc:
                proposal.status = "failed"
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Unexpected error delegating to calendar agent: {exc}",
                ) from exc

            # 9. Verify task state
            if delegate_resp.task_state not in ("COMPLETED", "TASK_STATE_COMPLETED"):
                proposal.status = "failed"
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=(
                        f"Calendar Agent reported non-completed task state: "
                        f"{delegate_resp.task_state}"
                    ),
                )

            # 10. Extract & strictly validate real event details from result
            try:
                event_id, event_url = parse_calendar_result(delegate_resp.result)
            except AmbiguousCalendarResultError as exc:
                proposal.status = "failed"
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=(
                        "Calendar Agent returned an ambiguous or incomplete "
                        f"response: {exc}"
                    ),
                ) from exc

            proposal.status = "confirmed"
            proposal.confirmed_at = datetime.datetime.now(datetime.timezone.utc)
            proposal.event_id = event_id
            proposal.event_url = event_url

            return CalendarConfirmResponse(
                proposal_id=proposal.proposal_id,
                status="confirmed",
                event_id=event_id,
                event_url=event_url,
                summary=draft.summary,
                start_date=draft.start_date,
                end_date=draft.end_date,
                location=draft.location,
                description=draft.description,
                agent_id=delegate_resp.agent_id,
                raw_result=delegate_resp.result,
                message="Calendar event created successfully.",
            )

        finally:
            # Guarantee proposal never remains indefinitely in 'in_progress'
            if proposal.status == "in_progress":
                proposal.status = "failed"
