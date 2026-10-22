"""Google Calendar Specialist Agent — A2A executor and registration.

Scope
-----
This agent is narrowly scoped to **explicit calendar scheduling only**.  It
must not create events autonomously as a side-effect of receiving hotel-search
or itinerary-planning results.  Event creation requires all mandatory fields
(``summary``, ``start_date``, ``end_date``) to be present in the incoming
request.  Confirmation and orchestrator-level gating will be added in Phase 8.3.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events.event_queue import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.request_handlers.response_helpers import agent_card_to_dict
from a2a.server.tasks.inmemory_task_store import InMemoryTaskStore
from a2a.server.tasks.task_updater import TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    Part,
)

from agents.calendar_agent.mcp_client import (
    CalendarMCPClientError,
    CalendarMCPConnectionError,
    CalendarMCPToolError,
)
from orchestrator.config import settings

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Agent Card                                                                   #
# --------------------------------------------------------------------------- #


def create_calendar_agent_card(agent_url: str | None = None) -> AgentCard:
    """Build the official A2A AgentCard for the Calendar Agent."""
    url = agent_url or settings.calendar_agent_url
    return AgentCard(
        name="calendar-agent",
        description=(
            "Specialist agent that creates all-day travel events in Google Calendar "
            "from explicitly confirmed scheduling requests."
        ),
        version="0.1.0",
        supported_interfaces=[
            AgentInterface(
                url=url,
                protocol_binding="JSONRPC",
                protocol_version="1.0",
            )
        ],
        capabilities=AgentCapabilities(
            streaming=False,
            push_notifications=False,
        ),
        default_input_modes=["text"],
        default_output_modes=["text"],
        skills=[
            AgentSkill(
                id="calendar-scheduling",
                name="Calendar Event Scheduling",
                description=(
                    "Creates an all-day Google Calendar event for a confirmed travel "
                    "itinerary, given a summary, inclusive start and end dates, and "
                    "optional location or notes."
                ),
                tags=["calendar", "scheduling", "google-calendar", "event"],
            )
        ],
    )


# --------------------------------------------------------------------------- #
# Input parsing                                                                #
# --------------------------------------------------------------------------- #

_REQUIRED_FIELDS = ("summary", "start_date", "end_date")

# Fields that belong to hotel-search or itinerary-planning requests but are NOT
# valid calendar-scheduling fields.  Receiving only these fields — without the
# mandatory scheduling fields — indicates the request was mis-routed.
_HOTEL_SEARCH_FIELDS = frozenset(
    {"destination", "checkin", "checkout", "guests", "listings"}
)


def _parse_calendar_request(user_text: str) -> dict[str, Any]:
    """Parse a JSON scheduling request from the incoming A2A message text.

    Returns a dict with at minimum ``summary``, ``start_date``, ``end_date``.
    Optional keys: ``location``, ``description``, ``calendar_id``.

    Raises:
        ValueError: If the input is not valid JSON, is missing required fields,
            or appears to be a hotel-search/itinerary payload routed by mistake.
    """
    if not user_text or not user_text.strip():
        raise ValueError("Empty request body. Expected a JSON scheduling request.")

    stripped = user_text.strip()
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON input: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("Request must be a JSON object.")

    # Detect mis-routed hotel/itinerary requests
    # (has hotel-only fields but lacks the required scheduling fields)
    has_hotel_fields = bool(_HOTEL_SEARCH_FIELDS & payload.keys())
    has_scheduling_fields = any(f in payload for f in _REQUIRED_FIELDS)

    if has_hotel_fields and not has_scheduling_fields:
        raise ValueError(
            "Request appears to be a hotel-search or itinerary payload, not a "
            "calendar-scheduling request.  The Calendar Agent only accepts explicit "
            "scheduling requests with 'summary', 'start_date', and 'end_date'."
        )

    missing = [f for f in _REQUIRED_FIELDS if not payload.get(f)]
    if missing:
        raise ValueError(
            f"Missing required scheduling fields: {', '.join(missing)}. "
            "A calendar scheduling request must include 'summary', 'start_date', "
            "and 'end_date'."
        )

    return payload


# --------------------------------------------------------------------------- #
# Executor                                                                     #
# --------------------------------------------------------------------------- #


class CalendarAgentExecutor(AgentExecutor):
    """Agent executor that creates Google Calendar events via the MCP client.

    Safety contract
    ---------------
    - Events are created **only** when all mandatory scheduling fields are
      present in the incoming request.
    - The executor does not infer or construct scheduling data from hotel
      search results, listings, or planning outputs.
    - Confirmation gating (Phase 8.3) will be added at the orchestrator level;
      this executor trusts that the caller has performed explicit confirmation.
    """

    def __init__(self, mcp_client=None) -> None:
        """Initialise the executor.

        Args:
            mcp_client: Optional pre-configured CalendarMCPClient instance.
                Used in tests to inject a mock.  If ``None``, a default client
                is constructed on each ``execute`` call.
        """
        self._mcp_client = mcp_client

    def _get_mcp_client(self):
        """Return the MCP client, creating a default one if not injected."""
        if self._mcp_client is not None:
            return self._mcp_client
        from agents.calendar_agent.mcp_client import CalendarMCPClient

        return CalendarMCPClient()

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(
            event_queue,
            task_id=context.task_id or "",
            context_id=context.context_id or "",
        )
        user_text = context.get_user_input()

        # 1. Parse and validate input
        try:
            params = _parse_calendar_request(user_text)
        except ValueError as exc:
            await updater.add_artifact(
                parts=[Part(text=f"Error: {exc}")],
                name="calendar-result",
            )
            await updater.failed()
            return

        summary = params["summary"]
        start_date = params["start_date"]
        end_date = params["end_date"]
        location = params.get("location")
        description = params.get("description")
        calendar_id = params.get("calendar_id", "primary")

        # 2. Invoke MCP tool
        try:
            client = self._get_mcp_client()
            result = await client.create_event(
                summary=summary,
                start_date=start_date,
                end_date=end_date,
                location=location,
                description=description,
                calendar_id=calendar_id,
            )
        except CalendarMCPConnectionError as exc:
            logger.error(
                "CalendarAgent: MCP connection failure: %s",
                type(exc).__name__,
            )
            await updater.add_artifact(
                parts=[
                    Part(
                        text=(
                            "Calendar service unavailable: cannot connect to"
                            f" the Calendar MCP server. ({type(exc).__name__})"
                        )
                    )
                ],
                name="calendar-result",
            )
            await updater.failed()
            return
        except CalendarMCPToolError as exc:
            # exc message is already sanitized by the MCP client
            await updater.add_artifact(
                parts=[Part(text=f"Calendar scheduling error: {exc}")],
                name="calendar-result",
            )
            await updater.failed()
            return
        except CalendarMCPClientError as exc:
            logger.error(
                "CalendarAgent: unexpected MCP client error: %s",
                type(exc).__name__,
            )
            await updater.add_artifact(
                parts=[
                    Part(text=f"Calendar client error: {type(exc).__name__}: {exc}")
                ],  # noqa: E501
                name="calendar-result",
            )
            await updater.failed()
            return

        # 3. Format successful response — return what the MCP tool provided,
        #    never invent event IDs, URLs, or success states.
        event_id = result.get("event_id", "")
        html_link = result.get("html_link", "")
        resp_start = result.get("start_date", start_date)
        resp_end = result.get("end_date", end_date)
        resp_end_excl = result.get("end_date_exclusive", "")
        _default_notice = (
            "Accommodation details (if present) are search suggestions,"
            " not confirmed bookings."
        )
        booking_notice = result.get("booking_notice", _default_notice)

        lines = [
            "Calendar event created successfully.",
            "",
            f"Event:      {result.get('summary', summary)}",
            f"Event ID:   {event_id}",
            f"Link:       {html_link}",
            f"Start date: {resp_start}",
            f"End date:   {resp_end} (inclusive)",
            f"Google end: {resp_end_excl} (exclusive, +1 day per RFC 5545)",
        ]
        if result.get("location"):
            lines.append(f"Location:   {result['location']}")
        lines.append("")
        lines.append(booking_notice)

        await updater.add_artifact(
            parts=[Part(text="\n".join(lines))],
            name="calendar-result",
        )
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(
            event_queue,
            task_id=context.task_id or "",
            context_id=context.context_id or "",
        )
        await updater.cancel()


# --------------------------------------------------------------------------- #
# Handler factory                                                              #
# --------------------------------------------------------------------------- #


def build_calendar_request_handler() -> DefaultRequestHandler:
    """Construct the DefaultRequestHandler wired to CalendarAgentExecutor."""
    card = create_calendar_agent_card()
    return DefaultRequestHandler(
        agent_executor=CalendarAgentExecutor(),
        task_store=InMemoryTaskStore(),
        agent_card=card,
    )


# --------------------------------------------------------------------------- #
# Orchestrator registration                                                    #
# --------------------------------------------------------------------------- #


async def register_calendar_agent(
    orchestrator_url: str | None = None,
    agent_url: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Register the Calendar Agent with the orchestrator's agent registry."""
    orch_url = (orchestrator_url or settings.orchestrator_url).rstrip("/")
    reg_endpoint = f"{orch_url}/agents/register"

    card = create_calendar_agent_card(agent_url=agent_url)
    card_dict = agent_card_to_dict(card)
    payload = {"card": card_dict}

    async def _send(c: httpx.AsyncClient) -> dict[str, Any]:
        response = await c.post(reg_endpoint, json=payload, timeout=10.0)
        response.raise_for_status()
        return response.json()

    try:
        if client is not None:
            data = await _send(client)
        else:
            async with httpx.AsyncClient() as default_client:
                data = await _send(default_client)
        return {
            "success": True,
            "message": "Calendar agent successfully registered with orchestrator",
            "registration": data,
        }
    except httpx.HTTPStatusError as e:
        error_detail = e.response.text
        try:
            error_detail = e.response.json()
        except Exception:
            pass
        return {
            "success": False,
            "message": (
                f"Orchestrator rejected registration (HTTP {e.response.status_code})"
            ),
            "detail": error_detail,
        }
    except httpx.RequestError as e:
        return {
            "success": False,
            "message": f"Failed to connect to orchestrator at {reg_endpoint}: {e}",
            "detail": str(e),
        }
