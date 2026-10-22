from typing import Any

from a2a.server.request_handlers.response_helpers import agent_card_to_dict
from a2a.server.routes.fastapi_routes import add_a2a_routes_to_fastapi
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel

from agents.weather_agent.agent import (
    build_weather_request_handler,
    create_weather_agent_card,
    register_weather_agent,
)
from orchestrator.config import settings


class HealthResponse(BaseModel):
    status: str
    service: str


app = FastAPI(
    title="Travel Planner AI - Weather Agent",
    description="Weather Agent service providing weather information discovery",
    version="0.2.0",
)


@app.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Health Check",
    description="Returns the operational status of the Weather Agent service.",
)
async def health_check() -> HealthResponse:
    return HealthResponse(status="healthy", service="weather-agent")


@app.get(
    AGENT_CARD_WELL_KNOWN_PATH,
    summary="A2A Agent Card",
    description="Returns the public A2A Agent Card for the Weather Agent.",
)
async def get_agent_card() -> dict[str, Any]:
    card = create_weather_agent_card(agent_url=settings.weather_agent_url)
    return agent_card_to_dict(card)


@app.post(
    "/register",
    summary="Trigger Orchestrator Registration",
    description="Registers the Weather Agent Card with the Orchestrator service.",
)
async def trigger_registration() -> dict[str, Any]:
    result = await register_weather_agent(
        orchestrator_url=settings.orchestrator_url,
        agent_url=settings.weather_agent_url,
    )
    if not result.get("success"):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=result,
        )
    return result


# Mount A2A JSON-RPC routes so the SDK client can reach this agent.
# The handler is built once and shared across all requests.
_handler = build_weather_request_handler()
add_a2a_routes_to_fastapi(
    app,
    jsonrpc_routes=create_jsonrpc_routes(_handler, rpc_url="/"),
)
