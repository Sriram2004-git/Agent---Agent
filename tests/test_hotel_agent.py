from unittest.mock import AsyncMock, patch

import pytest
from a2a.server.agent_execution import RequestContext
from a2a.server.events.event_queue import EventQueue
from a2a.types import TaskArtifactUpdateEvent

from agents.hotel_agent.agent import HotelAgentExecutor


class MockRequestContext(RequestContext):
    def __init__(self, user_input: str):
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
async def test_hotel_agent_executor_success():
    executor = HotelAgentExecutor()
    ctx = MockRequestContext(
        '{"destination":"Jaipur", "start_date":"2026-11-01",'
        ' "end_date":"2026-11-05", "guests": 2}'
    )
    queue = MockEventQueue()

    # Mock the AirbnbMCPClient
    with patch("agents.hotel_agent.agent.AirbnbMCPClient") as mock_client_cls:
        # The executor uses 'async with AirbnbMCPClient() as client'
        mock_client_instance = AsyncMock()
        mock_client_cls.return_value = mock_client_instance

        # Correctly mock the async context manager
        mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
        mock_client_instance.__aexit__ = AsyncMock(return_value=None)

        # Ensure search_accommodations is an AsyncMock
        mock_client_instance.search_accommodations = AsyncMock(
            return_value=[
                {
                    "name": "Grand Palace",
                    "url": "http://airbnb.com/1",
                    "price": "5000 INR",
                }
            ]
        )

        await executor.execute(ctx, queue)

        texts = queue.get_artifact_texts("accommodation-result")
        assert texts, "Expected accommodation-result artifact"
        result = texts[0]
        assert "Found 1 accommodations in Jaipur" in result
        assert "Grand Palace" in result
        assert "http://airbnb.com/1" in result


@pytest.mark.asyncio
async def test_hotel_agent_executor_invalid_dates():
    executor = HotelAgentExecutor()
    # Reversed dates
    ctx = MockRequestContext(
        '{"destination":"Jaipur", "start_date":"2026-11-05", "end_date":"2026-11-01"}'
    )
    queue = MockEventQueue()

    await executor.execute(ctx, queue)

    # Verify error artifact
    texts = queue.get_artifact_texts("error")
    assert texts, "Expected error artifact"
    assert "Check-out date must be after check-in date" in texts[0]


@pytest.mark.asyncio
async def test_hotel_agent_executor_missing_fields():
    executor = HotelAgentExecutor()
    # Missing end_date
    ctx = MockRequestContext('{"destination":"Jaipur", "start_date":"2026-11-01"}')
    queue = MockEventQueue()

    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("error")
    assert texts, "Expected error artifact"
    assert "Missing required fields" in texts[0]


@pytest.mark.asyncio
async def test_hotel_agent_executor_mcp_failure():
    executor = HotelAgentExecutor()
    ctx = MockRequestContext(
        '{"destination":"Jaipur", "start_date":"2026-11-01", "end_date":"2026-11-05"}'
    )
    queue = MockEventQueue()

    from agents.hotel_agent.mcp_client import AirbnbMCPConnectionError

    with patch("agents.hotel_agent.agent.AirbnbMCPClient") as mock_client_cls:
        mock_client_instance = AsyncMock()
        mock_client_cls.return_value = mock_client_instance

        mock_client_instance.__aenter__ = AsyncMock(return_value=mock_client_instance)
        mock_client_instance.__aexit__ = AsyncMock(return_value=None)

        mock_client_instance.search_accommodations = AsyncMock(
            side_effect=AirbnbMCPConnectionError("Connection failed")
        )

        await executor.execute(ctx, queue)

        texts = queue.get_artifact_texts("error")
        assert texts, "Expected error artifact"
        assert "Connection failed" in texts[0]
