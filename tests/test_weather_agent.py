"""Integration tests for the Weather Agent and MCP Weather Resource."""

from __future__ import annotations

import pytest
from a2a.server.agent_execution import RequestContext
from a2a.server.events.event_queue import EventQueue
from a2a.types import TaskArtifactUpdateEvent

from agents.weather_agent.agent import WeatherAgentExecutor
from agents.weather_agent.mcp_client import WeatherMCPClient
from mcp_servers.weather_mcp.server import (
    create_weather_mcp_server,
)

# ==============================================================================
# MCP Client Tests
# ==============================================================================


@pytest.mark.asyncio
async def test_mcp_client_reads_actual_resource():
    """Verify the MCP client can read the actual resource from the server."""
    server = create_weather_mcp_server()
    client = WeatherMCPClient(server_instance=server)

    records = await client.get_weather_records()
    assert isinstance(records, list)
    assert len(records) == 90
    assert any(r["destination"] == "Delhi" for r in records)


@pytest.mark.asyncio
async def test_mcp_client_filtering():
    """Verify the MCP client filters records correctly by destination and date."""
    server = create_weather_mcp_server()
    client = WeatherMCPClient(server_instance=server)

    # Delhi, Nov 10-15 (6 records)
    records = await client.get_filtered_weather("Delhi", "2026-11-10", "2026-11-15")
    assert len(records) == 6
    for r in records:
        assert r["destination"] == "Delhi"
        assert "2026-11-10" <= r["date"] <= "2026-11-15"


@pytest.mark.asyncio
async def test_mcp_client_unknown_destination():
    """Verify filtering returns empty list for unknown destination."""
    server = create_weather_mcp_server()
    client = WeatherMCPClient(server_instance=server)

    records = await client.get_filtered_weather("Mumbai", "2026-11-01", "2026-11-30")
    assert len(records) == 0


@pytest.mark.asyncio
async def test_mcp_client_invalid_range():
    """Verify filtering returns empty list for range with no records."""
    server = create_weather_mcp_server()
    client = WeatherMCPClient(server_instance=server)

    # Range outside November 2026
    records = await client.get_filtered_weather("Delhi", "2026-12-01", "2026-12-05")
    assert len(records) == 0


# ==============================================================================
# Weather Agent Logic Tests
# ==============================================================================


class MockRequestContext(RequestContext):
    def __init__(self, user_input: str):
        # Pass a dummy object for call_context as it is not used by the executor
        super().__init__(call_context=None, task_id="test-task", context_id="test-ctx")
        self._user_input = user_input

    def get_user_input(self) -> str:
        return self._user_input


class MockEventQueue(EventQueue):
    """Event queue that captures TaskArtifactUpdateEvents for test assertions."""

    def __init__(self):
        self.events: list = []

    async def enqueue_event(self, event) -> None:
        self.events.append(event)

    def get_artifact_texts(self, artifact_name: str | None = None) -> list[str]:
        """Return text from captured artifact events, optionally filtered by name."""
        texts = []
        for event in self.events:
            if isinstance(event, TaskArtifactUpdateEvent):
                art = event.artifact
                if artifact_name is None or art.name == artifact_name:
                    for part in art.parts:
                        if part.HasField("text"):
                            texts.append(part.text)
        return texts


@pytest.mark.asyncio
async def test_weather_agent_executor_success():
    """Verify the executor returns filtered records and synthetic label."""
    executor = WeatherAgentExecutor()
    ctx = MockRequestContext(
        '{"destination":"Delhi", "start_date":"2026-11-10", "end_date":"2026-11-15"}'
    )
    queue = MockEventQueue()

    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("weather-result")
    assert texts, "Expected weather-result artifact"
    result = texts[0]

    assert "Weather records for Delhi from 2026-11-10 to 2026-11-15" in result
    assert "synthetic demonstration data" in result.lower()
    # 6 records for Delhi Nov 10-15
    assert result.count("- 2026-11-") == 6


@pytest.mark.asyncio
async def test_weather_agent_executor_invalid_dates():
    """Verify the executor rejects reversed dates."""
    executor = WeatherAgentExecutor()
    ctx = MockRequestContext(
        '{"destination":"Delhi", "start_date":"2026-11-15", "end_date":"2026-11-10"}'
    )
    queue = MockEventQueue()

    await executor.execute(ctx, queue)
    texts = queue.get_artifact_texts("weather-result")
    assert texts, "Expected weather-result artifact"
    assert "Error: start_date cannot be after end_date" in texts[0]


@pytest.mark.asyncio
async def test_weather_agent_executor_unknown_dest():
    """Verify the executor rejects unknown destinations."""
    executor = WeatherAgentExecutor()
    ctx = MockRequestContext(
        '{"destination":"Mumbai", "start_date":"2026-11-01", "end_date":"2026-11-05"}'
    )
    queue = MockEventQueue()

    await executor.execute(ctx, queue)
    texts = queue.get_artifact_texts("weather-result")
    assert texts, "Expected weather-result artifact"
    assert "Error: Destination 'Mumbai' is not supported" in texts[0]
