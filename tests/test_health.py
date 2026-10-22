import pytest
from httpx import ASGITransport, AsyncClient

from agents.hotel_agent.main import app as hotel_app
from agents.weather_agent.main import app as weather_app
from orchestrator.main import app as orchestrator_app


@pytest.mark.asyncio
async def test_health_check():
    """Verify Orchestrator health endpoint (preserved Phase 1 test)."""
    async with AsyncClient(
        transport=ASGITransport(app=orchestrator_app), base_url="http://test"
    ) as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "orchestrator"}


@pytest.mark.asyncio
async def test_hotel_agent_health():
    """Verify Hotel Agent health endpoint."""
    async with AsyncClient(
        transport=ASGITransport(app=hotel_app), base_url="http://test"
    ) as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "hotel-agent"}


@pytest.mark.asyncio
async def test_weather_agent_health():
    """Verify Weather Agent health endpoint."""
    async with AsyncClient(
        transport=ASGITransport(app=weather_app), base_url="http://test"
    ) as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "weather-agent"}
