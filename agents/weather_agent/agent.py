import json
import re
from datetime import datetime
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

from agents.weather_agent.mcp_client import WeatherMCPClient, WeatherMCPClientError
from orchestrator.config import settings


def _parse_weather_request(user_text: str) -> tuple[str, str, str]:
    """Parse destination, start_date, and end_date from incoming request text."""
    if not user_text:
        return "Unknown Destination", "", ""

    stripped = user_text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            payload = json.loads(stripped)
            if isinstance(payload, dict):
                return (
                    str(payload.get("destination", "Unknown Destination")),
                    str(payload.get("start_date", "")),
                    str(payload.get("end_date", "")),
                )
        except Exception:
            pass

    dest_match = re.search(r"destination=(?:'([^']*)'|\"([^\"]*)\"|\S+)", user_text)
    destination = (
        (dest_match.group(1) or dest_match.group(2) or dest_match.group(3))
        if dest_match
        else "Unknown Destination"
    )

    start_match = re.search(r"start_date=(?:'([^']*)'|\"([^\"]*)\"|\S+)", user_text)
    start_date = (
        (start_match.group(1) or start_match.group(2) or start_match.group(3))
        if start_match
        else ""
    )

    end_match = re.search(r"end_date=(?:'([^']*)'|\"([^\"]*)\"|\S+)", user_text)
    end_date = (
        (end_match.group(1) or end_match.group(2) or end_match.group(3))
        if end_match
        else ""
    )

    return destination, start_date, end_date


def create_weather_agent_card(agent_url: str | None = None) -> AgentCard:
    """Build the official A2A AgentCard for the Weather Agent."""
    url = agent_url or settings.weather_agent_url
    return AgentCard(
        name="weather-agent",
        description=(
            "Specialist agent that retrieves destination weather forecasts "
            "and conditions for requested travel dates."
        ),
        version="0.2.0",
        supported_interfaces=[
            AgentInterface(
                # JSONRPC is the SDK default; HTTP+JSON requires explicit opt-in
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
                id="weather-lookup",
                name="Destination Weather Lookup",
                description=(
                    "Retrieves destination weather forecasts and conditions "
                    "for requested travel dates."
                ),
                tags=["weather", "forecast", "climate"],
            )
        ],
    )


class WeatherAgentExecutor(AgentExecutor):
    """Agent executor that retrieves weather records from the MCP server.

    This executor replaces the mock response with actual data read from the
    Weather MCP Resource.
    """

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(
            event_queue,
            task_id=context.task_id or "",
            context_id=context.context_id or "",
        )
        user_text = context.get_user_input()
        destination, start_date, end_date = _parse_weather_request(user_text)

        # 1. Validate input
        if not destination or destination == "Unknown Destination":
            await updater.add_artifact(
                parts=[Part(text="Error: Destination is required.")],
                name="weather-result",
            )
            await updater.complete()
            return

        if not start_date or not end_date:
            await updater.add_artifact(
                parts=[Part(text="Error: Both start_date and end_date are required.")],
                name="weather-result",
            )
            await updater.complete()
            return

        try:
            datetime.strptime(start_date, "%Y-%m-%d")
            datetime.strptime(end_date, "%Y-%m-%d")
        except ValueError:
            await updater.add_artifact(
                parts=[Part(text="Error: Dates must be in YYYY-MM-DD format.")],
                name="weather-result",
            )
            await updater.complete()
            return

        if start_date > end_date:
            await updater.add_artifact(
                parts=[Part(text="Error: start_date cannot be after end_date.")],
                name="weather-result",
            )
            await updater.complete()
            return

        # 2. Retrieve data via MCP Client
        try:
            mcp_client = WeatherMCPClient()
            records = await mcp_client.get_filtered_weather(
                destination, start_date, end_date
            )
        except WeatherMCPClientError as exc:
            await updater.add_artifact(
                parts=[Part(text=f"Weather service error: {exc}")],
                name="weather-result",
            )
            # Mark task as failed
            await updater.complete()
            return

        # 3. Handle results
        if not records:
            # Check if destination exists at all in the dataset
            all_data = await mcp_client.get_weather_records()
            valid_dests = {r["destination"] for r in all_data}

            if destination not in valid_dests:
                error_msg = f"Error: Destination '{destination}' is not supported."
            else:
                error_msg = (
                    f"No weather records found for {destination} "
                    f"between {start_date} and {end_date}."
                )

            await updater.add_artifact(
                parts=[Part(text=error_msg)],
                name="weather-result",
            )
            await updater.complete()
            return

        # 4. Format successful response
        # Dataset coverage: 2026-11-01 to 2026-11-30
        coverage_start = "2026-11-01"
        coverage_end = "2026-11-30"

        # Check if requested range is fully covered
        is_fully_covered = start_date >= coverage_start and end_date <= coverage_end
        coverage_note = ""
        if not is_fully_covered:
            coverage_note = (
                f"\n\nNote: The requested range ({start_date} to {end_date}) "
                f"extends outside the supported coverage "
                f"({coverage_start} to {coverage_end}). "
                f"Only matching records within the supported range are shown."
            )

        response_lines = [
            f"Weather records for {destination} from {start_date} to {end_date}:",
            "",
        ]

        for r in records:
            line = (
                f"- {r['date']}: {r['max_temp_c']}C / {r['min_temp_c']}C, "
                f"{r['humidity_percent']}% humidity, {r['description']}"
            )
            response_lines.append(line)

        response_lines.append("")
        response_lines.append(
            "[DATA SOURCE: Synthetic demonstration data. Not real-world forecasts.]"
        )
        if coverage_note:
            response_lines.append(coverage_note)

        final_text = "\n".join(response_lines)

        await updater.add_artifact(
            parts=[Part(text=final_text)],
            name="weather-result",
        )
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(
            event_queue,
            task_id=context.task_id or "",
            context_id=context.context_id or "",
        )
        await updater.cancel()


def build_weather_request_handler() -> DefaultRequestHandler:
    """Construct the DefaultRequestHandler wired to WeatherAgentExecutor."""
    card = create_weather_agent_card()
    return DefaultRequestHandler(
        agent_executor=WeatherAgentExecutor(),
        task_store=InMemoryTaskStore(),
        agent_card=card,
    )


async def register_weather_agent(
    orchestrator_url: str | None = None,
    agent_url: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Register the Weather Agent with the orchestrator's agent registry."""
    orch_url = (orchestrator_url or settings.orchestrator_url).rstrip("/")
    reg_endpoint = f"{orch_url}/agents/register"

    card = create_weather_agent_card(agent_url=agent_url)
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
            "message": "Weather agent successfully registered with orchestrator",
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
