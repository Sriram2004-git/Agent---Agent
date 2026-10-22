import pytest
from a2a.client.card_resolver import parse_agent_card
from a2a.utils.proto_utils import validate_proto_required_fields
from httpx import ASGITransport, AsyncClient

from agents.hotel_agent.agent import create_hotel_agent_card, register_hotel_agent
from agents.hotel_agent.main import app as hotel_app
from agents.weather_agent.agent import create_weather_agent_card, register_weather_agent
from agents.weather_agent.main import app as weather_app
from orchestrator.main import app as orchestrator_app
from orchestrator.registry import registry


@pytest.fixture(autouse=True)
def clean_registry():
    """Ensure in-memory registry is fresh before and after each test."""
    registry.clear()
    yield
    registry.clear()


# ==============================================================================
# Agent Card Tests
# ==============================================================================


@pytest.mark.asyncio
async def test_hotel_agent_card_endpoint():
    """Hotel Agent Card is returned, validates, and advertises identity/skill."""
    async with AsyncClient(
        transport=ASGITransport(app=hotel_app), base_url="http://127.0.0.1:8001"
    ) as client:
        response = await client.get("/.well-known/agent-card.json")

    assert response.status_code == 200
    card_data = response.json()

    # Parse and validate against official A2A SDK protobuf schema
    proto_card = parse_agent_card(card_data)
    validate_proto_required_fields(proto_card)

    assert proto_card.name == "hotel-agent"
    assert proto_card.supported_interfaces[0].url == "http://127.0.0.1:8001"
    skill_ids = [s.id for s in proto_card.skills]
    assert "accommodation-search" in skill_ids


@pytest.mark.asyncio
async def test_weather_agent_card_endpoint():
    """Weather Agent Card is returned, validates, and advertises identity/skill."""
    async with AsyncClient(
        transport=ASGITransport(app=weather_app), base_url="http://127.0.0.1:8002"
    ) as client:
        response = await client.get("/.well-known/agent-card.json")

    assert response.status_code == 200
    card_data = response.json()

    # Parse and validate against official A2A SDK protobuf schema
    proto_card = parse_agent_card(card_data)
    validate_proto_required_fields(proto_card)

    assert proto_card.name == "weather-agent"
    assert proto_card.supported_interfaces[0].url == "http://127.0.0.1:8002"
    skill_ids = [s.id for s in proto_card.skills]
    assert "weather-lookup" in skill_ids


# ==============================================================================
# Registry Tests
# ==============================================================================


@pytest.mark.asyncio
async def test_agent_registration_and_retrieval():
    """A valid card can be registered, listed, and retrieved individually."""
    hotel_card = create_hotel_agent_card()

    # Register via orchestrator API
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app), base_url="http://127.0.0.1:8000"
    ) as client:
        # Initial list is empty
        list_resp = await client.get("/agents")
        assert list_resp.status_code == 200
        assert list_resp.json()["count"] == 0

        # Register hotel agent
        from a2a.server.request_handlers.response_helpers import agent_card_to_dict

        reg_resp = await client.post(
            "/agents/register", json={"card": agent_card_to_dict(hotel_card)}
        )
        assert reg_resp.status_code == 200
        data = reg_resp.json()
        assert data["status"] == "registered"
        assert data["agent"]["id"] == "hotel-agent"
        assert data["agent"]["url"] == "http://127.0.0.1:8001"

        # Appears in list
        list_resp2 = await client.get("/agents")
        assert list_resp2.status_code == 200
        assert list_resp2.json()["count"] == 1
        assert list_resp2.json()["agents"][0]["id"] == "hotel-agent"

        # Can be retrieved individually
        get_resp = await client.get("/agents/hotel-agent")
        assert get_resp.status_code == 200
        assert get_resp.json()["id"] == "hotel-agent"


