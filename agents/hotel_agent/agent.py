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

from agents.hotel_agent.mcp_client import AirbnbMCPClient
from orchestrator.config import settings


def create_hotel_agent_card(agent_url: str | None = None) -> AgentCard:
    """Build the official A2A AgentCard for the Hotel Agent."""
    url = agent_url or settings.hotel_agent_url
    return AgentCard(
        name="hotel-agent",
        description=(
            "Specialist agent that checks accommodation availability "
            "for destinations and travel dates."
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
                id="accommodation-search",
                name="Accommodation Search",
                description=(
                    "Searches for lodging and hotel availability for requested "
                    "destinations and dates."
                ),
                tags=["hotel", "accommodation", "lodging"],
            )
        ],
    )


class HotelAgentExecutor(AgentExecutor):
    """Agent executor that integrates with the Airbnb MCP server.

    It validates the request, calls the MCP client for real listings,
    and formats the response with a synthetic-data disclaimer.
    """

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        from datetime import datetime

        from agents.hotel_agent.mcp_client import AirbnbMCPError

        logger = logging.getLogger(__name__)
        updater = TaskUpdater(
            event_queue,
            task_id=context.task_id or "",
            context_id=context.context_id or "",
        )

        user_input = context.get_user_input()

        try:
            # 1. Parse and validate input
            try:
                params = json.loads(user_input)
            except json.JSONDecodeError:
                raise ValueError(f"Invalid JSON input: {user_input}")

            destination = params.get("destination")
            start_date = params.get("start_date")
            end_date = params.get("end_date")
            guests = params.get("guests", 2)  # Default to 2 adults

            if not all([destination, start_date, end_date]):
                raise ValueError(
                    "Missing required fields: destination, "
                    "start_date, and end_date are required."
                )

            # Basic date validation
            try:
                d1 = datetime.strptime(start_date, "%Y-%m-%d")
                d2 = datetime.strptime(end_date, "%Y-%m-%d")
            except ValueError:
                raise ValueError("Dates must be in YYYY-MM-DD format.")

            if d2 <= d1:
                raise ValueError("Check-out date must be after check-in date.")

            # 2. Call MCP Client
            async with AirbnbMCPClient() as client:
                listings = await client.search_accommodations(
                    location=destination,
                    checkin=start_date,
                    checkout=end_date,
                    adults=guests,
                )

            # 3. Format Response
            if not listings:
                response_text = (
                    f"No accommodations found in {destination} "
                    f"for the dates {start_date} to {end_date}."
                )

            else:
                # Build a readable list of listings
                listing_lines = []
                for i, item in enumerate(listings, 1):
                    name = item.get("name", "Unknown Listing")
                    url = item.get("url", "No URL provided")
                    raw_price = item.get("price", "Price not available")
                    if isinstance(raw_price, dict):
                        amt = (
                            raw_price.get("discountedPrice")
                            or raw_price.get("originalPrice")
                            or ""
                        )
                        qualifier = raw_price.get("qualifier", "")
                        price = f"{amt} {qualifier}".strip() or str(raw_price)
                    else:
                        price = str(raw_price)
                    listing_lines.append(f"{i}. {name} - {price} | URL: {url}")

                listings_summary = "\n".join(listing_lines)
                response_text = (
                    f"Found {len(listings)} accommodations in {destination} "
                    f"from {start_date} to {end_date} (Guests: {guests}):\n\n"
                    f"{listings_summary}\n\n"
                    f"[DATA SOURCE: Live results from HasData Airbnb MCP. "
                    f"Prices and availability are subject to provider freshness.]"
                )

            await updater.add_artifact(
                parts=[Part(text=response_text)],
                name="accommodation-result",
            )
            await updater.complete()

        except (ValueError, AirbnbMCPError) as e:
            # Convert errors into controlled A2A task failures
            await updater.add_artifact(
                parts=[Part(text=str(e))],
                name="error",
            )
            await updater.failed()
        except Exception as e:
            logger.exception("Unexpected error in HotelAgentExecutor")
            await updater.add_artifact(
                parts=[Part(text=f"Internal error: {str(e)}")],
                name="error",
            )
            await updater.failed()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(
            event_queue,
            task_id=context.task_id or "",
            context_id=context.context_id or "",
        )
        await updater.cancel()


def build_hotel_request_handler() -> DefaultRequestHandler:
    """Construct the DefaultRequestHandler wired to HotelAgentExecutor."""
    card = create_hotel_agent_card()
    return DefaultRequestHandler(
        agent_executor=HotelAgentExecutor(),
        task_store=InMemoryTaskStore(),
        agent_card=card,
    )


async def register_hotel_agent(
    orchestrator_url: str | None = None,
    agent_url: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Register the Hotel Agent with the orchestrator's agent registry."""
    orch_url = (orchestrator_url or settings.orchestrator_url).rstrip("/")
    reg_endpoint = f"{orch_url}/agents/register"

    card = create_hotel_agent_card(agent_url=agent_url)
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
            "message": "Hotel agent successfully registered with orchestrator",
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
