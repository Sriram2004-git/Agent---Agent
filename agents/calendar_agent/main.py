from typing import Any

from a2a.server.request_handlers.response_helpers import agent_card_to_dict
from a2a.server.routes.fastapi_routes import add_a2a_routes_to_fastapi
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel

from agents.calendar_agent.agent import (
    build_calendar_request_handler,
    create_calendar_agent_card,
    register_calendar_agent,
)
from orchestrator.config import settings


class HealthResponse(BaseModel):
    status: str
    service: str


app = FastAPI(
    title="Travel Planner AI - Calendar Agent",
    description="Calendar Agent service providing Google Calendar event scheduling",
    version="0.1.0",
)


@app.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Health Check",
    description="Returns the operational status of the Calendar Agent service.",
)
async def health_check() -> HealthResponse:
    return HealthResponse(status="healthy", service="calendar-agent")


@app.get(
    AGENT_CARD_WELL_KNOWN_PATH,
    summary="A2A Agent Card",
    description="Returns the public A2A Agent Card for the Calendar Agent.",
)
async def get_agent_card() -> dict[str, Any]:
    card = create_calendar_agent_card(agent_url=settings.calendar_agent_url)
    return agent_card_to_dict(card)


@app.post(
    "/register",
    summary="Trigger Orchestrator Registration",
    description="Registers the Calendar Agent Card with the Orchestrator service.",
)
async def trigger_registration() -> dict[str, Any]:
    result = await register_calendar_agent(
        orchestrator_url=settings.orchestrator_url,
        agent_url=settings.calendar_agent_url,
    )
    if not result.get("success"):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=result,
        )
    return result


# Mount A2A JSON-RPC routes so the SDK client can reach this agent.
# The handler is built once and shared across all requests.
_handler = build_calendar_request_handler()
add_a2a_routes_to_fastapi(
    app,
    jsonrpc_routes=create_jsonrpc_routes(_handler, rpc_url="/"),
)