@pytest.mark.asyncio
async def test_get_unknown_agent_returns_404():
    """Looking up an unknown agent returns 404 Not Found."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app), base_url="http://127.0.0.1:8000"
    ) as client:
        response = await client.get("/agents/non-existent-agent")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_invalid_registration_rejected():
    """Invalid or empty registration payloads are rejected with 400 Bad Request."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app), base_url="http://127.0.0.1:8000"
    ) as client:
        # Missing required fields
        res1 = await client.post("/agents/register", json={"name": ""})
        assert res1.status_code == 400

        # Completely malformed structure
        res2 = await client.post("/agents/register", json={"card": "not-a-card"})
        assert res2.status_code == 400


@pytest.mark.asyncio
async def test_duplicate_registration_updates_record():
    """Duplicate registration updates the record without creating duplicate entries."""
    hotel_card = create_hotel_agent_card()
    from a2a.server.request_handlers.response_helpers import agent_card_to_dict

    card_dict = agent_card_to_dict(hotel_card)

    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app), base_url="http://127.0.0.1:8000"
    ) as client:
        # First registration
        r1 = await client.post("/agents/register", json=card_dict)
        assert r1.status_code == 200
        assert r1.json()["status"] == "registered"

        # Second registration with updated version
        card_dict["version"] = "0.2.0"
        r2 = await client.post("/agents/register", json=card_dict)
        assert r2.status_code == 200
        assert r2.json()["status"] == "updated"

        # Count must remain 1
        list_resp = await client.get("/agents")
        assert list_resp.json()["count"] == 1
        assert list_resp.json()["agents"][0]["version"] == "0.2.0"


@pytest.mark.asyncio
async def test_skill_filter():
    """Filtering agents by advertised skill works."""
    from a2a.server.request_handlers.response_helpers import agent_card_to_dict

    hotel_dict = agent_card_to_dict(create_hotel_agent_card())
    weather_dict = agent_card_to_dict(create_weather_agent_card())

    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app), base_url="http://127.0.0.1:8000"
    ) as client:
        await client.post("/agents/register", json=hotel_dict)
        await client.post("/agents/register", json=weather_dict)

        # Total 2
        total = await client.get("/agents")
        assert total.json()["count"] == 2

        # Filter for weather
        weather_filtered = await client.get("/agents?skill=weather")
        assert weather_filtered.json()["count"] == 1
        assert weather_filtered.json()["agents"][0]["id"] == "weather-agent"

        # Filter for accommodation
        hotel_filtered = await client.get("/agents?skill=accommodation")
        assert hotel_filtered.json()["count"] == 1
        assert hotel_filtered.json()["agents"][0]["id"] == "hotel-agent"


# ==============================================================================
# Registration Flow Tests (Client Helper Functions)
# ==============================================================================


@pytest.mark.asyncio
async def test_registration_helper_functions():
    """Agent registration function communicates with orchestrator transport."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app), base_url="http://127.0.0.1:8000"
    ) as orch_client:
        # Register Hotel Agent using helper
        hotel_res = await register_hotel_agent(
            orchestrator_url="http://127.0.0.1:8000",
            agent_url="http://127.0.0.1:8001",
            client=orch_client,
        )
        assert hotel_res["success"] is True
        assert hotel_res["registration"]["agent"]["id"] == "hotel-agent"

        # Register Weather Agent using helper
        weather_res = await register_weather_agent(
            orchestrator_url="http://127.0.0.1:8000",
            agent_url="http://127.0.0.1:8002",
            client=orch_client,
        )
        assert weather_res["success"] is True
        assert weather_res["registration"]["agent"]["id"] == "weather-agent"

        # Verify both in orchestrator
        list_resp = await orch_client.get("/agents")
        assert list_resp.json()["count"] == 2


@pytest.mark.asyncio
async def test_registration_failure_handling():
    """Registration failures (e.g. invalid url/network) are surfaced cleanly."""
    # Attempt registration to an unreachable URL
    res = await register_hotel_agent(orchestrator_url="http://127.0.0.1:9999")
    assert res["success"] is False
    assert "Failed to connect" in res["message"]
