from unittest.mock import MagicMock, patch

import httpx
import pytest
from a2a.client.errors import A2AClientTimeoutError
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events.event_queue import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.request_handlers.response_helpers import agent_card_to_dict
from a2a.server.routes.fastapi_routes import add_a2a_routes_to_fastapi
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.server.tasks.inmemory_task_store import InMemoryTaskStore
from a2a.server.tasks.task_updater import TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    Part,
)
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from agents.hotel_agent.agent import create_hotel_agent_card
from agents.hotel_agent.main import app as hotel_app
from agents.weather_agent.agent import create_weather_agent_card
from agents.weather_agent.main import app as weather_app
from orchestrator.dispatcher import dispatch
from orchestrator.main import app as orchestrator_app
from orchestrator.registry import registry
from shared.schemas import DelegateRequest


@pytest.fixture(autouse=True)
def clean_registry():
    """Ensure in-memory registry is clean before and after each test."""
    registry.clear()
    yield
    registry.clear()


class MultiAppTransport(httpx.AsyncBaseTransport):
    """Routes requests in-memory to appropriate ASGI applications by host:port."""

    def __init__(self, routes: dict[str, FastAPI]):
        self.transports = {k: ASGITransport(app=app) for k, app in routes.items()}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        key = f"{request.url.host}:{request.url.port}"
        transport = self.transports.get(key)
        if not transport:
            raise httpx.ConnectError(f"Connection refused to {key}")
        return await transport.handle_async_request(request)


@pytest.fixture
def multi_transport():
    """Provides a MultiAppTransport wired to hotel and weather FastAPI apps."""
    return MultiAppTransport(
        {
            "127.0.0.1:8001": hotel_app,
            "127.0.0.1:8002": weather_app,
        }
    )


# ==============================================================================
# Task Delegation Routing Tests
# ==============================================================================


@pytest.mark.asyncio
async def test_accommodation_request_routes_to_hotel_agent(multi_transport):
    """A valid accommodation request is routed to Hotel Agent and returns live data."""
    from unittest.mock import AsyncMock, patch

    card = create_hotel_agent_card("http://127.0.0.1:8001")
    registry.register(agent_card_to_dict(card))

    client = httpx.AsyncClient(transport=multi_transport)
    req = DelegateRequest(
        destination="Jaipur",
        start_date="2026-11-01",
        end_date="2026-11-05",
        capability="accommodation-search",
    )

    with patch("agents.hotel_agent.agent.AirbnbMCPClient") as mock_cls:
        mock_inst = AsyncMock()
        mock_cls.return_value = mock_inst
        mock_inst.__aenter__ = AsyncMock(return_value=mock_inst)
        mock_inst.__aexit__ = AsyncMock(return_value=None)
        mock_inst.search_accommodations = AsyncMock(
            return_value=[
                {
                    "name": "Hotel Grand Placeholder",
                    "url": "http://airbnb.com/jaipur",
                    "price": "4500 INR",
                }
            ]
        )

        response = await dispatch(req, registry, httpx_client=client)

    assert response.capability == "accommodation-search"
    assert response.agent_id == "hotel-agent"
    assert response.task_state == "TASK_STATE_COMPLETED"
    assert "Jaipur" in response.result
    assert "Hotel Grand Placeholder" in response.result


@pytest.mark.asyncio
async def test_weather_request_routes_to_weather_agent_delhi(multi_transport):
    """A valid Delhi weather request returns real MCP weather data for Delhi."""
    card = create_weather_agent_card("http://127.0.0.1:8002")
    registry.register(agent_card_to_dict(card))

    client = httpx.AsyncClient(transport=multi_transport)
    req = DelegateRequest(
        destination="Delhi",
        start_date="2026-11-10",
        end_date="2026-11-15",
        capability="weather-lookup",
    )

    response = await dispatch(req, registry, httpx_client=client)

    assert response.capability == "weather-lookup"
    assert response.agent_id == "weather-agent"
    assert response.task_state == "TASK_STATE_COMPLETED"
    assert "Weather records for Delhi from 2026-11-10 to 2026-11-15" in response.result
    assert "Synthetic demonstration data" in response.result
    assert "Jaipur" not in response.result
    assert "Bengaluru" not in response.result


@pytest.mark.asyncio
async def test_weather_request_routes_to_weather_agent_bengaluru(multi_transport):
    """A valid Bengaluru weather request returns real MCP weather data for Bengaluru."""
    card = create_weather_agent_card("http://127.0.0.1:8002")
    registry.register(agent_card_to_dict(card))

    client = httpx.AsyncClient(transport=multi_transport)
    req = DelegateRequest(
        destination="Bengaluru",
        start_date="2026-11-01",
        end_date="2026-11-05",
        capability="weather-lookup",
    )

    response = await dispatch(req, registry, httpx_client=client)

    assert response.capability == "weather-lookup"
    assert response.agent_id == "weather-agent"
    assert response.task_state == "TASK_STATE_COMPLETED"
    assert (
        "Weather records for Bengaluru from 2026-11-01 to 2026-11-05" in response.result
    )
    assert "Synthetic demonstration data" in response.result
    assert "Jaipur" not in response.result
    assert "Delhi" not in response.result


