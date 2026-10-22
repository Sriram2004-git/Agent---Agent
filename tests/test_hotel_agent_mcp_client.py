from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.hotel_agent.mcp_client import (
    AirbnbMCPClient,
    AirbnbMCPConnectionError,
    AirbnbMCPResponseError,
    AirbnbMCPToolError,
)
from orchestrator.config import settings


@pytest.fixture
def mock_mcp_session():
    session = AsyncMock()
    return session


@pytest.fixture
def mock_mcp_client():
    client = AsyncMock()
    client.session = mock_mcp_session
    return client


@pytest.fixture
def airbnb_client():
    # Patch connect to avoid real network calls
    with (
        patch.object(AirbnbMCPClient, "connect", return_value=None),
        patch.object(AirbnbMCPClient, "disconnect", return_value=None),
    ):
        client = AirbnbMCPClient()
        # Manually set the internal _client to a mock
        client._client = AsyncMock()
        yield client


@pytest.mark.asyncio
async def test_list_tools_success(airbnb_client):
    # Mock list_tools response
    mock_result = MagicMock()
    mock_tool = MagicMock()
    mock_tool.name = "hasdata_airbnb_listing_getAirbnbListings"
    mock_result.tools = [mock_tool]

    airbnb_client._client.list_tools.return_value = mock_result

    tools = await airbnb_client.list_available_tools()
    assert "hasdata_airbnb_listing_getAirbnbListings" in tools


@pytest.mark.asyncio
async def test_list_tools_failure(airbnb_client):
    airbnb_client._client.list_tools.side_effect = Exception("Network error")

    with pytest.raises(AirbnbMCPToolError):
        await airbnb_client.list_available_tools()


@pytest.mark.asyncio
async def test_search_accommodations_success(airbnb_client):
    # Mock tool discovery
    mock_tool = MagicMock()
    mock_tool.name = "hasdata_airbnb_listing_getAirbnbListings"
    mock_list_res = MagicMock()
    mock_list_res.tools = [mock_tool]
    airbnb_client._client.list_tools.return_value = mock_list_res

    # Mock tool call response
    mock_call_res = MagicMock()
    mock_content = MagicMock()
    mock_content.text = '[{"name": "Hotel A", "url": "http://a.com", "price": "100"}]'
    mock_call_res.content = [mock_content]
    airbnb_client._client.call_tool.return_value = mock_call_res

    results = await airbnb_client.search_accommodations(
        "Jaipur", "2026-11-01", "2026-11-05"
    )
    assert len(results) == 1
    assert results[0]["name"] == "Hotel A"


@pytest.mark.asyncio
async def test_search_accommodations_empty_results(airbnb_client):
    # Mock tool discovery
    mock_tool = MagicMock()
    mock_tool.name = "hasdata_airbnb_listing_getAirbnbListings"
    mock_list_res = MagicMock()
    mock_list_res.tools = [mock_tool]
    airbnb_client._client.list_tools.return_value = mock_list_res

    # Mock empty content
    mock_call_res = MagicMock()
    mock_call_res.content = []
    airbnb_client._client.call_tool.return_value = mock_call_res

    results = await airbnb_client.search_accommodations(
        "Jaipur", "2026-11-01", "2026-11-05"
    )
    assert results == []


@pytest.mark.asyncio
async def test_search_accommodations_malformed_json(airbnb_client):
    # Mock tool discovery
    mock_tool = MagicMock()
    mock_tool.name = "hasdata_airbnb_listing_getAirbnbListings"
    mock_list_res = MagicMock()
    mock_list_res.tools = [mock_tool]
    airbnb_client._client.list_tools.return_value = mock_list_res

    # Mock malformed JSON
    mock_call_res = MagicMock()
    mock_content = MagicMock()
    mock_content.text = "invalid json"
    mock_call_res.content = [mock_content]
    airbnb_client._client.call_tool.return_value = mock_call_res

    with pytest.raises(AirbnbMCPResponseError):
        await airbnb_client.search_accommodations("Jaipur", "2026-11-01", "2026-11-05")


@pytest.mark.asyncio
async def test_search_accommodations_missing_tool(airbnb_client):
    # Mock tool discovery to return empty list
    mock_list_res = MagicMock()
    mock_list_res.tools = []
    airbnb_client._client.list_tools.return_value = mock_list_res

    with pytest.raises(AirbnbMCPToolError):
        await airbnb_client.search_accommodations("Jaipur", "2026-11-01", "2026-11-05")


@pytest.mark.asyncio
async def test_connection_error_on_connect():
    # Test missing credentials
    with (
        patch.dict("os.environ", {}, clear=True),
        patch.object(settings, "airbnb_mcp_endpoint", ""),
        patch.object(settings, "airbnb_mcp_api_key", ""),
    ):
        client = AirbnbMCPClient()
        with pytest.raises(AirbnbMCPConnectionError):
            await client.connect()
