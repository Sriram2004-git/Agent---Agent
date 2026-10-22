"""Offline tests for the Google Calendar Specialist Agent (Phase 8.2).

All tests run without a Google account, OAuth credentials, browser, or network
access.  The CalendarMCPClient is mocked in every test that exercises the agent
executor.

Test groups
-----------
1. Agent Card — metadata and calendar-scheduling skill/capability.
2. Request parsing / validation.
3. Successful event creation — result propagation (event_id, html_link, dates).
4. MCP connection failure.
5. MCP tool error and sanitized error handling.
6. Missing / invalid input.
7. Scope guard — agent rejects hotel-search / itinerary payloads.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from a2a.server.agent_execution import RequestContext
from a2a.server.events.event_queue import EventQueue
from a2a.types import TaskArtifactUpdateEvent, TaskStatusUpdateEvent

from agents.calendar_agent.agent import (
    CalendarAgentExecutor,
    _parse_calendar_request,
    create_calendar_agent_card,
)
from agents.calendar_agent.mcp_client import (
    CalendarMCPConnectionError,
    CalendarMCPToolError,
)

# ============================================================================
# Test helpers
# ============================================================================


class MockRequestContext(RequestContext):
    def __init__(self, user_input: str):
        super().__init__(call_context=None, task_id="test-task", context_id="test-ctx")
        self._user_input = user_input

    def get_user_input(self) -> str:
        return self._user_input


class MockEventQueue(EventQueue):
    """Captures all events emitted during executor execution."""

    def __init__(self):
        self.events: list = []

    async def enqueue_event(self, event) -> None:
        self.events.append(event)

    def get_artifact_texts(self, artifact_name: str | None = None) -> list[str]:
        texts = []
        for event in self.events:
            if isinstance(event, TaskArtifactUpdateEvent):
                art = event.artifact
                if artifact_name is None or art.name == artifact_name:
                    for part in art.parts:
                        if part.HasField("text"):
                            texts.append(part.text)
        return texts

    def get_final_states(self) -> list[str]:
        """Return TaskState names from TaskStatusUpdateEvents."""
        from a2a.types import TaskState

        states = []
        for event in self.events:
            if isinstance(event, TaskStatusUpdateEvent):
                states.append(TaskState.Name(event.status.state))
        return states


def _make_mock_client(return_value: dict | None = None, side_effect=None):
    """Return an AsyncMock CalendarMCPClient with create_event configured."""
    client = MagicMock()
    if side_effect is not None:
        client.create_event = AsyncMock(side_effect=side_effect)
    else:
        client.create_event = AsyncMock(return_value=return_value)
    return client


# Realistic MCP tool result (matches Phase 8.1 server output shape)
_MOCK_RESULT = {
    "success": True,
    "event_id": "abc123xyz",
    "html_link": "https://www.google.com/calendar/event?eid=abc123xyz",
    "summary": "Jaipur Holiday",
    "start_date": "2026-11-01",
    "end_date": "2026-11-05",
    "end_date_exclusive": "2026-11-06",
    "date_semantics": (
        "All-day event: start_date and end_date are inclusive trip dates; "
        "end_date_exclusive is the Google Calendar exclusive API boundary (+1 day)."
    ),
    "location": "Jaipur, Rajasthan",
    "booking_notice": (
        "Accommodation details (if present) are search suggestions, "
        "not confirmed bookings."
    ),
}


# ============================================================================
# 1. Agent Card Tests
# ============================================================================


def test_agent_card_identity():
    """Verify calendar agent has stable name and version."""
    card = create_calendar_agent_card(agent_url="http://127.0.0.1:8003")
    assert card.name == "calendar-agent"
    assert card.version == "0.1.0"
    assert card.description  # non-empty


def test_agent_card_calendar_scheduling_skill():
    """Verify agent card advertises the calendar-scheduling skill."""
    card = create_calendar_agent_card(agent_url="http://127.0.0.1:8003")
    skill_ids = [s.id for s in card.skills]
    assert "calendar-scheduling" in skill_ids


def test_agent_card_skill_tags():
    """Verify calendar-scheduling skill has appropriate tags."""
    card = create_calendar_agent_card(agent_url="http://127.0.0.1:8003")
    skill = next(s for s in card.skills if s.id == "calendar-scheduling")
    assert "calendar" in skill.tags
    assert "scheduling" in skill.tags


def test_agent_card_no_streaming():
    """Verify agent declares no streaming or push notification support."""
    card = create_calendar_agent_card(agent_url="http://127.0.0.1:8003")
    assert card.capabilities.streaming is False
    assert card.capabilities.push_notifications is False


def test_agent_card_url():
    """Verify agent card encodes the supplied URL in supported_interfaces."""
    card = create_calendar_agent_card(agent_url="http://127.0.0.1:8003")
    assert card.supported_interfaces
    assert card.supported_interfaces[0].url == "http://127.0.0.1:8003"


def test_agent_card_jsonrpc_binding():
    """Verify agent card uses JSONRPC protocol binding, consistent with others."""
    card = create_calendar_agent_card(agent_url="http://127.0.0.1:8003")
    assert card.supported_interfaces[0].protocol_binding == "JSONRPC"


# ============================================================================
# 2. Request Parsing / Validation
# ============================================================================


def test_parse_valid_minimal_request():
    """Valid request with only required fields parses successfully."""
    payload = _parse_calendar_request(
        json.dumps(
            {
                "summary": "Trip to Jaipur",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            }
        )
    )
    assert payload["summary"] == "Trip to Jaipur"
    assert payload["start_date"] == "2026-11-01"
    assert payload["end_date"] == "2026-11-05"


def test_parse_valid_full_request():
    """Valid request with all optional fields parses successfully."""
    payload = _parse_calendar_request(
        json.dumps(
            {
                "summary": "Jaipur Holiday",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
                "location": "Jaipur, Rajasthan",
                "description": "Itinerary notes",
                "calendar_id": "primary",
            }
        )
    )
    assert payload["location"] == "Jaipur, Rajasthan"
    assert payload["calendar_id"] == "primary"


def test_parse_empty_input_raises():
    """Empty input raises ValueError."""
    with pytest.raises(ValueError, match="Empty request body"):
        _parse_calendar_request("")


def test_parse_non_json_raises():
    """Non-JSON text raises ValueError."""
    with pytest.raises(ValueError, match="Invalid JSON input"):
        _parse_calendar_request("not json at all")


def test_parse_missing_summary_raises():
    """Missing summary raises ValueError."""
    with pytest.raises(ValueError, match="summary"):
        _parse_calendar_request(
            json.dumps({"start_date": "2026-11-01", "end_date": "2026-11-05"})
        )


def test_parse_missing_start_date_raises():
    """Missing start_date raises ValueError."""
    with pytest.raises(ValueError, match="start_date"):
        _parse_calendar_request(
            json.dumps({"summary": "Trip", "end_date": "2026-11-05"})
        )


def test_parse_missing_end_date_raises():
    """Missing end_date raises ValueError."""
    with pytest.raises(ValueError, match="end_date"):
        _parse_calendar_request(
            json.dumps({"summary": "Trip", "start_date": "2026-11-01"})
        )


# ============================================================================
# 3. Successful event creation — result propagation
# ============================================================================


@pytest.mark.asyncio
async def test_executor_success_propagates_event_id():
    """Executor propagates event_id from the mocked MCP result."""
    mock_client = _make_mock_client(return_value=_MOCK_RESULT)
    executor = CalendarAgentExecutor(mcp_client=mock_client)
    ctx = MockRequestContext(
        json.dumps(
            {
                "summary": "Jaipur Holiday",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
                "location": "Jaipur, Rajasthan",
            }
        )
    )
    queue = MockEventQueue()

    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts, "Expected calendar-result artifact"
    result_text = texts[0]
    assert "abc123xyz" in result_text
    assert "Calendar event created successfully" in result_text


@pytest.mark.asyncio
async def test_executor_success_propagates_html_link():
    """Executor propagates html_link from the mocked MCP result."""
    mock_client = _make_mock_client(return_value=_MOCK_RESULT)
    executor = CalendarAgentExecutor(mcp_client=mock_client)
    ctx = MockRequestContext(
        json.dumps(
            {
                "summary": "Jaipur Holiday",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            }
        )
    )
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert "https://www.google.com/calendar/event?eid=abc123xyz" in texts[0]


@pytest.mark.asyncio
async def test_executor_success_propagates_inclusive_dates():
    """Executor shows inclusive start/end dates from the mocked MCP result."""
    mock_client = _make_mock_client(return_value=_MOCK_RESULT)
    executor = CalendarAgentExecutor(mcp_client=mock_client)
    ctx = MockRequestContext(
        json.dumps(
            {
                "summary": "Jaipur Holiday",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            }
        )
    )
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    result_text = queue.get_artifact_texts("calendar-result")[0]
    assert "2026-11-01" in result_text  # start_date
    assert "2026-11-05" in result_text  # inclusive end
    assert "2026-11-06" in result_text  # exclusive end (+1 day)


@pytest.mark.asyncio
async def test_executor_success_final_state_completed():
    """Executor marks task as COMPLETED on success."""
    mock_client = _make_mock_client(return_value=_MOCK_RESULT)
    executor = CalendarAgentExecutor(mcp_client=mock_client)
    ctx = MockRequestContext(
        json.dumps(
            {
                "summary": "Trip",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            }
        )
    )
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    states = queue.get_final_states()
    assert any("COMPLETED" in s for s in states), f"Got states: {states}"


@pytest.mark.asyncio
async def test_executor_success_booking_notice_propagated():
    """Executor includes the booking_notice from the MCP result."""
    mock_client = _make_mock_client(return_value=_MOCK_RESULT)
    executor = CalendarAgentExecutor(mcp_client=mock_client)
    ctx = MockRequestContext(
        json.dumps(
            {
                "summary": "Trip",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            }
        )
    )
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    result_text = queue.get_artifact_texts("calendar-result")[0]
    assert "not confirmed bookings" in result_text


# ============================================================================
# 4. MCP connection failure
# ============================================================================


@pytest.mark.asyncio
async def test_executor_mcp_connection_failure():
    """Executor handles MCP connection failure with actionable message."""
    mock_client = _make_mock_client(
        side_effect=CalendarMCPConnectionError(
            "MCP connection failed: ConnectionRefusedError"
        )
    )
    executor = CalendarAgentExecutor(mcp_client=mock_client)
    ctx = MockRequestContext(
        json.dumps(
            {
                "summary": "Trip",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            }
        )
    )
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts, "Expected calendar-result artifact on connection failure"
    assert "unavailable" in texts[0].lower() or "connection" in texts[0].lower()

    states = queue.get_final_states()
    assert any("FAILED" in s for s in states), f"Got states: {states}"


# ============================================================================
# 5. MCP tool error
# ============================================================================


@pytest.mark.asyncio
async def test_executor_mcp_tool_error_sanitized():
    """Executor surfaces MCP tool errors with sanitized messages."""
    mock_client = _make_mock_client(
        side_effect=CalendarMCPToolError(
            "Calendar event creation failed: Authentication error: Missing credentials"
        )
    )
    executor = CalendarAgentExecutor(mcp_client=mock_client)
    ctx = MockRequestContext(
        json.dumps(
            {
                "summary": "Trip",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            }
        )
    )
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts
    # Error message should mention the scheduling error, not expose raw credentials
    assert "Calendar scheduling error" in texts[0]
    assert "Missing credentials" in texts[0]

    states = queue.get_final_states()
    assert any("FAILED" in s for s in states)


@pytest.mark.asyncio
async def test_executor_mcp_tool_error_auth_config():
    """Executor surfaces OAuth configuration error clearly."""
    mock_client = _make_mock_client(
        side_effect=CalendarMCPToolError(
            "Calendar event creation failed: Authentication error: "
            "credentials file not found"
        )
    )
    executor = CalendarAgentExecutor(mcp_client=mock_client)
    ctx = MockRequestContext(
        json.dumps(
            {
                "summary": "Goa Trip",
                "start_date": "2026-12-20",
                "end_date": "2026-12-27",
            }
        )
    )
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts
    assert "credentials" in texts[0].lower()


# ============================================================================
# 6. Missing / invalid input
# ============================================================================


@pytest.mark.asyncio
async def test_executor_missing_summary():
    """Executor rejects request with missing summary."""
    executor = CalendarAgentExecutor()
    ctx = MockRequestContext(
        json.dumps(
            {
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
            }
        )
    )
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts
    assert "Error:" in texts[0]
    assert "summary" in texts[0]

    states = queue.get_final_states()
    assert any("FAILED" in s for s in states)


@pytest.mark.asyncio
async def test_executor_empty_input():
    """Executor rejects empty input."""
    executor = CalendarAgentExecutor()
    ctx = MockRequestContext("")
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts
    assert "Error:" in texts[0]


@pytest.mark.asyncio
async def test_executor_non_json_input():
    """Executor rejects non-JSON input gracefully."""
    executor = CalendarAgentExecutor()
    ctx = MockRequestContext("schedule a trip to Jaipur next month")
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts
    assert "Error:" in texts[0]


@pytest.mark.asyncio
async def test_executor_missing_dates():
    """Executor rejects request with missing start_date and end_date."""
    executor = CalendarAgentExecutor()
    ctx = MockRequestContext(json.dumps({"summary": "Trip to Goa"}))
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts
    assert "Error:" in texts[0]


# ============================================================================
# 7. Scope guard — hotel-search / itinerary payloads must be rejected
# ============================================================================


@pytest.mark.asyncio
async def test_executor_rejects_hotel_search_payload():
    """Agent refuses to create an event from a hotel-search result payload."""
    # This is the kind of payload a hotel agent or orchestrator might send;
    # it must NOT trigger an event creation.
    hotel_payload = json.dumps(
        {
            "destination": "Jaipur",
            "checkin": "2026-11-01",
            "checkout": "2026-11-05",
            "guests": 2,
            "listings": [{"name": "Grand Palace", "price": "5000 INR"}],
        }
    )
    executor = CalendarAgentExecutor()
    ctx = MockRequestContext(hotel_payload)
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts, "Expected error artifact"
    assert "Error:" in texts[0]
    # Must not have created an event
    assert "created successfully" not in texts[0].lower()

    states = queue.get_final_states()
    assert any("FAILED" in s for s in states)


@pytest.mark.asyncio
async def test_executor_rejects_itinerary_only_payload():
    """Agent refuses a payload that only contains itinerary or planning fields."""
    itinerary_payload = json.dumps(
        {
            "destination": "Goa",
            "checkin": "2026-12-20",
            "checkout": "2026-12-27",
        }
    )
    executor = CalendarAgentExecutor()
    ctx = MockRequestContext(itinerary_payload)
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts
    assert "Error:" in texts[0]
    assert "created successfully" not in texts[0].lower()


@pytest.mark.asyncio
async def test_executor_hotel_payload_with_scheduling_fields_allowed():
    """Payload with hotel fields AND valid scheduling fields is accepted."""
    # In this case the orchestrator has deliberately enriched the request;
    # the presence of all required scheduling fields makes it valid.
    mock_client = _make_mock_client(return_value=_MOCK_RESULT)
    executor = CalendarAgentExecutor(mcp_client=mock_client)
    ctx = MockRequestContext(
        json.dumps(
            {
                "summary": "Jaipur Holiday",
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
                "destination": "Jaipur",  # extra field — tolerated
                "location": "Jaipur, Rajasthan",
            }
        )
    )
    queue = MockEventQueue()
    await executor.execute(ctx, queue)

    texts = queue.get_artifact_texts("calendar-result")
    assert texts
    assert "Calendar event created successfully" in texts[0]


# ============================================================================
# 8. MCP client unit tests (in-process transport)
# ============================================================================


@pytest.mark.asyncio
async def test_mcp_client_invokes_create_event_tool():
    """CalendarMCPClient.create_event invokes the MCP tool and returns a dict."""

    from agents.calendar_agent.mcp_client import CalendarMCPClient

    mock_service = MagicMock()
    mock_service.events.return_value.insert.return_value.execute.return_value = {
        "id": "test_event_123",
        "htmlLink": "https://calendar.google.com/test",
        "summary": "MCP Test Trip",
        "start": {"date": "2026-11-01"},
        "end": {"date": "2026-11-06"},
        "location": "Jaipur",
    }

    from mcp_servers.calendar_mcp.server import create_calendar_mcp_server

    test_server = create_calendar_mcp_server(service_factory=lambda: mock_service)
    client = CalendarMCPClient(server_instance=test_server)

    result = await client.create_event(
        summary="MCP Test Trip",
        start_date="2026-11-01",
        end_date="2026-11-05",
        location="Jaipur",
    )

    assert result["success"] is True
    assert result["event_id"] == "test_event_123"
    assert result["start_date"] == "2026-11-01"
    assert result["end_date"] == "2026-11-05"
    assert result["end_date_exclusive"] == "2026-11-06"


@pytest.mark.asyncio
async def test_mcp_client_propagates_tool_auth_error():
    """CalendarMCPClient raises CalendarMCPToolError on auth failure."""
    from agents.calendar_agent.mcp_client import CalendarMCPClient, CalendarMCPToolError
    from mcp_servers.calendar_mcp.auth import GoogleCalendarAuthError
    from mcp_servers.calendar_mcp.server import create_calendar_mcp_server

    def failing_factory():
        raise GoogleCalendarAuthError("credentials file not found")

    test_server = create_calendar_mcp_server(service_factory=failing_factory)
    client = CalendarMCPClient(server_instance=test_server)

    with pytest.raises(CalendarMCPToolError, match="creation failed"):
        await client.create_event(
            summary="Trip",
            start_date="2026-11-01",
            end_date="2026-11-05",
        )