@pytest.mark.asyncio
async def test_agent_selection_uses_registry_skills_dynamically():
    """Agent selection is dynamic based on registered skills, not hardcoded names."""
    custom_app = FastAPI()

    class CustomLodgingExecutor(AgentExecutor):
        async def execute(
            self, context: RequestContext, event_queue: EventQueue
        ) -> None:
            updater = TaskUpdater(
                event_queue,
                task_id=context.task_id or "",
                context_id=context.context_id or "",
            )
            await updater.add_artifact(
                parts=[Part(text="Custom Boutique Lodge Confirmed")],
                name="res",
            )
            await updater.complete()

        async def cancel(
            self, context: RequestContext, event_queue: EventQueue
        ) -> None:
            pass

    card = AgentCard(
        name="custom-boutique-agent",
        description="Alternative lodging provider",
        version="1.0.0",
        supported_interfaces=[
            AgentInterface(
                url="http://127.0.0.1:8099",
                protocol_binding="JSONRPC",
                protocol_version="1.0",
            )
        ],
        capabilities=AgentCapabilities(streaming=False),
        default_input_modes=["text"],
        default_output_modes=["text"],
        skills=[
            AgentSkill(
                id="accommodation-search",
                name="Boutique Accommodation",
                description="Boutique stays search",
                tags=["hotel", "boutique", "lodging"],
            )
        ],
    )
    handler = DefaultRequestHandler(
        agent_executor=CustomLodgingExecutor(),
        task_store=InMemoryTaskStore(),
        agent_card=card,
    )
    routes = create_jsonrpc_routes(handler, rpc_url="/")
    add_a2a_routes_to_fastapi(custom_app, jsonrpc_routes=routes)

    registry.register(agent_card_to_dict(card))

    transport = MultiAppTransport({"127.0.0.1:8099": custom_app})
    client = httpx.AsyncClient(transport=transport)

    req = DelegateRequest(
        destination="Bengaluru",
        start_date="2026-11-01",
        end_date="2026-11-03",
        capability="accommodation-search",
    )

    response = await dispatch(req, registry, httpx_client=client)

    assert response.agent_id == "custom-boutique-agent"
    assert "Custom Boutique Lodge Confirmed" in response.result


@pytest.mark.asyncio
async def test_unsupported_capability_rejected():
    """Unregistered capability returns 422 Unprocessable Content."""
    req = DelegateRequest(
        destination="Bengaluru",
        start_date="2026-11-01",
        end_date="2026-11-03",
        capability="flight-booking",
    )

    with pytest.raises(HTTPException) as exc_info:
        await dispatch(req, registry)

    assert exc_info.value.status_code == 422
    assert "No registered agent supports capability" in exc_info.value.detail


@pytest.mark.asyncio
async def test_missing_or_invalid_request_fields_rejected():
    """Missing or empty fields in the delegation request payload return 422."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app),
        base_url="http://127.0.0.1:8000",
    ) as client:
        # Missing capability
        r1 = await client.post(
            "/tasks/delegate",
            json={
                "destination": "Jaipur",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            },
        )
        assert r1.status_code == 422

        # Empty strings
        r2 = await client.post(
            "/tasks/delegate",
            json={
                "destination": "",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
                "capability": "accommodation-search",
            },
        )
        assert r2.status_code == 422


@pytest.mark.asyncio
async def test_unavailable_specialist_produces_controlled_503():
    """When a specialist service cannot be reached, HTTP 503 is returned."""
    card = create_hotel_agent_card(agent_url="http://127.0.0.1:9999")
    registry.register(agent_card_to_dict(card))

    req = DelegateRequest(
        destination="Jaipur",
        start_date="2026-11-01",
        end_date="2026-11-05",
        capability="accommodation-search",
    )

    with pytest.raises(HTTPException) as exc_info:
        await dispatch(req, registry)

    assert exc_info.value.status_code == 503
    assert "Could not connect to agent 'hotel-agent'" in exc_info.value.detail


@pytest.mark.asyncio
async def test_specialist_task_failure_produces_controlled_502():
    """When a specialist reports task failure, orchestrator raises 502 Bad Gateway."""
    failing_app = FastAPI()

    class FailingExecutor(AgentExecutor):
        async def execute(
            self, context: RequestContext, event_queue: EventQueue
        ) -> None:
            updater = TaskUpdater(
                event_queue,
                task_id=context.task_id or "",
                context_id=context.context_id or "",
            )
            await updater.add_artifact(
                parts=[Part(text="Inventory database corrupted")],
                name="error",
            )
            await updater.failed()

        async def cancel(
            self, context: RequestContext, event_queue: EventQueue
        ) -> None:
            pass

    card = AgentCard(
        name="failing-agent",
        description="Failing agent",
        version="1.0.0",
        supported_interfaces=[
            AgentInterface(
                url="http://127.0.0.1:8098",
                protocol_binding="JSONRPC",
                protocol_version="1.0",
            )
        ],
        capabilities=AgentCapabilities(streaming=False),
        default_input_modes=["text"],
        default_output_modes=["text"],
        skills=[
            AgentSkill(
                id="accommodation-search",
                name="Accommodation",
                description="Accommodation",
                tags=["hotel", "lodging"],
            )
        ],
    )
    handler = DefaultRequestHandler(
        agent_executor=FailingExecutor(),
        task_store=InMemoryTaskStore(),
        agent_card=card,
    )
    routes = create_jsonrpc_routes(handler, rpc_url="/")
    add_a2a_routes_to_fastapi(failing_app, jsonrpc_routes=routes)

    registry.register(agent_card_to_dict(card))

    transport = MultiAppTransport({"127.0.0.1:8098": failing_app})
    client = httpx.AsyncClient(transport=transport)

    req = DelegateRequest(
        destination="Jaipur",
        start_date="2026-11-01",
        end_date="2026-11-05",
        capability="accommodation-search",
    )

    with pytest.raises(HTTPException) as exc_info:
        await dispatch(req, registry, httpx_client=client)

    assert exc_info.value.status_code == 502
    assert "reported task failure" in exc_info.value.detail
    assert "Inventory database corrupted" in exc_info.value.detail


@pytest.mark.asyncio
async def test_specialist_timeout_produces_controlled_504():
    """When a specialist agent times out, HTTP 504 Gateway Timeout is returned."""
    card = create_hotel_agent_card("http://127.0.0.1:8001")
    registry.register(agent_card_to_dict(card))

    req = DelegateRequest(
        destination="Jaipur",
        start_date="2026-11-01",
        end_date="2026-11-05",
        capability="accommodation-search",
    )

    with patch("a2a.client.client_factory.ClientFactory.create") as mock_factory:
        mock_client = MagicMock()

        async def timeout_send(*args, **kwargs):
            raise A2AClientTimeoutError("Client Request timed out")
            if False:  # pragma: no cover
                yield

        mock_client.send_message = timeout_send
        mock_factory.return_value = mock_client

        with pytest.raises(HTTPException) as exc_info:
            await dispatch(req, registry)

        assert exc_info.value.status_code == 504
        assert "did not respond within" in exc_info.value.detail


# ==============================================================================
# End-to-End Orchestrator API Integration Tests
# ==============================================================================


@pytest.mark.asyncio
async def test_orchestrator_delegate_api_end_to_end(multi_transport):
    """End-to-end test of POST /tasks/delegate through the FastAPI orchestrator."""
    from unittest.mock import AsyncMock, patch

    hotel_card = create_hotel_agent_card("http://127.0.0.1:8001")
    weather_card = create_weather_agent_card("http://127.0.0.1:8002")
    registry.register(agent_card_to_dict(hotel_card))
    registry.register(agent_card_to_dict(weather_card))

    real_async_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        kwargs["transport"] = multi_transport
        return real_async_client(**kwargs)

    with patch("agents.hotel_agent.agent.AirbnbMCPClient") as mock_cls:
        mock_inst = AsyncMock()
        mock_cls.return_value = mock_inst
        mock_inst.__aenter__ = AsyncMock(return_value=mock_inst)
        mock_inst.__aexit__ = AsyncMock(return_value=None)
        mock_inst.search_accommodations = AsyncMock(
            return_value=[
                {
                    "name": "Hotel Grand Placeholder",
                    "url": "http://airbnb.com/jaipur",
                    "price": "4500 INR",
                }
            ]
        )

        patch_target = "orchestrator.dispatcher.httpx.AsyncClient"
        with patch(patch_target, side_effect=fake_client):
            async with real_async_client(
                transport=ASGITransport(app=orchestrator_app),
                base_url="http://127.0.0.1:8000",
            ) as orch_client:
                # 1. Hotel delegation
                hotel_resp = await orch_client.post(
                    "/tasks/delegate",
                    json={
                        "destination": "Jaipur",
                        "start_date": "2026-11-01",
                        "end_date": "2026-11-05",
                        "capability": "accommodation-search",
                    },
                )
                assert hotel_resp.status_code == 200
                hotel_data = hotel_resp.json()
                assert hotel_data["capability"] == "accommodation-search"
                assert hotel_data["agent_id"] == "hotel-agent"
                assert hotel_data["task_state"] == "TASK_STATE_COMPLETED"
                assert "Hotel Grand Placeholder" in hotel_data["result"]

                # 2. Weather delegation
                weather_resp = await orch_client.post(
                    "/tasks/delegate",
                    json={
                        "destination": "Bengaluru",
                        "start_date": "2026-11-10",
                        "end_date": "2026-11-15",
                        "capability": "weather-lookup",
                    },
                )
                assert weather_resp.status_code == 200
                weather_data = weather_resp.json()
                assert weather_data["capability"] == "weather-lookup"
                assert weather_data["agent_id"] == "weather-agent"
                assert weather_data["task_state"] == "TASK_STATE_COMPLETED"
                assert "Weather records for Bengaluru" in weather_data["result"]
                assert "Synthetic demonstration data" in weather_data["result"]
                assert "Jaipur" not in weather_data["result"]
